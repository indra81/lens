"""Command-line tasks.

    # Queue every video already in the Drive folder (the ~1200 existing ones):
    docker compose exec api python -m app.cli backfill --folder-id <DRIVE_FOLDER_ID> [--dry-run]
"""

import argparse
from datetime import datetime

from app import drive
from app.db import engine
from app.services import enqueue, upsert_video


def backfill(folder_id: str, dry_run: bool) -> None:
    seen = created = queued = duplicates = 0
    for f in drive.list_videos_in_folder(folder_id):
        seen += 1
        if dry_run:
            print(f"{f['id']}  {f.get('name')}")
            continue
        # One transaction per file, so an interrupted run keeps what it did.
        with engine.begin() as db:
            video, was_created = upsert_video(
                db,
                drive_file_id=f["id"],
                drive_resource_key=f.get("resourceKey"),
                title=f.get("name", "").rsplit(".", 1)[0],
                description=f.get("description"),
                posted_at=datetime.fromisoformat(f["createdTime"].replace("Z", "+00:00")) if f.get("createdTime") else None,
                md5_checksum=f.get("md5Checksum"),
                mime_type=f.get("mimeType"),
                size_bytes=int(f["size"]) if f.get("size") else None,
            )
            created += was_created
            if video["duplicate_of"]:
                duplicates += 1
            elif video["status"] in ("pending", "failed") and enqueue(db, video["id"]):
                queued += 1
    print(f"files: {seen}  new: {created}  queued: {queued}  duplicates: {duplicates}" + ("  (dry run)" if dry_run else ""))


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("backfill", help="Register and queue all videos in a Drive folder")
    b.add_argument("--folder-id", required=True)
    b.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.command == "backfill":
        backfill(args.folder_id, args.dry_run)


if __name__ == "__main__":
    main()
