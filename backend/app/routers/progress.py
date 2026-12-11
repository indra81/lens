"""Watch progress per member: where they left off in each video, and which they have watched.
The player saves the position every few seconds; thumbnails show it as a red bar."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.routers.videos import _media_url

router = APIRouter(prefix="/api", tags=["progress"])

# Watched: within the last 8% of the video, or for videos of 10 minutes and more its last
# 30 seconds (credits, outros).
WATCHED_SHARE = 0.92
WATCHED_TAIL_S = 30
TAIL_FROM_S = 600


class ProgressIn(BaseModel):
    position_s: float = Field(ge=0)
    duration_s: float = Field(gt=0, le=86400)
    # The translation shown while watching ("nl"; None = the original), and whether its spoken
    # version (dub) played. Kept for the admins' watch history.
    lang: str | None = Field(default=None, pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
    dubbed: bool = False


def is_watched(position_s: float, duration_s: float) -> bool:
    return position_s >= duration_s * WATCHED_SHARE or (
        duration_s >= TAIL_FROM_S and duration_s - position_s <= WATCHED_TAIL_S)


@router.put("/videos/{video_id}/progress", status_code=204)
def save_progress(video_id: UUID, body: ProgressIn, db: Connection = Depends(get_db),
                  user: User = Depends(require("member"))):
    """Saves where the member is in the video. Once watched, a video stays watched."""
    position = min(body.position_s, body.duration_s)
    saved = db.execute(
        text(
            """
            INSERT INTO watch_progress (user_sub, user_name, video_id, position_s, duration_s, watched,
                                        lang, dubbed)
            SELECT :sub, :name, v.id, :pos, :dur, :watched, :lang, :dubbed FROM videos v WHERE v.id = :id
            ON CONFLICT (user_sub, video_id) DO UPDATE
               SET position_s = :pos, duration_s = :dur, updated_at = now(), user_name = :name,
                   lang = :lang, dubbed = :dubbed,
                   watched = watch_progress.watched OR :watched
            RETURNING 1
            """
        ),
        {"sub": user.sub, "name": user.name, "id": video_id, "pos": position, "dur": body.duration_s,
         "watched": is_watched(position, body.duration_s), "lang": body.lang,
         "dubbed": bool(body.lang) and body.dubbed},
    ).first()
    if not saved:
        raise HTTPException(404, "Video not found")


@router.delete("/videos/{video_id}/progress", status_code=204)
def clear_progress(video_id: UUID, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    """Marks the video as not watched (and forgets the position)."""
    db.execute(text("DELETE FROM watch_progress WHERE user_sub = :sub AND video_id = :id"),
               {"sub": user.sub, "id": video_id})


@router.get("/me/progress")
def my_progress(db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    """Every video the member has started: position, length, watched."""
    rows = db.execute(
        text("SELECT video_id, position_s, duration_s, watched FROM watch_progress WHERE user_sub = :sub"),
        {"sub": user.sub},
    ).mappings()
    return [dict(r) for r in rows]


@router.get("/me/history")
def my_history(limit: int = Query(default=500, ge=1, le=2000), db: Connection = Depends(get_db),
               user: User = Depends(require("member"))):
    """The member's own watch history, latest first: how far, when, and with which translation.
    Only ever their own rows (the user comes from the sign-in, never from the request)."""
    rows = db.execute(
        text(
            """
            SELECT w.video_id, v.title, v.thumbnail_path, w.position_s, w.duration_s, w.watched,
                   w.lang, w.dubbed, w.started_at, w.updated_at
            FROM watch_progress w JOIN videos v ON v.id = w.video_id
            WHERE w.user_sub = :sub AND v.removed_at IS NULL
            ORDER BY w.updated_at DESC LIMIT :limit
            """
        ),
        {"sub": user.sub, "limit": limit},
    ).mappings()
    out = []
    for r in rows:
        item = dict(r)
        item["thumbnail_url"] = _media_url(item.pop("thumbnail_path"))
        out.append(item)
    return out
