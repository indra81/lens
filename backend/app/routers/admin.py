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
    """Progress of the analysis: counts, speed, what runs now, recent failures."""
    visible = "removed_at IS NULL AND duplicate_of IS NULL"
    videos = db.execute(text(f"SELECT status, count(*) AS n FROM videos WHERE {visible} GROUP BY status")).mappings()
    analyzed = db.execute(text(f"SELECT count(*) FROM videos WHERE {visible} AND analyzed_at IS NOT NULL")).scalar()
    jobs = db.execute(text("SELECT status, count(*) AS n FROM jobs GROUP BY status")).mappings()
    last_hour = db.execute(
        text("SELECT count(*) FROM jobs WHERE status = 'done' AND finished_at > now() - interval '1 hour'")
    ).scalar()
    running = db.execute(
        text(
            "SELECT v.id, v.title, j.locked_at AS started_at FROM jobs j JOIN videos v ON v.id = j.video_id"
            " WHERE j.status = 'running' ORDER BY j.locked_at"
        )
    ).mappings()
    failed = db.execute(
        text(
            f"""
            SELECT v.id, v.title, v.error, v.updated_at FROM videos v
            WHERE {visible} AND v.status = 'failed' ORDER BY v.updated_at DESC LIMIT 20
            """
        )
    ).mappings()
    return {
        "videos": {r["status"]: r["n"] for r in videos},
        "analyzed": analyzed,
        "jobs": {r["status"]: r["n"] for r in jobs},
        "done_last_hour": last_hour,
        "running": [dict(r) for r in running],
        "recent_failures": [dict(r) for r in failed],
    }


@router.post("/videos/{video_id}/reprocess")
def reprocess(video_id: UUID, db: Connection = Depends(get_db), _: User = Depends(require("admin"))):
    updated = db.execute(
        text("UPDATE videos SET status = CASE WHEN status = 'ready' THEN status ELSE 'pending' END, error = NULL, updated_at = now() WHERE id = :id RETURNING id"),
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
