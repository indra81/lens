"""The Map page: place and landmark topics with coordinates, and the videos that mention each,
with the moment. Coordinates come from worker/geocode.py; admins can move a pin, put a place on
the map that has none, or take one off."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import audit
from app.auth import User, require
from app.db import get_db
from app.schemas import TagLocation
from app.signing import sign_path

router = APIRouter(prefix="/api/map", tags=["map"])

VISIBLE = "v.status = 'ready' AND v.duplicate_of IS NULL AND v.removed_at IS NULL"
KINDS = "('place', 'landmark')"


@router.get("/places")
def places(db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    """Every place and landmark on the map, with how many videos mention it. For admins also
    the ones without a pin (not on Earth, too vague, or not looked up yet), to place by hand."""
    rows = db.execute(
        text(
            f"""
            SELECT t.id, t.slug, t.name, t.kind, t.lat, t.lon, t.geo_precision AS precision,
                   t.geo_source AS source, t.geo_checked_at IS NOT NULL AS checked,
                   count(DISTINCT v.id) AS videos
            FROM tags t
            JOIN video_tags vt ON vt.tag_id = t.id
            JOIN videos v ON v.id = vt.video_id AND {VISIBLE}
            WHERE t.kind IN {KINDS}
            GROUP BY t.id
            ORDER BY videos DESC, t.name
            """
        )
    ).mappings().all()
    on_map = [dict(r) for r in rows if r["lat"] is not None]
    result: dict = {"places": on_map}
    if user.has("admin"):
        result["off_map"] = [
            {k: r[k] for k in ("id", "slug", "name", "kind", "videos", "checked")}
            for r in rows if r["lat"] is None
        ]
    return result


@router.get("/places/{tag_id}")
def place_videos(tag_id: int, db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    """The videos that mention a place, newest first, each with the first moment it comes up."""
    tag = db.execute(
        text(f"SELECT id, slug, name, kind FROM tags WHERE id = :id AND kind IN {KINDS}"), {"id": tag_id}
    ).mappings().first()
    if tag is None:
        raise HTTPException(404, "Place not found")
    rows = db.execute(
        text(
            f"""
            SELECT v.id, v.title, v.duration_s, v.thumbnail_path, s.name AS series_name, v.episode,
                   min(vt.t_s) AS t_s
            FROM video_tags vt
            JOIN videos v ON v.id = vt.video_id AND {VISIBLE}
            LEFT JOIN series s ON s.id = v.series_id
            WHERE vt.tag_id = :id
            GROUP BY v.id, s.name
            ORDER BY coalesce(v.uploaded_on, v.posted_at) DESC NULLS LAST, v.created_at DESC
            LIMIT 200
            """
        ),
        {"id": tag_id},
    ).mappings().all()
    videos = []
    for r in rows:
        item = dict(r)
        path = item.pop("thumbnail_path")
        item["thumbnail_url"] = sign_path(f"/api/media/{path}") if path else None
        videos.append(item)
    return {**dict(tag), "videos": videos}


def _admin_tag(db: Connection, tag_id: int) -> str:
    name = db.execute(text(f"SELECT name FROM tags WHERE id = :id AND kind IN {KINDS}"), {"id": tag_id}).scalar()
    if name is None:
        raise HTTPException(404, "Place not found")
    return name


@router.put("/places/{tag_id}/location", status_code=204)
def set_location(tag_id: int, body: TagLocation, db: Connection = Depends(get_db),
                 user: User = Depends(require("admin"))):
    """Moves the pin (or puts a place on the map). Never overwritten by the lookup."""
    name = _admin_tag(db, tag_id)
    db.execute(
        text(
            "UPDATE tags SET lat = :lat, lon = :lon, geo_precision = NULL, geo_source = 'manual',"
            " geo_checked_at = now() WHERE id = :id"
        ),
        {"id": tag_id, "lat": body.lat, "lon": body.lon},
    )
    audit.record(db, user, "place.move", f"\"{name}\"", tag_id=tag_id, lat=round(body.lat, 4), lon=round(body.lon, 4))


@router.delete("/places/{tag_id}/location", status_code=204)
def remove_location(tag_id: int, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    """Takes the place off the map (not on Earth, or a wrong place). Stays off."""
    name = _admin_tag(db, tag_id)
    db.execute(
        text(
            "UPDATE tags SET lat = NULL, lon = NULL, geo_precision = NULL, geo_source = 'manual',"
            " geo_checked_at = now() WHERE id = :id"
        ),
        {"id": tag_id},
    )
    audit.record(db, user, "place.remove", f"\"{name}\"", tag_id=tag_id)
