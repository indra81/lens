"""All music heard in the videos, one entry per song, with the videos (and moments) it plays in."""

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.signing import sign_path

router = APIRouter(prefix="/api", tags=["music"])


def _media_url(path: str | None) -> str | None:
    return sign_path(f"/api/media/{path}") if path else None


@router.get("/music")
def music(db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    # The same song can be stored for many videos (and twice in one video); it is grouped by
    # title + artist, ignoring case. Album and cover come from whichever row has them.
    rows = db.execute(
        text(
            """
            WITH plays AS (
                SELECT lower(trim(m.title)) AS t_key, lower(trim(coalesce(m.artist, ''))) AS a_key,
                       m.title, m.artist, m.album, m.cover_path, m.musicbrainz_release_group, m.source,
                       m.start_s, v.id AS video_id, v.title AS video_title, v.thumbnail_path,
                       coalesce(v.uploaded_on, v.posted_at) AS posted_at
                FROM music_tracks m
                JOIN videos v ON v.id = m.video_id
                WHERE m.title IS NOT NULL AND trim(m.title) <> ''
                  AND v.status = 'ready' AND v.duplicate_of IS NULL AND v.removed_at IS NULL
            ),
            per_video AS (
                SELECT t_key, a_key, video_id, video_title, thumbnail_path, posted_at,
                       array_agg(start_s ORDER BY start_s) FILTER (WHERE start_s IS NOT NULL) AS times
                FROM plays
                GROUP BY t_key, a_key, video_id, video_title, thumbnail_path, posted_at
            )
            SELECT (array_agg(p.title))[1] AS title,
                   (array_agg(p.artist) FILTER (WHERE p.artist IS NOT NULL))[1] AS artist,
                   (array_agg(p.album) FILTER (WHERE p.album IS NOT NULL))[1] AS album,
                   (array_agg(p.cover_path) FILTER (WHERE p.cover_path IS NOT NULL))[1] AS cover_path,
                   (array_agg(p.musicbrainz_release_group)
                        FILTER (WHERE p.musicbrainz_release_group IS NOT NULL))[1] AS release_group,
                   bool_or(p.source = 'acoustid') AS fingerprinted,
                   (SELECT json_agg(json_build_object('video_id', pv.video_id, 'title', pv.video_title,
                                                      'thumbnail_path', pv.thumbnail_path, 'times', pv.times)
                                    ORDER BY pv.posted_at DESC NULLS LAST)
                    FROM per_video pv WHERE pv.t_key = p.t_key AND pv.a_key = p.a_key) AS videos
            FROM plays p
            GROUP BY p.t_key, p.a_key
            ORDER BY count(DISTINCT p.video_id) DESC, (array_agg(p.title))[1]
            """
        )
    ).mappings()
    songs = []
    for r in rows:
        song = dict(r)
        song["cover_url"] = _media_url(song.pop("cover_path"))
        rg = song.pop("release_group")
        song["musicbrainz_url"] = f"https://musicbrainz.org/release-group/{rg}" if rg else None
        for v in song["videos"]:
            v["thumbnail_url"] = _media_url(v.pop("thumbnail_path"))
            v["times"] = v["times"] or []
        songs.append(song)
    return songs
