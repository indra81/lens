"""Connections between tags: two tags are linked when they appear on the same videos.

Feeds the Connections page (a network graph): nodes are tags sized by how many videos have
them, links are weighted by how many videos the two tags share.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db

router = APIRouter(prefix="/api", tags=["connections"])

# AI and member tags count the same; a tag on a video counts once.
VIDEO_TAGS = """
    SELECT DISTINCT vt.video_id, vt.tag_id
    FROM video_tags vt
    JOIN videos v ON v.id = vt.video_id
    WHERE v.status = 'ready' AND v.duplicate_of IS NULL AND v.removed_at IS NULL
"""


@router.get("/connections")
def connections(
    min_videos: int = Query(default=1, ge=1, le=100, description="leave out tags on fewer videos"),
    limit: int = Query(default=200, ge=10, le=500, description="at most this many tags, most used first"),
    db: Connection = Depends(get_db),
    _: User = Depends(require("member")),
):
    p = {"min_videos": min_videos, "limit": limit}
    nodes = [
        dict(r)
        for r in db.execute(
            text(
                f"""
                WITH vt AS ({VIDEO_TAGS})
                SELECT t.id, t.name, t.slug, t.kind, count(*) AS video_count
                FROM vt JOIN tags t ON t.id = vt.tag_id
                GROUP BY t.id
                HAVING count(*) >= :min_videos
                ORDER BY count(*) DESC, t.name
                LIMIT :limit
                """
            ),
            p,
        ).mappings()
    ]
    ids = [n["id"] for n in nodes]
    links = []
    if ids:
        links = [
            dict(r)
            for r in db.execute(
                text(
                    f"""
                    WITH vt AS ({VIDEO_TAGS})
                    SELECT a.tag_id AS source, b.tag_id AS target, count(*) AS shared
                    FROM vt a JOIN vt b ON a.video_id = b.video_id AND a.tag_id < b.tag_id
                    WHERE a.tag_id = ANY(:ids) AND b.tag_id = ANY(:ids)
                    GROUP BY a.tag_id, b.tag_id
                    """
                ),
                {"ids": ids},
            ).mappings()
        ]
    videos = db.execute(text(f"SELECT count(DISTINCT video_id) FROM ({VIDEO_TAGS}) vt")).scalar_one()
    return {"nodes": nodes, "links": links, "tagged_videos": videos}
