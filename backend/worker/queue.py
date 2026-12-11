"""Postgres-backed job queue (FOR UPDATE SKIP LOCKED): safe with several workers,
including one running on the Mac for the backlog."""

from sqlalchemy import text

from app.db import engine

STALE_AFTER = "2 hours"  # a running job older than this is assumed dead (worker crashed)


def claim(worker_id: str) -> dict | None:
    with engine.begin() as db:
        row = db.execute(
            text(
                """
                UPDATE jobs SET status = 'running', locked_at = now(), locked_by = :worker,
                                attempts = attempts + 1
                WHERE id = (
                    SELECT id FROM jobs
                    WHERE status = 'queued' AND run_after <= now()
                    -- A screenshot a member just added first (seconds); the library-wide
                    -- element rescan last, so new videos aren't held up behind it.
                    ORDER BY CASE kind WHEN 'describe' THEN 0 WHEN 'elements' THEN 2 ELSE 1 END, run_after, id
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                RETURNING id, video_id, kind, attempts, max_attempts
                """
            ),
            {"worker": worker_id},
        ).mappings().first()
        return dict(row) if row else None


def complete(job_id: int) -> None:
    with engine.begin() as db:
        db.execute(
            text("UPDATE jobs SET status = 'done', finished_at = now(), last_error = NULL WHERE id = :id"),
            {"id": job_id},
        )


def fail(job: dict, error: str) -> bool:
    """Retries with backoff (5, 20, 45 min...) until max_attempts. Returns True if given up."""
    give_up = job["attempts"] >= job["max_attempts"]
    with engine.begin() as db:
        if give_up:
            db.execute(
                text("UPDATE jobs SET status = 'failed', finished_at = now(), last_error = :e WHERE id = :id"),
                {"id": job["id"], "e": error},
            )
        else:
            db.execute(
                text(
                    """
                    UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL, last_error = :e,
                                    run_after = now() + make_interval(mins => 5 * attempts * attempts)
                    WHERE id = :id
                    """
                ),
                {"id": job["id"], "e": error},
            )
    return give_up


def release(job: dict) -> None:
    """Puts a job back in the queue as if it hadn't been tried (e.g. after a network outage)."""
    with engine.begin() as db:
        db.execute(
            text(
                """
                UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL,
                                attempts = greatest(attempts - 1, 0), run_after = now()
                WHERE id = :id
                """
            ),
            {"id": job["id"]},
        )
        db.execute(
            text("UPDATE videos SET status = 'pending', updated_at = now() WHERE id = :id AND status <> 'ready'"),
            {"id": job["video_id"]},
        )


def requeue_stale() -> int:
    with engine.begin() as db:
        return db.execute(
            text(
                f"""
                UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL,
                                last_error = 'worker stopped while running this job'
                WHERE status = 'running' AND locked_at < now() - interval '{STALE_AFTER}'
                """
            )
        ).rowcount
