from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.schemas import TagMerge
from app.services import enqueue

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/status")
def processing_status(db: Connection = Depends(get_db), _: User = Depends(require("admin"))):
    videos = db.execute(text("SELECT status, count(*) AS n FROM videos GROUP BY status")).mappings()
    jobs = db.execute(text("SELECT status, count(*) AS n FROM jobs GROUP BY status")).mappings()
    failed = db.execute(
        text(
            """
            SELECT v.id, v.title, v.error, v.updated_at FROM videos v
            WHERE v.status = 'failed' ORDER BY v.updated_at DESC LIMIT 20
            """
        )
    ).mappings()
    return {
        "videos": {r["status"]: r["n"] for r in videos},
        "jobs": {r["status"]: r["n"] for r in jobs},
        "recent_failures": [dict(r) for r in failed],
    }


@router.post("/videos/{video_id}/reprocess")
def reprocess(video_id: UUID, db: Connection = Depends(get_db), _: User = Depends(require("admin"))):
    updated = db.execute(
        text("UPDATE videos SET status = 'pending', error = NULL, updated_at = now() WHERE id = :id RETURNING id"),
        {"id": video_id},
    ).first()
    if not updated:
        raise HTTPException(404, "Video not found")
    return {"queued": enqueue(db, video_id)}


@router.post("/tags/{tag_id}/merge")
def merge_tag(tag_id: int, body: TagMerge, db: Connection = Depends(get_db), _: User = Depends(require("admin"))):
    """Moves every use of `tag_id` onto `into_tag_id`, then deletes `tag_id`."""
    if tag_id == body.into_tag_id:
        raise HTTPException(422, "Cannot merge a tag into itself")
    found = db.execute(
        text("SELECT count(*) FROM tags WHERE id IN (:a, :b)"), {"a": tag_id, "b": body.into_tag_id}
    ).scalar()
    if found != 2:
        raise HTTPException(404, "Tag not found")
    db.execute(
        text(
            """
            INSERT INTO video_tags (video_id, tag_id, source, t_s, created_by, created_by_name, created_at)
            SELECT video_id, :into, source, t_s, created_by, created_by_name, created_at
            FROM video_tags WHERE tag_id = :from
            ON CONFLICT (video_id, tag_id, source) DO NOTHING
            """
        ),
        {"into": body.into_tag_id, "from": tag_id},
    )
    db.execute(text("DELETE FROM tags WHERE id = :id"), {"id": tag_id})
    return {"merged_into": body.into_tag_id}
