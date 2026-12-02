from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.signing import sign_path

router = APIRouter(prefix="/api/series", tags=["series"])

# Episodes in viewing order: by the number in the file name, then by title.
EPISODE_ORDER = "v.episode NULLS LAST, v.title, v.posted_at"
VISIBLE = "v.status = 'ready' AND v.duplicate_of IS NULL AND v.removed_at IS NULL"


def _media_url(path: str | None) -> str | None:
    return sign_path(f"/api/media/{path}") if path else None


def episodes(db: Connection, series_id: int) -> list[dict]:
    rows = db.execute(
        text(
            f"""
            SELECT v.id, v.title, v.episode, v.duration_s, v.summary, v.thumbnail_path
            FROM videos v
            WHERE v.series_id = :id AND {VISIBLE}
            ORDER BY {EPISODE_ORDER}
            """
        ),
        {"id": series_id},
    ).mappings()
    result = []
    for r in rows:
        item = dict(r)
        item["thumbnail_url"] = _media_url(item.pop("thumbnail_path"))
        result.append(item)
    return result


@router.get("")
def list_series(db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    rows = db.execute(
        text(
            f"""
            SELECT s.id, s.name, s.slug, s.description,
                   count(v.id) AS episode_count,
                   sum(v.duration_s) AS total_duration_s,
                   (SELECT v2.thumbnail_path FROM videos v2
                    WHERE v2.series_id = s.id AND v2.thumbnail_path IS NOT NULL
                          AND v2.status = 'ready' AND v2.duplicate_of IS NULL AND v2.removed_at IS NULL
                    ORDER BY v2.episode NULLS LAST, v2.title LIMIT 1) AS thumbnail_path
            FROM series s
            JOIN videos v ON v.series_id = s.id AND {VISIBLE}
            GROUP BY s.id
            ORDER BY s.name
            """
        )
    ).mappings()
    result = []
    for r in rows:
        item = dict(r)
        item["thumbnail_url"] = _media_url(item.pop("thumbnail_path"))
        result.append(item)
    return result


@router.get("/{series_id}")
def get_series(series_id: int, db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    series = db.execute(
        text("SELECT id, name, slug, description FROM series WHERE id = :id"), {"id": series_id}
    ).mappings().first()
    if not series:
        raise HTTPException(404, "Series not found")
    return {**series, "episodes": episodes(db, series_id)}
