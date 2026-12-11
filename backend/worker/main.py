"""Worker loop: claims one job at a time and runs the analysis pipeline.

    python -m worker.main
"""

import logging
import os
import signal
import socket
import time
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.config import settings
from app import drive, mailer
from app.db import engine
from app.sync import sync_drive
from worker import dub, queue
from worker.geocode import geocode
from worker.related import relate_tags
from worker.gemini import GeminiOutOfCredits
from worker.pipeline import describe_added, process_video, refresh_video, rescan_elements, retag_video

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("worker")

IDLE_SLEEP_S = 10
OFFLINE_SLEEP_S = 30
NO_CREDITS_SLEEP_S = 600
# Shared by all workers (same volume): exists while the credits are used up, so only one
# email goes out per outage, plus one when processing works again.
NO_CREDITS_FLAG = Path(settings.work_dir) / ".gemini-credits-used-up"
NO_CREDITS_REMIND_S = 24 * 3600
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
# Every job needs these: Drive for the video, Gemini for the analysis.
ONLINE_CHECK_HOSTS = ("www.googleapis.com", "generativelanguage.googleapis.com")

_stopping = False
_last_sync = 0.0
_last_geocode = 0.0
GEOCODE_EVERY_S = 1800


def _maybe_sync_drive() -> None:
    """Every DRIVE_SYNC_MINUTES: add videos the script missed and follow series folder moves."""
    global _last_sync
    if not (settings.drive_sync_minutes and settings.drive_root_folder_id and drive.is_configured()):
        return
    if time.time() - _last_sync < settings.drive_sync_minutes * 60:
        return
    _last_sync = time.time()
    try:
        log.info(
            "drive sync: %s",
            sync_drive(settings.drive_root_folder_id),
        )
    except Exception as exc:  # noqa: BLE001 — a failed sync must not stop video processing
        log.error("drive sync failed: %s", exc)


def _maybe_geocode() -> None:
    """Every half hour: map coordinates for place and landmark topics new videos brought in
    (one small Gemini call, only when there are any)."""
    global _last_geocode
    if time.time() - _last_geocode < GEOCODE_EVERY_S:
        return
    _last_geocode = time.time()
    try:
        geocode()
    except Exception as exc:  # noqa: BLE001 — the map can wait; video processing must not
        log.error("geocode failed: %s", exc)
    try:
        relate_tags()  # search words for new topics
    except Exception as exc:  # noqa: BLE001 — same: topic search can wait
        log.error("related words failed: %s", exc)


def online(hosts=ONLINE_CHECK_HOSTS, timeout: float = 5) -> bool:
    """True when the internet is reachable: a TCP connection to any of the hosts works.

    Lets the worker tell a network outage (laptop offline or just woken up, wifi down) from a
    real failure, so an outage doesn't use up the videos' attempts."""
    for host in hosts:
        try:
            socket.create_connection((host, 443), timeout=timeout).close()
            return True
        except OSError:
            continue
    return False


def _wait_until_online() -> None:
    if online():
        return
    log.warning("offline: no internet, waiting before taking the next video")
    while not _stopping and not online():
        time.sleep(OFFLINE_SLEEP_S)
    if not _stopping:
        log.info("back online")


def _alert_no_credits(error: str) -> None:
    """Emails once per outage (again after a day if it lasts). The flag file is created
    atomically, so with several workers hitting the same 402 only one of them sends."""
    try:
        if NO_CREDITS_FLAG.exists() and time.time() - NO_CREDITS_FLAG.stat().st_mtime > NO_CREDITS_REMIND_S:
            NO_CREDITS_FLAG.unlink(missing_ok=True)
        fd = os.open(NO_CREDITS_FLAG, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        return
    except OSError as exc:
        log.warning("credits flag: %s", exc)
    mailer.send_email(
        "Gemini credits used up: video processing paused",
        "The Gemini API answered: " + error + "\n\n"
        "Video processing is paused; no videos fail meanwhile. Add credits at "
        "https://aistudio.google.com (Billing). The workers check again every "
        f"{NO_CREDITS_SLEEP_S // 60} minutes and continue on their own.\n",
    )


def _alert_resumed() -> None:
    """After a job succeeds: if processing had stopped for lack of credits, say it runs again."""
    try:
        NO_CREDITS_FLAG.unlink()
    except FileNotFoundError:
        return
    except OSError:
        return
    mailer.send_email("Video processing running again", "Gemini works again; the workers are processing videos.\n")


def _sleep(seconds: float) -> None:
    """Sleeps, but wakes up promptly when the worker is asked to stop."""
    end = time.time() + seconds
    while not _stopping and time.time() < end:
        time.sleep(min(5, end - time.time()))


def _stop(*_):
    global _stopping
    log.info("stopping after the current job")
    _stopping = True


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("worker %s started", WORKER_ID)
    last_stale_check = 0.0

    while not _stopping:
        try:
            if time.time() - last_stale_check > 600:
                if n := queue.requeue_stale():
                    log.warning("requeued %d stale jobs", n)
                last_stale_check = time.time()
            _wait_until_online()
            if _stopping:
                break
            _maybe_sync_drive()
            _maybe_geocode()
            # A dub a member asked for goes before the analysis queue (a few minutes, no Gemini).
            if dub_job := dub.claim():
                log.info("dub: video %s into %s", dub_job["video_id"], dub_job["lang"])
                dub.run(dub_job)
                continue
            job = queue.claim(WORKER_ID)
        except DBAPIError as exc:
            # Database restarting, or migrations not applied yet: wait and retry.
            log.warning("database not ready: %s", exc.orig)
            time.sleep(IDLE_SLEEP_S)
            continue

        if job is None:
            time.sleep(IDLE_SLEEP_S)
            continue

        log.info("job %s: video %s (attempt %s)", job["id"], job["video_id"], job["attempts"])
        try:
            if job["kind"] == "retag":
                retag_video(job["video_id"])
            elif job["kind"] == "refresh":
                refresh_video(job["video_id"])
            elif job["kind"] == "describe":
                describe_added(job["video_id"])
            elif job["kind"] == "elements":
                rescan_elements(job["video_id"])
            else:
                process_video(job["video_id"])
            queue.complete(job["id"])
            log.info("job %s done", job["id"])
            _alert_resumed()
        except GeminiOutOfCredits as exc:
            # Every other video would fail the same way: put this one back without using up an
            # attempt and pause. Ten minutes later the next video is tried as the check.
            log.error("Gemini credits are used up (%s). Add credits in AI Studio; "
                      "pausing %d minutes, then trying again", exc, NO_CREDITS_SLEEP_S // 60)
            queue.release(job)
            _alert_no_credits(str(exc))
            _sleep(NO_CREDITS_SLEEP_S)
            continue
        except Exception as exc:  # noqa: BLE001 — any failure goes back to the queue
            if not online():
                # The network went away during the job: not the video's fault. Back in the
                # queue without using up an attempt; the loop waits until we're online again.
                log.warning("job %s interrupted by a network outage (%s); it will run again",
                            job["id"], type(exc).__name__)
                queue.release(job)
                continue
            log.exception("job %s failed", job["id"])
            error = f"{type(exc).__name__}: {exc}"[:2000]
            gave_up = queue.fail(job, error)
            with engine.begin() as db:
                db.execute(
                    text(
                        "UPDATE videos SET status = CASE WHEN status = 'ready' THEN status ELSE :s END,"
                        " error = :e, updated_at = now() WHERE id = :id"
                    ),
                    {"s": "failed" if gave_up else "pending", "e": error, "id": job["video_id"]},
                )


if __name__ == "__main__":
    main()
