"""Shared business logic used by the API, the CLI and the worker."""

import re
import unicodedata
from datetime import date, datetime

from sqlalchemy import text
from sqlalchemy.engine import Connection


def slugify(name: str) -> str:
    """'  Ancient  Égypt ' -> 'ancient-egypt'. Used to merge near-duplicate tags."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")


def clean_tag_name(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip()


_EPISODE_PATTERNS = [
    re.compile(r"\b(?:part|pt|episode|ep|chapter|deel|aflevering|e)\.?\s*#?\s*(\d{1,3})\b", re.I),
    re.compile(r"\b(\d{1,3})\s*(?:/|of)\s*\d{1,3}\b", re.I),   # "3/8", "3 of 8"
    re.compile(r"^\s*(\d{1,3})(?:\s*[-._)\]]|\s+)"),              # "03 - Title", "3. Title"
    re.compile(r"#(\d{1,3})\b"),
]


def parse_episode(title: str) -> int | None:
    """'Ancient Egypt Part 3' -> 3, '02 - The Pyramids' -> 2. None if there is no number."""
    for pattern in _EPISODE_PATTERNS:
        if m := pattern.search(title):
            return int(m.group(1))
    return None


def get_or_create_series(db: Connection, name: str, drive_folder_id: str | None = None) -> int:
    """Returns the series id for a Drive folder (or name), creating it if needed."""
    name = clean_tag_name(name)
    if drive_folder_id:
        existing = db.execute(
            text("SELECT id, name FROM series WHERE drive_folder_id = :f"), {"f": drive_folder_id}
        ).first()
        if existing:
            if existing.name != name:  # folder renamed on Drive
                db.execute(
                    text("UPDATE series SET name = :n, updated_at = now() WHERE id = :id"),
                    {"n": name, "id": existing.id},
                )
            return existing.id
    base = slugify(name) or "series"
    by_slug = db.execute(text("SELECT id, drive_folder_id FROM series WHERE slug = :s"), {"s": base}).first()
    if by_slug and (drive_folder_id is None or by_slug.drive_folder_id in (None, drive_folder_id)):
        if drive_folder_id and by_slug.drive_folder_id is None:
            db.execute(text("UPDATE series SET drive_folder_id = :f WHERE id = :id"), {"f": drive_folder_id, "id": by_slug.id})
        return by_slug.id
    # Same name as another folder's series: keep both, with distinct slugs.
    slug, n = base, 1
    while db.execute(text("SELECT 1 FROM series WHERE slug = :s"), {"s": slug}).first():
        n += 1
        slug = f"{base}-{n}"
    return db.execute(
        text("INSERT INTO series (drive_folder_id, name, slug) VALUES (:f, :n, :s) RETURNING id"),
        {"f": drive_folder_id, "n": name, "s": slug},
    ).scalar_one()


# Bumped when the analysis improves enough that older videos should get the new results. Such a
# video is refreshed in the background the first time someone watches it (worker refresh_video):
# only new lines and slides are added. 1: passages Gemini refuses (verses) read another way.
ANALYSIS_VERSION = 1


def request_refresh(db: Connection, video_id, admin: bool = False) -> bool:
    """Queues a background refresh of a video analysed with an older version, ahead of the
    queue. Not again while one is waiting, nor within a month of the last try (so a video that
    keeps failing isn't paid for on every visit). Returns True if queued.

    admin=True (an admin's Refresh button): no month rule, and the video is refreshed even if it
    is on the current version (its analysis_version is set back so the worker doesn't skip it)."""
    recent = "" if admin else " OR created_at > now() - interval '30 days'"
    row = db.execute(
        text(
            f"""
            INSERT INTO jobs (video_id, kind, run_after)
            SELECT :id, 'refresh', now() - interval '1 day'
            WHERE NOT EXISTS (
                SELECT 1 FROM jobs WHERE video_id = :id AND kind = 'refresh'
                  AND (status IN ('queued', 'running'){recent}))
            ON CONFLICT DO NOTHING
            RETURNING id
            """
        ),
        {"id": video_id},
    ).first()
    if row and admin:
        db.execute(text("UPDATE videos SET analysis_version = 0 WHERE id = :id"), {"id": video_id})
    return row is not None


OUTDATED = ("status = 'ready' AND analysis_version < :version AND removed_at IS NULL AND duplicate_of IS NULL")


def enqueue(db: Connection, video_id, kind: str = "process") -> bool:
    """Queues a job unless one is already queued or running. Returns True if queued."""
    row = db.execute(
        text(
            """
            INSERT INTO jobs (video_id, kind) VALUES (:video_id, :kind)
            ON CONFLICT (video_id, kind) WHERE status IN ('queued', 'running') DO NOTHING
            RETURNING id
            """
        ),
        {"video_id": video_id, "kind": kind},
    ).first()
    return row is not None


def upsert_video(
    db: Connection,
    *,
    drive_file_id: str,
    title: str | None = None,
    description: str | None = None,
    drive_resource_key: str | None = None,
    telegram_channel: str | None = None,
    telegram_message_id: int | None = None,
    posted_at: datetime | None = None,
    uploaded_on: date | None = None,
    md5_checksum: str | None = None,
    mime_type: str | None = None,
    size_bytes: int | None = None,
    series_id: int | None = None,
    episode: int | None = None,
) -> tuple[dict, bool]:
    """Creates the video or fills in missing fields. Returns (video, created)."""
    row = db.execute(
        text(
            """
            INSERT INTO videos (drive_file_id, drive_resource_key, title, description,
                                telegram_channel, telegram_message_id, posted_at,
                                uploaded_on, uploaded_on_source,
                                md5_checksum, mime_type, size_bytes, series_id, episode)
            VALUES (:drive_file_id, :drive_resource_key, coalesce(:title, ''), :description,
                    :telegram_channel, :telegram_message_id, :posted_at,
                    CAST(:uploaded_on AS date), CASE WHEN CAST(:uploaded_on AS date) IS NULL THEN NULL ELSE 'import' END,
                    :md5_checksum, :mime_type, :size_bytes, :series_id, :episode)
            ON CONFLICT (drive_file_id) DO UPDATE SET
                drive_resource_key  = coalesce(EXCLUDED.drive_resource_key, videos.drive_resource_key),
                title               = CASE WHEN videos.title = '' THEN EXCLUDED.title ELSE videos.title END,
                description         = coalesce(videos.description, EXCLUDED.description),
                telegram_channel    = coalesce(videos.telegram_channel, EXCLUDED.telegram_channel),
                telegram_message_id = coalesce(videos.telegram_message_id, EXCLUDED.telegram_message_id),
                posted_at           = coalesce(videos.posted_at, EXCLUDED.posted_at),
                -- the upload date the script read from the source; one an admin set stays
                uploaded_on         = CASE WHEN videos.uploaded_on_source = 'manual' THEN videos.uploaded_on
                                           ELSE coalesce(EXCLUDED.uploaded_on, videos.uploaded_on) END,
                uploaded_on_source  = CASE WHEN videos.uploaded_on_source = 'manual' THEN 'manual'
                                           WHEN EXCLUDED.uploaded_on IS NOT NULL THEN 'import'
                                           ELSE videos.uploaded_on_source END,
                md5_checksum        = coalesce(EXCLUDED.md5_checksum, videos.md5_checksum),
                mime_type           = coalesce(EXCLUDED.mime_type, videos.mime_type),
                size_bytes          = coalesce(EXCLUDED.size_bytes, videos.size_bytes),
                removed_at          = NULL,           -- back in the Drive folder
                series_id           = coalesce(EXCLUDED.series_id, videos.series_id),
                episode             = coalesce(EXCLUDED.episode, videos.episode),
                updated_at          = now()
            RETURNING *, (xmax = 0) AS created
            """
        ),
        {
            "drive_file_id": drive_file_id,
            "drive_resource_key": drive_resource_key,
            "title": title,
            "description": description,
            "telegram_channel": telegram_channel,
            "telegram_message_id": telegram_message_id,
            "posted_at": posted_at,
            "uploaded_on": uploaded_on,
            "md5_checksum": md5_checksum,
            "mime_type": mime_type,
            "size_bytes": size_bytes,
            "series_id": series_id,
            "episode": episode,
        },
    ).mappings().one()
    video = dict(row)
    created = video.pop("created")

    # Same bytes already uploaded under another Drive file: remember it, don't re-analyse.
    if created and md5_checksum:
        original = db.execute(
            text(
                """
                SELECT id FROM videos
                WHERE md5_checksum = :md5 AND id <> :id AND duplicate_of IS NULL AND removed_at IS NULL
                ORDER BY created_at LIMIT 1
                """
            ),
            {"md5": md5_checksum, "id": video["id"]},
        ).scalar()
        if original:
            db.execute(
                text("UPDATE videos SET duplicate_of = :o WHERE id = :id"),
                {"o": original, "id": video["id"]},
            )
            video["duplicate_of"] = original
    return video, created


def song_key(title: str | None, artist: str | None) -> tuple[str, str]:
    """How the Music page tells songs apart: title and artist, ignoring case and outer spaces
    (the same as lower(trim(...)) in its SQL)."""
    return (title or "").strip().lower(), (artist or "").strip().lower()


def corrected_song(db: Connection, title: str, artist: str | None) -> tuple[str, str | None]:
    """The name an admin gave this song on the Music page, or the name as detected."""
    t, a = song_key(title, artist)
    row = db.execute(
        text("SELECT title, artist FROM music_corrections WHERE from_title = :t AND from_artist = :a"),
        {"t": t, "a": a},
    ).first()
    return (row.title, row.artist) if row else (title, artist)


def get_or_create_tag(db: Connection, name: str, kind: str = "topic") -> dict:
    """The tag with this name (any capitalisation), the tag it was merged into, or a new one."""
    name = clean_tag_name(name)
    slug = slugify(name)
    if not slug:
        raise ValueError("Tag name must contain letters or digits")
    merged = db.execute(
        text(
            "SELECT t.id, t.slug, t.name, t.kind FROM tag_aliases a JOIN tags t ON t.id = a.tag_id"
            " WHERE a.slug = :slug"
        ),
        {"slug": slug},
    ).mappings().first()
    if merged:
        return dict(merged)
    return dict(
        db.execute(
            text(
                """
                INSERT INTO tags (slug, name, kind) VALUES (:slug, :name, :kind)
                ON CONFLICT (slug) DO UPDATE SET slug = EXCLUDED.slug
                RETURNING id, slug, name, kind
                """
            ),
            {"slug": slug, "name": name, "kind": kind},
        ).mappings().one()
    )


def delete_unused_tags(db: Connection, tag_ids=None) -> int:
    """Deletes tags no video has any more (left behind when a re-analysis replaces a video's
    tags), only among tag_ids when given. Tags an admin merged into or marked as different
    are kept, so those decisions stay. Returns how many were deleted."""
    return db.execute(
        text(
            """
            DELETE FROM tags t
            WHERE (CAST(:ids AS bigint[]) IS NULL OR t.id = ANY(CAST(:ids AS bigint[])))
              AND NOT EXISTS (SELECT 1 FROM video_tags vt WHERE vt.tag_id = t.id)
              AND NOT EXISTS (SELECT 1 FROM tag_aliases a WHERE a.tag_id = t.id)
              AND NOT EXISTS (SELECT 1 FROM tag_distinct d WHERE t.id IN (d.tag_a, d.tag_b))
            """
        ),
        {"ids": list(tag_ids) if tag_ids is not None else None},
    ).rowcount
