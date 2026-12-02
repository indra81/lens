"""Keeps Lens in step with the Drive folder.

Drive is the source of truth:
- Series: a video's series is the sub folder it sits in. The Telegram script uploads new videos
  to the main folder; once you move one into a series sub folder, the next sync puts it in that
  series (and moving it back out removes it again).
- New files: videos the script failed to register are picked up.
- Gone files: a video whose file is no longer in the folder is removed from Lens (hidden, and
  restored if the file comes back). If an identical copy (same bytes) is still in the folder,
  the video moves over to that copy instead, keeping its analysis, notes and tags.

Used by `python -m app.cli backfill` and, every DRIVE_SYNC_MINUTES, by the worker.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text

from app import drive
from app.db import engine
from app.services import enqueue, get_or_create_series, parse_episode, slugify, upsert_video

# Safety net: if a sync would remove more than this share of all videos (a wrong folder ID,
# a sharing change, a Drive hiccup), it removes nothing and says so. --allow-mass-removal overrides.
MASS_REMOVAL_SHARE = 0.25
MASS_REMOVAL_MIN = 20


@dataclass
class SyncStats:
    files: int = 0
    new: int = 0
    queued: int = 0
    duplicates: int = 0
    series_changes: int = 0
    moved_to_copy: int = 0
    removed: int = 0
    removal_skipped: int = 0
    series: set[str] = field(default_factory=set)

    def __str__(self) -> str:
        text_ = (
            f"files: {self.files}  series: {len(self.series)}  new: {self.new}  queued: {self.queued}"
            f"  series changes: {self.series_changes}  duplicates: {self.duplicates}"
            f"  moved to identical copy: {self.moved_to_copy}  removed: {self.removed}"
        )
        if self.removal_skipped:
            text_ += f"  NOT removed (safety limit): {self.removal_skipped}"
        return text_


@dataclass
class SeenFile:
    file: dict
    title: str
    path: tuple[dict, ...]
    series_name: str | None
    episode: int | None


def sync_drive(
    root_folder_id: str,
    dry_run: bool = False,
    log: Callable[[str], None] | None = None,
    root_resource_key: str | None = None,
    allow_mass_removal: bool = False,
) -> SyncStats:
    stats = SyncStats()
    root = drive.check_folder(root_folder_id, root_resource_key)
    if log:
        log(f"Reading Drive folder '{root.get('name')}' and its sub folders…")

    seen: dict[str, SeenFile] = {}
    for f, path in drive.walk_videos(root_folder_id, root_resource_key):
        stats.files += 1
        title = f.get("name", "").rsplit(".", 1)[0]
        # The folder the video sits in is its series ("Series / Season 1" when nested).
        series_name = " / ".join(p["name"] for p in path) or None
        episode = parse_episode(title) if series_name else None
        seen[f["id"]] = SeenFile(f, title, path, series_name, episode)
        if series_name:
            stats.series.add(path[-1]["id"])

        if dry_run:
            if log:
                where = f"[{series_name}{f' #{episode}' if episode else ''}] " if series_name else ""
                log(f"{f['id']}  {where}{title}")
            continue

        # One transaction per file, so an interrupted run keeps what it did.
        with engine.begin() as db:
            series_id = get_or_create_series(db, series_name, path[-1]["id"]) if series_name else None
            video, created = upsert_video(
                db,
                drive_file_id=f["id"],
                drive_resource_key=f.get("resourceKey"),
                title=title,
                description=f.get("description"),
                posted_at=datetime.fromisoformat(f["createdTime"].replace("Z", "+00:00")) if f.get("createdTime") else None,
                md5_checksum=f.get("md5Checksum"),
                mime_type=f.get("mimeType"),
                size_bytes=int(f["size"]) if f.get("size") else None,
            )
            # Follow the folder exactly: into a series, to another one, or back out.
            changed = db.execute(
                text(
                    """
                    UPDATE videos SET series_id = :s, episode = :e, updated_at = now()
                    WHERE id = :id AND (series_id IS DISTINCT FROM :s OR episode IS DISTINCT FROM :e)
                    RETURNING id
                    """
                ),
                {"s": series_id, "e": episode, "id": video["id"]},
            ).first()
            if changed and not created:
                stats.series_changes += 1
                if log:
                    log(f"{title}: now in {series_name or 'no series'}")
            stats.new += created
            if video["duplicate_of"]:
                stats.duplicates += 1
            elif video["status"] in ("pending", "failed") and enqueue(db, video["id"]):
                stats.queued += 1

    _reconcile_gone(seen, stats, dry_run, log, allow_mass_removal)
    if not dry_run and not stats.removal_skipped:
        _drop_empty_series()
    return stats


def _drop_empty_series() -> None:
    """Deletes series whose folder no longer holds any video (deleted or replaced folders),
    then gives the remaining series their plain slug back where it became free."""
    with engine.begin() as db:
        db.execute(
            text(
                """
                DELETE FROM series s
                WHERE NOT EXISTS (SELECT 1 FROM videos v WHERE v.series_id = s.id AND v.removed_at IS NULL)
                """
            )
        )
        # "nest-3" stays "nest-3" when the series is called "Nest 3"; only "-2"-style suffixes
        # added to avoid a clash are dropped.
        for sid, name, slug in db.execute(text("SELECT id, name, slug FROM series")).all():
            base = slugify(name) or "series"
            if slug != base and slug.startswith(base + "-") and slug[len(base) + 1:].isdigit():
                if not db.execute(text("SELECT 1 FROM series WHERE slug = :b"), {"b": base}).first():
                    db.execute(text("UPDATE series SET slug = :b WHERE id = :id"), {"b": base, "id": sid})


def _reconcile_gone(
    seen: dict[str, SeenFile],
    stats: SyncStats,
    dry_run: bool,
    log: Callable[[str], None] | None,
    allow_mass_removal: bool,
) -> None:
    """Handles videos in Lens whose file is no longer in the Drive folder.

    Only runs after a complete walk of the folder, so a half-read folder never removes anything.
    """
    with engine.connect() as db:
        active = db.execute(
            text("SELECT id, drive_file_id, md5_checksum, title, duplicate_of FROM videos WHERE removed_at IS NULL")
        ).all()
    by_file = {v.drive_file_id: v for v in active}
    gone = [v for v in active if v.drive_file_id not in seen]
    if not gone:
        return

    # Files in the folder by checksum, to find an identical copy for each gone video. A copy
    # may take over only if it isn't an analysed original itself (in Lens it is new, or marked
    # as a duplicate), and each copy is used once.
    copies: dict[str, list[str]] = {}
    for file_id, s in seen.items():
        md5 = s.file.get("md5Checksum")
        row = by_file.get(file_id)
        if md5 and (row is None or row.duplicate_of is not None):
            copies.setdefault(md5, []).append(file_id)

    plan: list[tuple[object, str | None]] = []  # (gone video, copy file id or None = remove)
    for v in sorted(gone, key=lambda v: v.duplicate_of is not None):  # originals pick first
        candidates = copies.get(v.md5_checksum or "", [])
        plan.append((v, candidates.pop(0) if candidates else None))

    removals = [v for v, copy in plan if copy is None]
    limit = max(MASS_REMOVAL_MIN, int(len(active) * MASS_REMOVAL_SHARE))
    skip_removals = len(removals) > limit and not allow_mass_removal
    if skip_removals:
        # Something looks wrong (wrong folder, lost access): change nothing at all.
        stats.removal_skipped = len(removals)
        msg = (
            f"{len(removals)} videos are no longer in the Drive folder, more than the safety limit"
            f" of {limit}. Nothing was removed or moved. If that is correct, run:"
            " make backfill ARGS=--allow-mass-removal"
        )
        if log:
            log(msg)
        else:
            import logging

            logging.getLogger("sync").warning(msg)
        return

    for v, copy_id in plan:
        if copy_id:
            stats.moved_to_copy += 1
            if log and (dry_run or v.duplicate_of is None):
                log(f"{v.title}: moves to identical copy '{seen[copy_id].title}'")
            if not dry_run:
                _move_to_copy(v, seen[copy_id])
        else:
            stats.removed += 1
            if log:
                log(f"{v.title}: removed (no longer in the Drive folder)")
            if not dry_run:
                with engine.begin() as db:
                    db.execute(text("UPDATE videos SET removed_at = now(), updated_at = now() WHERE id = :id"), {"id": v.id})
                    db.execute(text("DELETE FROM jobs WHERE video_id = :id AND status = 'queued'"), {"id": v.id})


def _move_to_copy(video, copy: SeenFile) -> None:
    """Points an existing video (with its analysis, notes and tags) at an identical Drive file."""
    f = copy.file
    with engine.begin() as db:
        # The copy may already be in Lens as a duplicate: fold it into this video.
        copy_row = db.execute(text("SELECT id FROM videos WHERE drive_file_id = :f"), {"f": f["id"]}).scalar()
        if copy_row and copy_row != video.id:
            db.execute(text("UPDATE videos SET duplicate_of = :v WHERE duplicate_of = :c"), {"v": video.id, "c": copy_row})
            db.execute(text("DELETE FROM videos WHERE id = :c"), {"c": copy_row})
        series_id = get_or_create_series(db, copy.series_name, copy.path[-1]["id"]) if copy.series_name else None
        db.execute(
            text(
                """
                UPDATE videos SET drive_file_id = :f, drive_resource_key = :rk, title = :title,
                                  series_id = :s, episode = :e, updated_at = now()
                WHERE id = :id
                """
            ),
            {
                "f": f["id"],
                "rk": f.get("resourceKey"),
                "title": copy.title,
                "s": series_id,
                "e": copy.episode,
                "id": video.id,
            },
        )
