"""Dubbed audio of a video (app/dubbing.py): which languages can be dubbed, ask for a dub, follow it."""

from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import audit, dubbing
from app.auth import User, require
from app.config import settings
from app.db import get_db
from app.signing import sign_path

router = APIRouter(prefix="/api/videos", tags=["dubs"])


class DubIn(BaseModel):
    lang: str


def _out(r) -> dict:
    d = {k: r[k] for k in ("lang", "status", "voice", "parts_done", "parts_total", "error")}
    if d["status"] == "working" and datetime.now(timezone.utc) - r["updated_at"] > dubbing.STALE_AFTER:
        d |= {"status": "failed", "error": "Dubbing was interrupted. Try again."}
    d["url"] = sign_path(f"/api/media/{r['path']}") if d["status"] == "done" and r["path"] else None
    return d


def _row(db: Connection, video_id: UUID, lang: str):
    return db.execute(text("SELECT * FROM video_dubs WHERE video_id = :id AND lang = :lang"),
                      {"id": video_id, "lang": lang}).mappings().first()


def _check(lang: str) -> None:
    if lang not in dubbing.VOICES:
        raise HTTPException(404, "No voice for this language")


@router.get("/{video_id}/dubs")
def list_dubs(video_id: UUID, db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    """The languages that have a voice, and this video's dubs (made, being made or failed)."""
    rows = db.execute(text("SELECT * FROM video_dubs WHERE video_id = :id"), {"id": video_id}).mappings()
    return {"languages": sorted(dubbing.VOICES), "dubs": {r["lang"]: _out(r) for r in rows}}


@router.get("/{video_id}/dubs/{lang}")
def get_dub(video_id: UUID, lang: str, db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    _check(lang)
    r = _row(db, video_id, lang)
    if not r:
        raise HTTPException(404, "Not dubbed into this language yet")
    return _out(r)


def _check_daily_limits(db: Connection, user: User) -> None:
    counts = db.execute(
        text("SELECT count(*) FILTER (WHERE requested_by = :by) AS mine, count(*) AS everyone FROM video_dubs"
             " WHERE created_at > now() - interval '1 day'"),
        {"by": user.name},
    ).one()
    if counts.mine >= settings.dubs_per_member_per_day:
        raise HTTPException(429, f"You can start {settings.dubs_per_member_per_day} new dubs a day."
                                 " Saved dubs stay available; try again tomorrow.")
    if counts.everyone >= settings.dubs_per_day:
        raise HTTPException(429, "The site's dubs for today are used up. Saved dubs stay available;"
                                 " try again tomorrow.")


@router.post("/{video_id}/dubs", status_code=202)
def request_dub(video_id: UUID, body: DubIn, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    """Queues a dub unless one is saved or on its way; the page then polls GET. Needs the
    video's translation into that language first (the dub speaks it)."""
    lang = body.lang
    _check(lang)
    if not db.execute(text("SELECT 1 FROM video_translations t JOIN videos v ON v.id = t.video_id"
                           " WHERE t.video_id = :id AND t.lang = :lang AND t.status = 'done' AND v.removed_at IS NULL"),
                      {"id": video_id, "lang": lang}).first():
        raise HTTPException(409, "Translate the video into this language first")
    current = _row(db, video_id, lang)
    if current and _out(current)["status"] in ("queued", "working", "done"):
        return _out(current)
    _check_daily_limits(db, user)
    db.execute(
        text(
            """
            INSERT INTO video_dubs (video_id, lang, requested_by) VALUES (:id, :lang, :by)
            ON CONFLICT (video_id, lang) DO UPDATE
               SET status = 'queued', error = NULL, parts_done = 0, parts_total = 0, path = NULL,
                   requested_by = :by, created_at = now(), updated_at = now()
            """
        ),
        {"id": video_id, "lang": lang, "by": user.name},
    )
    return _out(_row(db, video_id, lang))


def delete_dubs(db: Connection, video_id: UUID, lang: str) -> list[str]:
    """Removes a video's dub in one language (row and file); returns the files' paths."""
    paths = [r.path for r in db.execute(
        text("DELETE FROM video_dubs WHERE video_id = :id AND lang = :lang RETURNING path"),
        {"id": video_id, "lang": lang}) if r.path]
    for p in paths:
        (Path(settings.media_dir) / p).unlink(missing_ok=True)
    return paths


@router.delete("/{video_id}/dubs/{lang}", status_code=204)
def delete_dub(video_id: UUID, lang: str, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    """Admin: drop a saved dub (a bad one), so the next request makes it again."""
    _check(lang)
    title = db.execute(text("SELECT title FROM videos WHERE id = :id"), {"id": video_id}).scalar()
    if delete_dubs(db, video_id, lang):
        audit.record(db, user, "dub.delete", f"{lang} dub of \"{title}\"", video_id=video_id, lang=lang)
