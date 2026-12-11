"""Command-line tasks.

    # Add every video on Drive (sub folders included) and update series from the folders.
    # --folder-id defaults to DRIVE_ROOT_FOLDER_ID in .env. Safe to run again.
    docker compose exec api python -m app.cli backfill [--folder-id <DRIVE_FOLDER_ID>] [--dry-run]

    # Summary and tags again for every analysed video, from what is stored (after a change to
    # the tagging prompt). Cheap: no downloads, no audio or frame analysis.
    docker compose exec api python -m app.cli retag

    # Existing tags that name a dynasty, royal house or ruling family: lists them (one Gemini
    # call over the tag names); --apply then files exactly that list under the kind "dynasty".
    docker compose exec api python -m app.cli dynasty-tags [--apply]

    # Map coordinates for place and landmark topics not looked up yet (the worker also does this
    # every half hour); --again: all of them again, except pins an admin placed by hand.
    docker compose exec api python -m app.cli geocode [--again]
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


def retag() -> None:
    """Queues every analysed video for the summary and tags again (job kind "retag")."""
    with engine.begin() as db:
        ids = db.execute(
            text("SELECT id FROM videos WHERE removed_at IS NULL AND duplicate_of IS NULL AND analyzed_at IS NOT NULL")
        ).scalars().all()
        queued = sum(bool(enqueue(db, i, kind="retag")) for i in ids)
    print(f"{queued} of {len(ids)} videos queued for new tags (the workers do them next)")


def reprocess(everything: bool, with_music: bool = False) -> None:
    """Queues videos for the full analysis: those without it yet, with --all every video, with
    --with-music the analysed videos that have music (to get their song lyrics in the transcript)."""
    where = "" if everything else " AND analyzed_at IS NULL"
    if with_music:
        where = " AND EXISTS (SELECT 1 FROM music_tracks m WHERE m.video_id = videos.id)"
    with engine.begin() as db:
        ids = db.execute(
            text("SELECT id FROM videos WHERE removed_at IS NULL AND duplicate_of IS NULL" + where)
        ).scalars().all()
        queued = sum(bool(enqueue(db, i)) for i in ids)
    print(f"{len(ids)} videos to analyse, {queued} newly queued (the rest were already in the queue)")


def elements(limit: int | None, video_ids: list[str]) -> None:
    """Queues videos analysed before frames listed their visible elements (job kind "elements":
    the video is downloaded again and only the elements are asked for; newest videos first)."""
    sql = ("SELECT v.id FROM videos v WHERE v.removed_at IS NULL AND v.duplicate_of IS NULL"
           " AND EXISTS (SELECT 1 FROM frames f WHERE f.video_id = v.id AND f.source = 'ai'"
           " AND f.elements_at IS NULL)")
    params: dict = {}
    if video_ids:
        sql += " AND v.id::text = ANY(:ids)"
        params["ids"] = video_ids
    sql += " ORDER BY coalesce(v.uploaded_on, v.posted_at) DESC NULLS LAST"
    if limit:
        sql += " LIMIT :limit"
        params["limit"] = limit
    with engine.begin() as db:
        ids = db.execute(text(sql), params).scalars().all()
        frames = db.execute(text("SELECT count(*) FROM frames WHERE source = 'ai' AND elements_at IS NULL"
                                 " AND video_id = ANY(:ids)"), {"ids": list(ids)}).scalar()
        queued = sum(bool(enqueue(db, i, kind="elements")) for i in ids)
    print(f"{queued} of {len(ids)} videos queued for visible elements ({frames} frames,"
          f" about ${frames * 0.00025:.2f} with Gemini flash-lite; after new videos in the queue)")


def import_dates(data: bytes, apply: bool) -> None:
    """Upload dates from the channel's list (.txt or .docx, read from stdin): prints what matches
    and what not; with --apply stores the matches (never over a date an admin set by hand)."""
    from app.upload_dates import match, parse

    entries = parse(data)
    with engine.connect() as db:
        rows = db.execute(text(
            "SELECT id::text, title, uploaded_on, uploaded_on_source FROM videos"
            " WHERE removed_at IS NULL AND duplicate_of IS NULL")).all()
    current = {r.id: r for r in rows}
    results = match(entries, [(r.id, r.title or "") for r in rows])
    groups: dict[str, list] = {"exact": [], "near": [], "ambiguous": [], "none": [], "later": []}
    for m in results:
        groups[m.how.split()[0]].append(m)
    changes, kept = [], []
    for m in groups["exact"] + groups["near"]:
        v = current[m.video_ids[0]]
        if v.uploaded_on_source == "manual" or v.uploaded_on == m.entry.uploaded_on:
            continue
        if v.uploaded_on and m.entry.uploaded_on > v.uploaded_on and not m.entry.original:
            kept.append((v, m.entry.uploaded_on))   # a re-upload date: the older date stays
            continue
        changes.append((v.id, m.entry.uploaded_on, v.title))
    show = lambda m: m.entry.title or m.entry.file  # noqa: E731
    print(f"{len(entries)} uploads in the list")
    print(f"  {len(groups['exact'])} same title, {len(groups['near'])} nearly the same title")
    for m in groups["near"]:
        print(f"    {m.entry.uploaded_on}  {show(m)!r}  ->  {current[m.video_ids[0]].title!r}  ({m.how})")
    print(f"  {len(groups['ambiguous'])} titles that several videos have (set these on the video page):")
    for m in groups["ambiguous"]:
        print(f"    {m.entry.uploaded_on}  {show(m)!r}  ({len(m.video_ids)} videos)")
    print(f"  {len(groups['later'])} later uploads of a video already matched (the earliest date is used)")
    print(f"  {len(groups['none'])} not in the library:")
    for m in groups["none"]:
        print(f"    {m.entry.uploaded_on}  {show(m)!r}" + (f"  (closest: {m.best!r})" if m.best else ""))
    if kept:
        print(f"  {len(kept)} keep their older date (the list has a later upload, no first publication date):")
        for v, d in kept:
            print(f"    {v.uploaded_on} (list: {d})  {v.title!r}")
    changed = [(vid, d, t) for vid, d, t in changes if current[vid].uploaded_on]
    if changed:
        print(f"  {len(changed)} videos already have another upload date, which changes:")
        for vid, d, t in changed:
            print(f"    {current[vid].uploaded_on} -> {d}  {t!r}")
    first = [(vid, d, t) for vid, d, t in changes if not current[vid].uploaded_on]
    if first:
        print(f"  {len(first)} videos get their first upload date:")
        for _, d, t in sorted(first, key=lambda c: c[1]):
            print(f"    {d}  {t!r}")
    print(f"{len(changes)} videos get a new upload date ({len(first)} had none)"
          + ("" if apply else " (nothing changed: add --apply)"))
    if apply and changes:
        with engine.begin() as db:
            db.execute(
                text("UPDATE videos SET uploaded_on = :d, uploaded_on_source = 'import'"
                     " WHERE id = CAST(:id AS uuid) AND uploaded_on_source IS DISTINCT FROM 'manual'"),
                [{"id": vid, "d": d} for vid, d, _ in changes],
            )
        print("stored")


DYNASTY_PROMPT = """Below is a list of tags from a video library, one per line as "id: name".
Return the ids of the tags that name a dynasty, royal house or ruling family as a whole
("Habsburg", "House of Savoy", "Tudors", "Ming dynasty", "Medici", "Romanovs", "Rothschild family",
"Merovingians", "Ptolemaic dynasty"). Not: a single member ("Otto von Habsburg", "Mary Stuart"),
a country or empire ("Ottoman Empire", "Russia"), a period named as an era ("Ming period"), or
anything else. When unsure, leave it out."""


def dynasty_tags(apply: bool) -> None:
    """Re-files existing tags that are dynasties. Without --apply: asks Gemini, prints the list
    and saves it. With --apply: re-files exactly that saved list (what you reviewed), so a second
    Gemini answer can't slip in other tags."""
    import json
    from pathlib import Path

    saved = Path(settings.work_dir) / ".dynasty-tags.json"
    if apply:
        if not saved.exists():
            print("List them first: make dynasty-tags (then check the list, then ARGS=--apply)")
            return
        ids = json.loads(saved.read_text())
        with engine.begin() as db:
            names = db.execute(
                text("UPDATE tags SET kind = 'dynasty' WHERE id = ANY(:ids) RETURNING name"), {"ids": ids}
            ).scalars().all()
        saved.unlink()
        print(f"{len(names)} tags filed under Dynasties: {', '.join(names)}")
        return

    from worker import gemini  # the worker's Gemini client; same image

    with engine.connect() as db:
        rows = db.execute(
            text(
                "SELECT t.id, t.name, t.kind, count(vt.video_id) AS videos FROM tags t"
                " LEFT JOIN video_tags vt ON vt.tag_id = t.id WHERE t.kind <> 'dynasty'"
                " GROUP BY t.id ORDER BY t.id"
            )
        ).mappings().all()
    by_id = {r["id"]: r for r in rows}
    listing = "\n".join(f"{r['id']}: {r['name']}" for r in rows)
    schema = {"type": "OBJECT", "properties": {"ids": {"type": "ARRAY", "items": {"type": "INTEGER"}}},
              "required": ["ids"]}
    usage = gemini.Usage()
    result = gemini.generate_json([DYNASTY_PROMPT, listing], schema, usage, "dynasty-tags")
    found = sorted({i for i in result.get("ids", []) if i in by_id}, key=lambda i: -by_id[i]["videos"])
    for i in found:
        r = by_id[i]
        print(f"  {r['name']}  ({r['kind']} -> dynasty, {r['videos']} videos)")
    print(f"{len(found)} of {len(rows)} tags are dynasties  [{usage}]")
    if not found:
        return
    saved.write_text(json.dumps(found))
    print("Nothing changed yet. If the list is right: make dynasty-tags ARGS=--apply\n"
          "(a wrong one can be changed afterwards by hand; running the list again asks Gemini again)")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("backfill", help="Add all Drive videos and update series from the sub folders")
    b.add_argument("--folder-id", default=settings.drive_root_folder_id or None)
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--allow-mass-removal", action="store_true", help="remove even if many videos are gone")
    sub.add_parser("status", help="Show processing progress")
    sub.add_parser("retag", help="Summary and tags again for every analysed video, from stored data")
    dy = sub.add_parser("dynasty-tags", help="Find existing tags that are dynasties (--apply to re-file them)")
    dy.add_argument("--apply", action="store_true")
    g = sub.add_parser("geocode", help="Map coordinates for place and landmark topics")
    g.add_argument("--again", action="store_true", help="look up every place again (not hand-placed ones)")
    r = sub.add_parser("reprocess", help="Queue videos for the AI analysis")
    r.add_argument("--all", action="store_true", help="also videos that were analysed already")
    r.add_argument("--with-music", action="store_true",
                   help="only videos with music (to get their song lyrics; about $0.09 each)")
    rw = sub.add_parser("related-words", help="Search words for topics (\"spaceships\" finds UFO)")
    rw.add_argument("--again", action="store_true", help="write them again for every topic")
    el = sub.add_parser("elements", help="List the visible elements in frames of already analysed videos")
    el.add_argument("--limit", type=int, help="only this many videos (newest first)")
    el.add_argument("--video", action="append", default=[], help="only this video id (repeatable)")
    imp = sub.add_parser("import-dates", help="Upload dates from the channel's list (.txt or .docx on stdin)")
    imp.add_argument("--apply", action="store_true", help="store them (without: only the report)")
    d = sub.add_parser("duplicates", help="List identical videos in a Drive folder (read-only)")
    d.add_argument("--folder-id", default=settings.drive_root_folder_id or None)
    args = parser.parse_args()
    if args.command == "retag":
        return retag()
    if args.command == "dynasty-tags":
        return dynasty_tags(args.apply)
    if args.command == "geocode":
        from worker.geocode import geocode  # the worker's Gemini client; same image

        r = geocode(args.again)
        print(f"{r['looked_up']} looked up: {r['placed']} on the map, {r['not_on_map']} not on Earth or too vague"
              f"  [{r['usage']}]")
        return
    if args.command == "status":
        status()
        return
    if args.command == "reprocess":
        reprocess(args.all, args.with_music)
        return
    if args.command == "related-words":
        from worker.related import relate_tags  # the worker's Gemini client; same image

        r = relate_tags(args.again)
        print(f"{r['done']} of {r['topics']} topics got search words  [{r['usage']}]")
        return
    if args.command == "import-dates":
        if sys.stdin.isatty():
            sys.exit("Give the list on stdin: make import-dates FILE=dates.txt")
        import_dates(sys.stdin.buffer.read(), args.apply)
        return
    if args.command == "elements":
        elements(args.limit, args.video)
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
                allow_mass_removal=args.allow_mass_removal,
            )
        except DriveError as exc:
            sys.exit(str(exc))
        print(str(stats) + ("  (dry run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
