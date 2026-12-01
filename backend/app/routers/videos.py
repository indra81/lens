from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.signing import sign_path

router = APIRouter(prefix="/api/videos", tags=["videos"])

TAGS_JSON = """
    coalesce((
        SELECT json_agg(json_build_object('id', t.id, 'name', t.name, 'slug', t.slug, 'kind', t.kind)
                        ORDER BY t.name)
        FROM tags t
        WHERE t.id IN (SELECT tag_id FROM video_tags WHERE video_id = v.id)
    ), '[]'::json)
"""


def _media_url(path: str | None) -> str | None:
    return sign_path(f"/api/media/{path}") if path else None


@router.get("")
def list_videos(
    q: str | None = Query(default=None, max_length=200),
    tag: str | None = Query(default=None, max_length=100, description="tag slug"),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Connection = Depends(get_db),
    _: User = Depends(require("member")),
):
    where = ["v.status = 'ready'", "v.duplicate_of IS NULL"]
    params: dict = {"limit": limit, "offset": offset}
    if tag:
        where.append(
            "EXISTS (SELECT 1 FROM video_tags vt JOIN tags t ON t.id = vt.tag_id"
            " WHERE vt.video_id = v.id AND t.slug = :tag)"
        )
        params["tag"] = tag
    if q:
        where.append(
            """(v.tsv @@ websearch_to_tsquery('english', :q)
                OR EXISTS (SELECT 1 FROM transcript_segments s
                           WHERE s.video_id = v.id AND s.tsv @@ websearch_to_tsquery('english', :q))
                OR EXISTS (SELECT 1 FROM frames f
                           WHERE f.video_id = v.id AND f.tsv @@ websearch_to_tsquery('english', :q))
                OR EXISTS (SELECT 1 FROM video_tags vt JOIN tags t ON t.id = vt.tag_id
                           WHERE vt.video_id = v.id AND t.name ILIKE '%' || :q || '%'))"""
        )
        params["q"] = q

    sql = f"""
        SELECT v.id, v.title, v.duration_s, v.posted_at, v.summary, v.thumbnail_path,
               {TAGS_JSON} AS tags,
               count(*) OVER () AS total
        FROM videos v
        WHERE {" AND ".join(where)}
        ORDER BY v.posted_at DESC NULLS LAST, v.created_at DESC
        LIMIT :limit OFFSET :offset
    """
    rows = db.execute(text(sql), params).mappings().all()
    total = rows[0]["total"] if rows else 0
    items = []
    for r in rows:
        item = dict(r)
        item.pop("total")
        item["thumbnail_url"] = _media_url(item.pop("thumbnail_path"))
        items.append(item)
    return {"total": total, "items": items}


@router.get("/{video_id}")
def get_video(video_id: UUID, db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    video = db.execute(
        text(
            """
            SELECT id, title, description, duration_s, width, height, posted_at, status,
                   summary, thumbnail_path, telegram_channel, telegram_message_id, drive_file_id
            FROM videos WHERE id = :id
            """
        ),
        {"id": video_id},
    ).mappings().first()
    if not video:
        raise HTTPException(404, "Video not found")
    result = dict(video)
    result["thumbnail_url"] = _media_url(result.pop("thumbnail_path"))

    p = {"id": video_id}
    result["tags"] = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT t.id, t.name, t.slug, t.kind, vt.source, vt.t_s,
                       vt.created_by, vt.created_by_name
                FROM video_tags vt JOIN tags t ON t.id = vt.tag_id
                WHERE vt.video_id = :id
                ORDER BY vt.source, t.name
                """
            ),
            p,
        ).mappings()
    ]
    result["transcript"] = [
        dict(r)
        for r in db.execute(
            text(
                "SELECT start_s, end_s, text, language, translation FROM transcript_segments"
                " WHERE video_id = :id ORDER BY start_s"
            ),
            p,
        ).mappings()
    ]
    frames = []
    for r in db.execute(
        text(
            "SELECT id, t_s, has_text, ocr_text, description, screenshot_path FROM frames"
            " WHERE video_id = :id ORDER BY t_s"
        ),
        p,
    ).mappings():
        frame = dict(r)
        frame["screenshot_url"] = _media_url(frame.pop("screenshot_path"))
        frames.append(frame)
    result["frames"] = frames
    result["music"] = [
        dict(r)
        for r in db.execute(
            text(
                "SELECT start_s, end_s, title, artist, album, source, confidence FROM music_tracks"
                " WHERE video_id = :id ORDER BY start_s NULLS LAST"
            ),
            p,
        ).mappings()
    ]
    result["notes"] = [
        dict(r)
        for r in db.execute(
            text(
                "SELECT id, t_s, body, author_sub, author_name, created_at, updated_at FROM notes"
                " WHERE video_id = :id ORDER BY t_s NULLS FIRST, created_at"
            ),
            p,
        ).mappings()
    ]
    return result


@router.get("/{video_id}/stream-url")
def stream_url(video_id: UUID, db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    exists = db.execute(text("SELECT 1 FROM videos WHERE id = :id"), {"id": video_id}).first()
    if not exists:
        raise HTTPException(404, "Video not found")
    return {"url": sign_path(f"/api/stream/{video_id}")}
