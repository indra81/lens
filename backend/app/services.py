"""Shared business logic used by the API, the CLI and the worker."""

import re
import unicodedata
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.engine import Connection


def slugify(name: str) -> str:
    """'  Ancient  Égypt ' -> 'ancient-egypt'. Used to merge near-duplicate tags."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")


def clean_tag_name(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip()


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
    md5_checksum: str | None = None,
    mime_type: str | None = None,
    size_bytes: int | None = None,
) -> tuple[dict, bool]:
    """Creates the video or fills in missing fields. Returns (video, created)."""
    row = db.execute(
        text(
            """
            INSERT INTO videos (drive_file_id, drive_resource_key, title, description,
                                telegram_channel, telegram_message_id, posted_at,
                                md5_checksum, mime_type, size_bytes)
            VALUES (:drive_file_id, :drive_resource_key, coalesce(:title, ''), :description,
                    :telegram_channel, :telegram_message_id, :posted_at,
                    :md5_checksum, :mime_type, :size_bytes)
            ON CONFLICT (drive_file_id) DO UPDATE SET
                drive_resource_key  = coalesce(EXCLUDED.drive_resource_key, videos.drive_resource_key),
                title               = CASE WHEN videos.title = '' THEN EXCLUDED.title ELSE videos.title END,
                description         = coalesce(videos.description, EXCLUDED.description),
                telegram_channel    = coalesce(videos.telegram_channel, EXCLUDED.telegram_channel),
                telegram_message_id = coalesce(videos.telegram_message_id, EXCLUDED.telegram_message_id),
                posted_at           = coalesce(videos.posted_at, EXCLUDED.posted_at),
                md5_checksum        = coalesce(EXCLUDED.md5_checksum, videos.md5_checksum),
                mime_type           = coalesce(EXCLUDED.mime_type, videos.mime_type),
                size_bytes          = coalesce(EXCLUDED.size_bytes, videos.size_bytes),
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
            "md5_checksum": md5_checksum,
            "mime_type": mime_type,
            "size_bytes": size_bytes,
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
                WHERE md5_checksum = :md5 AND id <> :id AND duplicate_of IS NULL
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


def get_or_create_tag(db: Connection, name: str, kind: str = "topic") -> dict:
    name = clean_tag_name(name)
    slug = slugify(name)
    if not slug:
        raise ValueError("Tag name must contain letters or digits")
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
