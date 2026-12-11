from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.config import settings
from app.db import get_db
from app.routers.series import episodes
from app.services import ANALYSIS_VERSION, request_refresh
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
    standalone: bool = Query(default=False, description="only videos that are not part of a series"),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Connection = Depends(get_db),
    _: User = Depends(require("member")),
):
    where = ["v.status = 'ready'", "v.duplicate_of IS NULL", "v.removed_at IS NULL"]
    params: dict = {"limit": limit, "offset": offset}
    if tag:
        where.append(
            "EXISTS (SELECT 1 FROM video_tags vt JOIN tags t ON t.id = vt.tag_id"
            " WHERE vt.video_id = v.id AND t.slug = :tag)"
        )
        params["tag"] = tag
    if standalone:
        where.append("v.series_id IS NULL")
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
        SELECT v.id, v.title, v.duration_s, v.posted_at, v.uploaded_on, v.summary, v.thumbnail_path,
               v.series_id, s.name AS series_name, v.episode,
               {TAGS_JSON} AS tags,
               count(*) OVER () AS total
        FROM videos v
        LEFT JOIN series s ON s.id = v.series_id
        WHERE {" AND ".join(where)}
        ORDER BY coalesce(v.uploaded_on, v.posted_at) DESC NULLS LAST, v.created_at DESC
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
def get_video(video_id: UUID, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    video = db.execute(
        text(
            """
            SELECT id, title, description, duration_s, width, height, posted_at, uploaded_on, uploaded_on_source, status,
                   summary, thumbnail_path, telegram_channel, telegram_message_id, drive_file_id,
                   series_id, episode, analysis_version
            FROM videos WHERE id = :id AND removed_at IS NULL
            """
        ),
        {"id": video_id},
    ).mappings().first()
    if not video:
        raise HTTPException(404, "Video not found")
    result = dict(video)
    result["thumbnail_url"] = _media_url(result.pop("thumbnail_path"))
    # Analysed before an improvement: refreshed in the background, the page keeps what it shows.
    if result.pop("analysis_version") < ANALYSIS_VERSION and result["status"] == "ready":
        request_refresh(db, video_id)

    # Series: its name and the episode list, for the "Episode 3 of 8" bar and next/previous.
    result["series"] = None
    if result["series_id"] is not None:
        name = db.execute(text("SELECT name FROM series WHERE id = :id"), {"id": result["series_id"]}).scalar()
        eps = [{k: e[k] for k in ("id", "title", "episode", "duration_s")} for e in episodes(db, result["series_id"])]
        result["series"] = {"id": result["series_id"], "name": name, "episodes": eps}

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
                "SELECT id, start_s, end_s, text, language, translation, sung FROM transcript_segments"
                " WHERE video_id = :id ORDER BY start_s, id"
            ),
            p,
        ).mappings()
    ]
    frames = []
    for r in db.execute(
        text(
            "SELECT id, t_s, has_text, ocr_text, description, screenshot_path, subject, subject_kind,"
            " elements, source, note, added_by, added_by_name, added_at, elements_at"
            " FROM frames WHERE video_id = :id ORDER BY t_s"
        ),
        p,
    ).mappings():
        frame = dict(r)
        frame["screenshot_url"] = _media_url(frame.pop("screenshot_path"))
        added_by = frame.pop("added_by")
        frame["described"] = frame["elements_at"] is not None
        frame["can_remove"] = frame["source"] == "member" and (added_by == user.sub or user.has("admin"))
        frames.append(frame)
    result["frames"] = frames
    # Screenshots from before frames listed their visible elements (admins can have them scanned).
    result["elements_missing"] = sum(1 for f in frames if f["source"] == "ai" and f["elements_at"] is None)
    result["music"] = []
    for r in db.execute(
        text(
            "SELECT start_s, end_s, title, artist, album, source, confidence, cover_path,"
            " musicbrainz_release_group FROM music_tracks WHERE video_id = :id ORDER BY start_s NULLS LAST"
        ),
        p,
    ).mappings():
        track = dict(r)
        track["cover_url"] = _media_url(track.pop("cover_path"))
        rg = track.pop("musicbrainz_release_group")
        track["musicbrainz_url"] = f"https://musicbrainz.org/release-group/{rg}" if rg else None
        result["music"].append(track)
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
def stream_url(video_id: UUID, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    exists = db.execute(
        text("SELECT 1 FROM videos WHERE id = :id AND removed_at IS NULL"), {"id": video_id}
    ).first()
    if not exists:
        raise HTTPException(404, "Video not found")
    return {"url": sign_path(f"/api/stream/{video_id}", settings.stream_url_ttl_s, user=user.sub)}
