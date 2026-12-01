"""Video analysis pipeline. One call to `process_video` per job.

Steps marked TODO are the next things to build; each is a separate function so it can
be developed and re-run on its own.
"""

import json
import logging
import shutil
import subprocess
from pathlib import Path

from sqlalchemy import text

from app import drive
from app.config import settings
from app.db import engine

log = logging.getLogger("worker.pipeline")


class Context:
    """Everything a step needs about the video being processed."""

    def __init__(self, video: dict):
        self.video = video
        self.id = str(video["id"])
        self.work = Path(settings.work_dir) / self.id
        self.media = Path(settings.media_dir) / self.id
        self.video_path = self.work / "video"
        self.audio_path = self.work / "audio.m4a"
        self.keyframes: list[tuple[float, Path]] = []


def _set(video_id: str, **fields) -> None:
    assignments = ", ".join(f"{k} = :{k}" for k in fields)
    with engine.begin() as db:
        db.execute(text(f"UPDATE videos SET {assignments}, updated_at = now() WHERE id = :id"), {"id": video_id, **fields})


# ---- Steps ---------------------------------------------------------------------


def download(ctx: Context) -> None:
    drive.download(ctx.video["drive_file_id"], ctx.video["drive_resource_key"], str(ctx.video_path))
    log.info("downloaded %s (%.1f MB)", ctx.id, ctx.video_path.stat().st_size / 1e6)


def probe(ctx: Context) -> None:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(ctx.video_path)],
        check=True, capture_output=True, text=True,
    ).stdout
    info = json.loads(out)
    video_stream = next((s for s in info["streams"] if s.get("codec_type") == "video"), {})
    _set(
        ctx.id,
        duration_s=float(info["format"].get("duration", 0)) or None,
        width=video_stream.get("width"),
        height=video_stream.get("height"),
    )


def thumbnail(ctx: Context) -> None:
    """Small poster for the video grid, taken 10% into the video."""
    ctx.media.mkdir(parents=True, exist_ok=True)
    with engine.connect() as db:
        duration = db.execute(text("SELECT duration_s FROM videos WHERE id = :id"), {"id": ctx.id}).scalar() or 0
    dest = ctx.media / "thumb.jpg"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", f"{duration * 0.1:.2f}", "-i", str(ctx.video_path),
         "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", str(dest)],
        check=True,
    )
    _set(ctx.id, thumbnail_path=f"{ctx.id}/thumb.jpg")


def extract_audio(ctx: Context) -> None:
    # TODO: ffmpeg -vn -ac 1 -c:a aac -b:a 48k audio.m4a, cut into ~10 min pieces for Gemini.
    log.info("TODO extract_audio")


def extract_keyframes(ctx: Context) -> None:
    # TODO: ffmpeg decoding keyframes only (-skip_frame nokey) at low resolution, plus scene
    # detection; drop near-duplicates with a perceptual hash; fill ctx.keyframes.
    log.info("TODO extract_keyframes")


def transcribe(ctx: Context) -> None:
    # TODO: Gemini audio -> timestamped segments (language + English translation for
    # non-English clips) -> transcript_segments.
    log.info("TODO transcribe")


def analyze_frames(ctx: Context) -> None:
    # TODO: Gemini on batches of keyframes -> has_text, ocr_text, description, landmarks,
    # tags -> frames. Save a screenshot ONLY when has_text (burned-in subtitles and
    # channel logos don't count).
    log.info("TODO analyze_frames")


def identify_music(ctx: Context) -> None:
    # TODO: music segments from Gemini -> fpcalc (Chromaprint) -> AcoustID lookup -> music_tracks.
    log.info("TODO identify_music")


def summarize_and_tag(ctx: Context) -> None:
    # TODO: Gemini on transcript + frame results -> summary, chapters, AI tags
    # (people, places, landmarks, events, periods) -> videos.summary, video_tags.
    log.info("TODO summarize_and_tag")


def embed(ctx: Context) -> None:
    # TODO: chunk transcript/frames/summary, embed with bge-small (fastembed) -> chunks.
    log.info("TODO embed")


STEPS = [download, probe, thumbnail, extract_audio, extract_keyframes, transcribe,
         analyze_frames, identify_music, summarize_and_tag, embed]


def process_video(video_id) -> None:
    with engine.connect() as db:
        video = db.execute(text("SELECT * FROM videos WHERE id = :id"), {"id": video_id}).mappings().one()
    ctx = Context(dict(video))
    ctx.work.mkdir(parents=True, exist_ok=True)
    _set(ctx.id, status="processing", error=None)
    try:
        for step in STEPS:
            log.info("video %s: %s", ctx.id, step.__name__)
            step(ctx)
        _set(ctx.id, status="ready", processed_at=_now())
    finally:
        shutil.rmtree(ctx.work, ignore_errors=True)  # never keep the full video on disk


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)
