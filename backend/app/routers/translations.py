"""Translations of a video's text: list the saved ones, read one, ask for a new one,
(admins) correct a single line, and (members) report one that is missing or wrong."""

import json
import re
from typing import Literal
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import audit, mailer, translate
from app.routers import dubs
from app.auth import User, require
from app.config import settings
from app.db import get_db

router = APIRouter(prefix="/api/videos", tags=["translations"])
CODE = re.compile(r"^x-[a-z\-]{1,60}$")  # codes of languages members typed in


class TranslateIn(BaseModel):
    language: str  # a listed code ("nl"), a listed name ("Dutch") or any other language ("Tagalog")


class LineIn(BaseModel):
    """One translated line: a transcript line (key: its index), a text on screen (key: the frame
    id), or the title or summary (no key)."""
    group: Literal["segments", "ocr", "title", "summary"]
    key: str = ""
    text: str = Field(min_length=1, max_length=5000)


def _row(db: Connection, video_id: UUID, lang: str):
    return db.execute(
        text("SELECT lang, lang_name, status, content, parts_done, parts_total, error, updated_at"
             " FROM video_translations WHERE video_id = :id AND lang = :lang"),
        {"id": video_id, "lang": lang},
    ).mappings().first()


def _out(r) -> dict:
    d = dict(r)
    if translate.is_stale(d["status"], d.pop("updated_at")):
        d |= {"status": "failed", "error": "Translation was interrupted. Try again."}
    return d


def _check(lang: str) -> None:
    if lang not in translate.LANGUAGES and not CODE.match(lang):
        raise HTTPException(404, "Unknown language")


@router.get("/{video_id}/translations")
def list_translations(video_id: UUID, db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    """The languages to offer (listed ones plus any a member added before) and this video's saved ones."""
    rows = db.execute(text("SELECT lang, status, updated_at FROM video_translations WHERE video_id = :id"),
                      {"id": video_id}).mappings()
    saved = {r["lang"]: ("failed" if translate.is_stale(r["status"], r["updated_at"]) else r["status"]) for r in rows}
    added = db.execute(text("SELECT DISTINCT ON (lang) lang, lang_name FROM video_translations"
                            " WHERE lang LIKE 'x-%' AND status = 'done' ORDER BY lang, updated_at DESC")).all()
    languages = [{"code": c, "name": n} for c, n in translate.LANGUAGES.items()] \
        + [{"code": c, "name": n} for c, n in added]
    return {"languages": sorted(languages, key=lambda l: l["name"].lower()), "saved": saved}


@router.get("/{video_id}/translations/{lang}")
def get_translation(video_id: UUID, lang: str, db: Connection = Depends(get_db),
                    _: User = Depends(require("member"))):
    _check(lang)
    r = _row(db, video_id, lang)
    if not r:
        raise HTTPException(404, "Not translated into this language yet")
    return _out(r)


def _check_daily_limits(db: Connection, video_id: UUID, lang: str, user: User) -> None:
    """Refuses to start a new translation over the daily limits; saved or running ones are free."""
    current = db.execute(
        text("SELECT status, updated_at > now() - :stale AS fresh FROM video_translations"
             " WHERE video_id = :id AND lang = :lang"),
        {"id": video_id, "lang": lang, "stale": translate.STALE_AFTER},
    ).first()
    if current and (current.status == "done" or (current.status == "working" and current.fresh)):
        return  # nothing new would start
    counts = db.execute(
        text(
            """
            SELECT count(*) FILTER (WHERE requested_by = :by) AS mine, count(*) AS everyone
              FROM video_translations
             WHERE created_at > now() - interval '1 day'
            """
        ),
        {"by": user.name},
    ).one()
    if counts.mine >= settings.translations_per_member_per_day:
        raise HTTPException(429, f"You can start {settings.translations_per_member_per_day} new translations"
                                 " a day. Saved translations stay available; try again tomorrow.")
    if counts.everyone >= settings.translations_per_day:
        raise HTTPException(429, "The site's translations for today are used up. Saved translations stay"
                                 " available; try again tomorrow.")


@router.post("/{video_id}/translations", status_code=202)
def request_translation(video_id: UUID, body: TranslateIn, tasks: BackgroundTasks,
                        db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    """Starts a translation unless one is saved or already running; the page then polls GET."""
    try:
        lang, lang_name = translate.resolve(body.language)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not db.execute(text("SELECT 1 FROM videos WHERE id = :id AND status = 'ready' AND removed_at IS NULL"),
                      {"id": video_id}).first():
        raise HTTPException(404, "Video not found or not analysed yet")
    _check_daily_limits(db, video_id, lang, user)
    # Claim it in one statement, so two members clicking at once start only one translation.
    claimed = db.execute(
        text(
            """
            INSERT INTO video_translations (video_id, lang, lang_name, requested_by) VALUES (:id, :lang, :name, :by)
            ON CONFLICT (video_id, lang) DO UPDATE
               SET status = 'working', error = NULL, parts_done = 0, parts_total = 0, lang_name = :name,
                   requested_by = :by, created_at = now(), updated_at = now()
             WHERE video_translations.status = 'failed'
                OR (video_translations.status = 'working' AND video_translations.updated_at < now() - :stale)
            RETURNING lang
            """
        ),
        {"id": video_id, "lang": lang, "name": lang_name, "by": user.name, "stale": translate.STALE_AFTER},
    ).first()
    result = _out(_row(db, video_id, lang))
    if claimed:
        db.commit()  # the background task must see the row (no queries on db after this)
        tasks.add_task(translate.run, str(video_id), lang)
    return result


@router.delete("/{video_id}/translations/{lang}", status_code=204)
def delete_translation(video_id: UUID, lang: str, db: Connection = Depends(get_db),
                       user: User = Depends(require("admin"))):
    """Admin: drop a saved translation (a bad one), so the next request makes it again."""
    _check(lang)
    gone = db.execute(
        text("DELETE FROM video_translations t USING videos v WHERE v.id = t.video_id"
             " AND t.video_id = :id AND t.lang = :lang RETURNING t.lang_name, v.title"),
        {"id": video_id, "lang": lang},
    ).first()
    if gone:
        audit.record(db, user, "translation.delete", f"{gone.lang_name} of \"{gone.title}\"",
                     video_id=video_id, lang=lang)
        dubs.delete_dubs(db, video_id, lang)  # it spoke the old translation


def set_line(content: dict, group: str, key: str, value: str) -> str:
    """Puts one corrected line into a translation's content; returns the line it replaced.
    Raises KeyError for a line the translation doesn't have."""
    if group in ("title", "summary"):
        old, content[group] = content[group], value
        return old
    if group == "segments":
        i = int(key) if key.isdigit() else -1
        if not 0 <= i < len(content["segments"]):
            raise KeyError(key)
        old, content["segments"][i] = content["segments"][i], value
        return old
    lines = content.get(group) or {}
    if key not in lines:
        raise KeyError(key)
    old, lines[key] = lines[key], value
    return old


@router.patch("/{video_id}/translations/{lang}")
def edit_line(video_id: UUID, lang: str, body: LineIn, db: Connection = Depends(get_db),
              user: User = Depends(require("admin"))):
    """Admin: correct one translated line by hand. A saved dub still speaks the old line until
    it is made again (Dub again)."""
    _check(lang)
    row = db.execute(
        text("SELECT t.status, t.content, t.lang_name, v.title FROM video_translations t JOIN videos v ON v.id = t.video_id"
             " WHERE t.video_id = :id AND t.lang = :lang FOR UPDATE OF t"),
        {"id": video_id, "lang": lang},
    ).first()
    if not row or row.status != "done":
        raise HTTPException(409, "There is no finished translation to correct")
    content = row.content
    # Summaries and slides keep their line breaks; a transcript line or title is one line.
    value = body.text.strip() if body.group in ("summary", "ocr") else " ".join(body.text.split())
    try:
        old = set_line(content, body.group, body.key, value)
    except KeyError:
        raise HTTPException(404, "The translation has no such line") from None
    if old != value:
        db.execute(text("UPDATE video_translations SET content = CAST(:c AS jsonb), updated_at = now()"
                        " WHERE video_id = :id AND lang = :lang"),
                   {"c": json.dumps(content, ensure_ascii=False), "id": video_id, "lang": lang})
        audit.record(db, user, "translation.edit", f"{row.lang_name} of \"{row.title}\"",
                     video_id=video_id, lang=lang, group=body.group, key=body.key, old=old, new=value)
        # A line Gemini refused to translate, now translated by hand: off the admin list.
        db.execute(text("DELETE FROM gemini_refusals WHERE video_id = :id AND step = 'translation'"
                        " AND lang = :lang AND outcome = 'original' AND detail = :detail"),
                   {"id": video_id, "lang": lang, "detail": f"{body.group}: {old}"[:2000]})
    return _out(_row(db, video_id, lang))


class ReportIn(BaseModel):
    """A member's report: the translation shown is missing lines or wrong ('' = the original
    with its English lines)."""
    lang: str = Field(default="", max_length=64)
    t_s: float | None = Field(default=None, ge=0)
    note: str = Field(default="", max_length=1000)


REPORTS_PER_MEMBER_PER_DAY = 10


def clock(s: float | None) -> str:
    if s is None:
        return ""
    s = int(s)
    h, m = divmod(s // 60, 60)
    return f"{h}:{m:02d}:{s % 60:02d}" if h else f"{m}:{s % 60:02d}"


def report_email(title: str, lang_name: str, t_s: float | None, note: str, by: str, link: str) -> tuple[str, str]:
    """Subject and body of the email to the admin about a reported translation."""
    subject = f"Translation reported: {title}"[:150]
    lines = [f"{by} reports a missing or wrong translation.", "",
             f"Video:    {title}", f"Language: {lang_name}"]
    if t_s is not None:
        lines.append(f"At:       {clock(t_s)}")
    if note:
        lines += ["", "Note:", note]
    lines += ["", f"Open the video: {link}",
              "Open reports are on the processing page; mark one Done when it is fixed."]
    return subject, "\n".join(lines) + "\n"


@router.post("/{video_id}/translation-reports", status_code=201)
def report_translation(video_id: UUID, body: ReportIn, tasks: BackgroundTasks,
                       db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    """A member reports a missing or wrong translation; the admin gets an email. Reporting the
    same video and language again updates the report (and emails again)."""
    lang = body.lang.strip()
    if lang:
        _check(lang)
    title = db.execute(text("SELECT title FROM videos WHERE id = :id AND removed_at IS NULL"),
                       {"id": video_id}).scalar()
    if title is None:
        raise HTTPException(404, "Video not found")
    today = db.execute(text("SELECT count(*) FROM translation_reports WHERE reporter_sub = :sub"
                            " AND created_at > now() - interval '1 day'"), {"sub": user.sub}).scalar()
    if today >= REPORTS_PER_MEMBER_PER_DAY:
        raise HTTPException(429, "You've sent enough reports for today; thank you. Try again tomorrow.")
    note = body.note.strip()
    db.execute(
        text(
            """
            INSERT INTO translation_reports (video_id, lang, t_s, note, reporter_sub, reporter_name)
            VALUES (:id, :lang, :t, :note, :sub, :name)
            ON CONFLICT (video_id, lang, reporter_sub) DO UPDATE
               SET t_s = :t, note = :note, reporter_name = :name, created_at = now()
            """
        ),
        {"id": video_id, "lang": lang, "t": body.t_s, "note": note, "sub": user.sub, "name": user.name},
    )
    lang_name = "Original (English lines)"
    if lang:
        lang_name = db.execute(text("SELECT lang_name FROM video_translations WHERE video_id = :id AND lang = :lang"),
                               {"id": video_id, "lang": lang}).scalar() or lang
    params = {"lang": lang} if lang else {}
    if body.t_s is not None:
        params["t"] = str(int(body.t_s))
    link = f"{settings.public_base_url}/videos/{video_id}" + (f"?{urlencode(params)}" if params else "")
    subject, text_body = report_email(title or "Untitled", lang_name, body.t_s, note, user.name, link)
    tasks.add_task(mailer.send_email, subject, text_body)  # after the response: never slows or breaks it
    return {"ok": True}
