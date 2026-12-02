"""Command-line tasks.

    # Add every video on Drive (sub folders included) and update series from the folders.
    # --folder-id defaults to DRIVE_ROOT_FOLDER_ID in .env. Safe to run again.
    docker compose exec api python -m app.cli backfill [--folder-id <DRIVE_FOLDER_ID>] [--dry-run]
"""

import argparse
import sys
from collections import defaultdict

from sqlalchemy import text

from app import drive
from app.config import settings
from app.db import engine
from app.drive import DriveError
from app.services import enqueue
from app.sync import sync_drive


def duplicates(folder_id: str) -> None:
    """Read-only: lists identical videos (same bytes) inside a Drive folder and its sub folders,
    and videos in it that are identical to one already in Lens elsewhere."""
    root = drive.check_folder(folder_id)
    print(f"Scanning '{root.get('name')}' and its sub folders…")
    by_md5: dict[str, list[tuple[dict, str]]] = defaultdict(list)
    files = no_md5 = 0
    for f, path in drive.walk_videos(folder_id):
        files += 1
        where = " / ".join(p["name"] for p in path) or "(top level)"
        if f.get("md5Checksum"):
            by_md5[f["md5Checksum"]].append((f, where))
        else:
            no_md5 += 1

    def size(f: dict) -> str:
        return f"{int(f['size']) / 1e6:.0f} MB" if f.get("size") else "? MB"

    groups = [g for g in by_md5.values() if len(g) > 1]
    print(f"\n== Identical videos inside this folder: {len(groups)} groups, "
          f"{sum(len(g) - 1 for g in groups)} extra copies ==")
    for g in sorted(groups, key=lambda g: g[0][0]["name"].lower()):
        print(f"\n{size(g[0][0])}")
        for f, where in g:
            print(f"  {where}  ›  {f['name']}   [{f['id']}]")

    with engine.connect() as db:
        known = db.execute(
            text("SELECT md5_checksum, drive_file_id, title FROM videos"
                 " WHERE md5_checksum = ANY(:m) AND duplicate_of IS NULL"),
            {"m": list(by_md5)},
        ).all()
    ids_here = {f["id"] for g in by_md5.values() for f, _ in g}
    elsewhere = [(by_md5[k.md5_checksum], k) for k in known if k.drive_file_id not in ids_here]
    print(f"\n== Videos here identical to one already in Lens elsewhere: {len(elsewhere)} ==")
    for g, k in sorted(elsewhere, key=lambda x: x[1].title.lower()):
        for f, where in g:
            print(f"  {where}  ›  {f['name']}   =  Lens: {k.title}   [{k.drive_file_id}]")
    print(f"\nfiles: {files}  without checksum (not compared): {no_md5}")


def status() -> None:
    """Processing progress: what's done, what's left, how fast it goes, what failed."""
    with engine.connect() as db:
        q = lambda sql: db.execute(text(sql)).all()  # noqa: E731
        visible = "removed_at IS NULL AND duplicate_of IS NULL"
        counts = dict(q(f"SELECT status, count(*) FROM videos WHERE {visible} GROUP BY status"))
        total = sum(counts.values())
        done = q(f"SELECT count(*) FROM videos WHERE {visible} AND analyzed_at IS NOT NULL")[0][0]
        only_thumb = counts.get("ready", 0) - done
        last_hour = q("SELECT count(*) FROM jobs WHERE status = 'done' AND finished_at > now() - interval '1 hour'")[0][0]
        running = q(
            "SELECT v.title, j.locked_at FROM jobs j JOIN videos v ON v.id = j.video_id"
            " WHERE j.status = 'running' ORDER BY j.locked_at"
        )
        failed = q(f"SELECT title, error FROM videos WHERE {visible} AND status = 'failed' ORDER BY updated_at DESC LIMIT 10")
        retrying = q("SELECT count(*) FROM jobs WHERE status = 'queued' AND attempts > 0")[0][0]

    pct = f"{100 * done / total:.0f}%" if total else "-"
    print(f"Videos: {done} of {total} analysed ({pct})")
    if only_thumb > 0:
        print(f"  watchable, not analysed yet: {only_thumb}  (queue them with: make reprocess)")
    for st in ("pending", "processing", "failed"):
        if counts.get(st):
            print(f"  {st:<11} {counts[st]}")
    left = total - done
    if last_hour:
        hours = left / last_hour
        print(f"Speed: {last_hour} in the last hour, about {hours:.1f} hours to go")
    else:
        print("Speed: nothing finished in the last hour (worker stopped or busy with a long video?)")
    for title, started in running:
        print(f"Now: {title}  (since {started:%H:%M:%S} UTC)")
    if retrying:
        print(f"Waiting to retry after an error: {retrying}")
    if failed:
        print("Failed (gave up after retries):")
        for title, error in failed:
            print(f"  {title}: {(error or '')[:150]}")


def reprocess(everything: bool) -> None:
    """Queues videos for the full analysis: those without it yet, or with --all every video."""
    with engine.begin() as db:
        ids = db.execute(
            text(
                "SELECT id FROM videos WHERE removed_at IS NULL AND duplicate_of IS NULL"
                + ("" if everything else " AND analyzed_at IS NULL")
            )
        ).scalars().all()
        queued = sum(bool(enqueue(db, i)) for i in ids)
    print(f"{len(ids)} videos to analyse, {queued} newly queued (the rest were already in the queue)")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("backfill", help="Add all Drive videos and update series from the sub folders")
    b.add_argument("--folder-id", default=settings.drive_root_folder_id or None)
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--allow-mass-removal", action="store_true", help="remove even if many videos are gone")
    sub.add_parser("status", help="Show processing progress")
    r = sub.add_parser("reprocess", help="Queue videos for the AI analysis")
    r.add_argument("--all", action="store_true", help="also videos that were analysed already")
    d = sub.add_parser("duplicates", help="List identical videos in a Drive folder (read-only)")
    d.add_argument("--folder-id", default=settings.drive_root_folder_id or None)
    args = parser.parse_args()
    if args.command == "status":
        status()
        return
    if args.command == "reprocess":
        reprocess(args.all)
        return
    if args.command == "duplicates":
        if not args.folder_id:
            sys.exit("No folder: pass --folder-id or set DRIVE_ROOT_FOLDER_ID in .env")
        try:
            duplicates(args.folder_id)
        except DriveError as exc:
            sys.exit(str(exc))
    if args.command == "backfill":
        if not args.folder_id:
            sys.exit("No folder: pass --folder-id or set DRIVE_ROOT_FOLDER_ID in .env")
        try:
            stats = sync_drive(
                args.folder_id,
                dry_run=args.dry_run,
                log=print,
                root_resource_key=settings.drive_root_folder_resource_key or None,
                allow_mass_removal=args.allow_mass_removal,
            )
        except DriveError as exc:
            sys.exit(str(exc))
        print(str(stats) + ("  (dry run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
