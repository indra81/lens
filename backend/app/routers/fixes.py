"""Suggest a fix: a member points out a mistake on a video page. The AI transcribes and
translates, so names and words can come out wrong. The suggestion is saved, emailed to the admin
(ALERT_EMAIL_TO), and listed on the processing page until the admin takes it off."""

from typing import Literal
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import audit, mailer, translate
from app.auth import User, require
from app.config import settings
from app.db import get_db
from app.routers.translations import CODE

router = APIRouter(prefix="/api", tags=["fixes"])

Part = Literal["transcript", "translation", "screen", "description", "other"]
PART_LABEL = {
    "transcript": "Transcript (what is said, names)",
    "translation": "Translation",
    "screen": "Text on screen",
    "description": "Title or description",
    "other": "Something else",
}
PER_MEMBER_PER_DAY = 10


class FixIn(BaseModel):
    part: Part
    lang: str = Field(default="", max_length=64)  # the translation shown, '' = the original
    t_s: float | None = Field(default=None, ge=0)
    note: str = Field(default="", max_length=1000)


def clock(s: float | None) -> str:
    if s is None:
        return ""
    s = int(s)
    h, m = divmod(s // 60, 60)
    return f"{h}:{m:02d}:{s % 60:02d}" if h else f"{m}:{s % 60:02d}"


def fix_email(title: str, part: str, lang_name: str, t_s: float | None, note: str, by: str,
              link: str) -> tuple[str, str]:
    """Subject and body of the email to the admin about a suggested fix."""
    subject = f"Fix suggested: {title}"[:150]
    lines = [f"{by} suggests a fix.", "", f"Video:    {title}", f"What:     {PART_LABEL.get(part, part)}",
             f"Showing:  {lang_name}"]
    if t_s is not None:
        lines.append(f"At:       {clock(t_s)}")
    if note:
        lines += ["", "Comment:", note]
    lines += ["", f"Open the video: {link}",
              "Open suggestions are on the processing page; tick one off when it is done."]
    return subject, "\n".join(lines) + "\n"


@router.post("/videos/{video_id}/fixes", status_code=201)
def suggest_fix(video_id: UUID, body: FixIn, tasks: BackgroundTasks, db: Connection = Depends(get_db),
                user: User = Depends(require("member"))):
    """A member suggests a fix; the admin gets an email. Suggesting again for the same video,
    part and language updates the earlier one (and emails again)."""
    lang = body.lang.strip()
    if lang and lang not in translate.LANGUAGES and not CODE.match(lang):
        raise HTTPException(404, "Unknown language")
    video = db.execute(text("SELECT title FROM videos WHERE id = :id AND removed_at IS NULL"),
                       {"id": video_id}).first()
    if not video:
        raise HTTPException(404, "Video not found")
    title = video.title
    today = db.execute(text("SELECT count(*) FROM fix_suggestions WHERE reporter_sub = :sub"
                            " AND created_at > now() - interval '1 day'"), {"sub": user.sub}).scalar()
    if today >= PER_MEMBER_PER_DAY:
        raise HTTPException(429, "You've sent enough suggestions for today; thank you. Try again tomorrow.")
    note = body.note.strip()
    db.execute(
        text(
            """
            INSERT INTO fix_suggestions (video_id, part, lang, t_s, note, reporter_sub, reporter_name)
            VALUES (:id, :part, :lang, :t, :note, :sub, :name)
            ON CONFLICT (video_id, part, lang, reporter_sub) DO UPDATE
               SET t_s = :t, note = :note, reporter_name = :name, created_at = now()
            """
        ),
        {"id": video_id, "part": body.part, "lang": lang, "t": body.t_s, "note": note,
         "sub": user.sub, "name": user.name},
    )
    lang_name = "Original"
    if lang:
        lang_name = db.execute(text("SELECT lang_name FROM video_translations WHERE video_id = :id AND lang = :lang"),
                               {"id": video_id, "lang": lang}).scalar() or lang
    params = {"lang": lang} if lang else {}
    if body.t_s is not None:
        params["t"] = str(int(body.t_s))
    link = f"{settings.public_base_url}/videos/{video_id}" + (f"?{urlencode(params)}" if params else "")
    subject, mail = fix_email(title or "Untitled", body.part, lang_name, body.t_s, note, user.name, link)
    tasks.add_task(mailer.send_email, subject, mail)  # after the response: never slows or breaks it
    return {"ok": True}


@router.get("/admin/fixes")
def list_fixes(db: Connection = Depends(get_db), _: User = Depends(require("admin"))):
    """Open suggestions, newest first."""
    rows = db.execute(
        text(
            """
            SELECT f.id, f.video_id, v.title, f.part, f.lang, COALESCE(t.lang_name, f.lang) AS lang_name,
                   f.t_s, f.note, f.reporter_name, f.created_at
            FROM fix_suggestions f JOIN videos v ON v.id = f.video_id
            LEFT JOIN video_translations t ON t.video_id = f.video_id AND t.lang = f.lang
            WHERE v.removed_at IS NULL
            ORDER BY f.created_at DESC
            """
        )
    ).mappings()
    return [dict(r) for r in rows]


@router.delete("/admin/fixes/{fix_id}", status_code=204)
def close_fix(fix_id: int, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    """Takes a suggestion off the list (fixed, or nothing to fix)."""
    gone = db.execute(
        text("DELETE FROM fix_suggestions f USING videos v WHERE f.id = :id AND v.id = f.video_id"
             " RETURNING f.video_id, f.part, f.lang, f.reporter_name, v.title"),
        {"id": fix_id},
    ).first()
    if not gone:
        raise HTTPException(404, "Not on the list")
    audit.record(db, user, "fix.done", f"\"{gone.title}\"", video_id=gone.video_id, part=gone.part,
                 lang=gone.lang, reporter=gone.reporter_name)
