"""Translations of a video's text: list the saved ones, read one, ask for a new one."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import translate
from app.auth import User, require
from app.db import get_db

router = APIRouter(prefix="/api/videos", tags=["translations"])


def _row(db: Connection, video_id: UUID, lang: str):
    return db.execute(
        text("SELECT lang, status, content, parts_done, parts_total, error, updated_at FROM video_translations"
             " WHERE video_id = :id AND lang = :lang"),
        {"id": video_id, "lang": lang},
    ).mappings().first()


def _out(r) -> dict:
    d = dict(r)
    if translate.is_stale(d["status"], d.pop("updated_at")):
        d |= {"status": "failed", "error": "Translation was interrupted. Try again."}
    return d


def _check(lang: str) -> None:
    if lang not in translate.LANGUAGES:
        raise HTTPException(404, "Unknown language")


@router.get("/{video_id}/translations")
def list_translations(video_id: UUID, db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    rows = db.execute(text("SELECT lang, status, updated_at FROM video_translations WHERE video_id = :id"),
                      {"id": video_id}).mappings()
    saved = {r["lang"]: ("failed" if translate.is_stale(r["status"], r["updated_at"]) else r["status"]) for r in rows}
    return {
        "languages": [{"code": c, "name": n.split(" (")[0]} for c, n in translate.LANGUAGES.items()],
        "saved": saved,
    }


@router.get("/{video_id}/translations/{lang}")
def get_translation(video_id: UUID, lang: str, db: Connection = Depends(get_db),
                    _: User = Depends(require("member"))):
    _check(lang)
    r = _row(db, video_id, lang)
    if not r:
        raise HTTPException(404, "Not translated into this language yet")
    return _out(r)


@router.post("/{video_id}/translations/{lang}", status_code=202)
def request_translation(video_id: UUID, lang: str, tasks: BackgroundTasks, db: Connection = Depends(get_db),
                        user: User = Depends(require("member"))):
    """Starts a translation unless one is saved or already running; the page then polls GET."""
    _check(lang)
    if not db.execute(text("SELECT 1 FROM videos WHERE id = :id AND status = 'ready' AND removed_at IS NULL"),
                      {"id": video_id}).first():
        raise HTTPException(404, "Video not found or not analysed yet")
    # Claim it in one statement, so two members clicking at once start only one translation.
    claimed = db.execute(
        text(
            """
            INSERT INTO video_translations (video_id, lang, requested_by) VALUES (:id, :lang, :by)
            ON CONFLICT (video_id, lang) DO UPDATE
               SET status = 'working', error = NULL, parts_done = 0, parts_total = 0,
                   requested_by = :by, created_at = now(), updated_at = now()
             WHERE video_translations.status = 'failed'
                OR (video_translations.status = 'working' AND video_translations.updated_at < now() - :stale)
            RETURNING lang
            """
        ),
        {"id": video_id, "lang": lang, "by": user.name, "stale": translate.STALE_AFTER},
    ).first()
    result = _out(_row(db, video_id, lang))
    if claimed:
        db.commit()  # the background task must see the row (no queries on db after this)
        tasks.add_task(translate.run, str(video_id), lang)
    return result


@router.delete("/{video_id}/translations/{lang}", status_code=204)
def delete_translation(video_id: UUID, lang: str, db: Connection = Depends(get_db),
                       _: User = Depends(require("admin"))):
    """Admin: drop a saved translation (a bad one), so the next request makes it again."""
    _check(lang)
    db.execute(text("DELETE FROM video_translations WHERE video_id = :id AND lang = :lang"),
               {"id": video_id, "lang": lang})
