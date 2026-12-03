"""Worker loop: claims one job at a time and runs the analysis pipeline.

    python -m worker.main
"""

import logging
import os
import signal
import socket
import time

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.config import settings
from app import drive
from app.db import engine
from app.sync import sync_drive
from worker import queue
from worker.pipeline import process_video

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("worker")

IDLE_SLEEP_S = 10
OFFLINE_SLEEP_S = 30
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
# Every job needs these: Drive for the video, Gemini for the analysis.
ONLINE_CHECK_HOSTS = ("www.googleapis.com", "generativelanguage.googleapis.com")

_stopping = False
_last_sync = 0.0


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
            process_video(job["video_id"])
            queue.complete(job["id"])
            log.info("job %s done", job["id"])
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
