"""Passages Gemini refused (recitation check), stored per video and step for the admin page."""

from sqlalchemy import text

from app.db import engine

OUTCOMES = {"paraphrased", "missing", "tesseract", "original", "speech-to-text"}


def refusal(start_s: float | None, end_s: float | None, outcome: str, detail: str | None = None) -> dict:
    assert outcome in OUTCOMES, outcome
    return {"start_s": start_s, "end_s": end_s, "outcome": outcome, "detail": (detail or None) and detail[:2000]}


def replace(video_id: str, step: str, items: list[dict], lang: str = "") -> None:
    """The refusals of one step (and translation language) for the video, replacing the old ones."""
    with engine.begin() as db:
        db.execute(text("DELETE FROM gemini_refusals WHERE video_id = :id AND step = :step AND lang = :lang"),
                   {"id": video_id, "step": step, "lang": lang})
        if items:
            db.execute(
                text("INSERT INTO gemini_refusals (video_id, step, lang, start_s, end_s, outcome, detail)"
                     " VALUES (:id, :step, :lang, :start_s, :end_s, :outcome, :detail)"),
                [{"id": video_id, "step": step, "lang": lang, **r} for r in items],
            )


def add(video_id: str, step: str, items: list[dict], lang: str = "") -> None:
    """More refusals for the step, keeping the ones already stored."""
    if not items:
        return
    with engine.begin() as db:
        db.execute(
            text("INSERT INTO gemini_refusals (video_id, step, lang, start_s, end_s, outcome, detail)"
                 " VALUES (:id, :step, :lang, :start_s, :end_s, :outcome, :detail)"),
            [{"id": video_id, "step": step, "lang": lang, **r} for r in items],
        )
