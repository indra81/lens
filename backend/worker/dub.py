"""Makes dubbed audio tracks (see app/dubbing.py): the worker takes a requested dub, speaks each
translated transcript line with a local Piper voice at the moment the line was said, and saves
the result as an AAC file in the media folder.

Timing: a line may use the time until the next line starts. A spoken translation that is longer
is said faster (at most a third), and if it still doesn't fit, the next line waits for it; the
dub catches up at the next pause. Sung lines are skipped: the page lets the original song play.

Speed: most translations run longer than the original, so the speed of each line is guessed
before speaking it, from the voice's seconds per character so far. Speaking every line twice
(once to measure, once faster) made dubs ~40% slower; now only a badly guessed line is redone.
"""

import logging
import os
import re
import subprocess
from pathlib import Path

from sqlalchemy import text

from app import dubbing
from app.config import settings
from app.db import engine

log = logging.getLogger("worker.dub")

VOICE_DIR = Path(settings.work_dir) / "piper-voices"  # downloaded once, kept on the work volume
MIN_LENGTH_SCALE = 0.75  # speak at most a third faster to fit a line in its time
REDO_OVER = 1.15         # a line still this much too long after the guess is said again, faster
TAIL_S = 1.5             # the last line may run this far past its end
PROGRESS_EVERY = 20      # lines between progress updates
SILENCE_CHUNK = b"\0" * (1 << 20)


# ---- Helpers (pure, unit tested) -----------------------------------------------

def speakable(line: str) -> str:
    """Drops what shouldn't be read out: [sound labels] and a leading note like "(paraphrased)"."""
    line = re.sub(r"\[[^\]]*\]", " ", line)
    line = re.sub(r"^\s*\([^)]{1,40}\)\s*", "", line)
    return " ".join(line.split())


def plan(segments: list[dict], texts: list[str]) -> list[tuple[float, float, str]]:
    """(start, seconds available, words) for every line to speak, in time order.

    segments: the transcript lines (start_s, end_s, sung), texts: their translations, same order."""
    lines = []
    for i, (seg, words) in enumerate(zip(segments, texts)):
        words = speakable(words or "")
        if seg["sung"] or not words:
            continue
        nxt = next((s["start_s"] for s in segments[i + 1:] if s["start_s"] > seg["start_s"]), None)
        room = (nxt if nxt is not None else seg["end_s"] + TAIL_S) - seg["start_s"]
        lines.append((seg["start_s"], max(room, 0.3), words))
    return lines


def pace(chars: int, room: float, seconds_per_char: float | None) -> float:
    """How much faster to speak a line (1 = normal, down to MIN_LENGTH_SCALE) so that it fits
    its room, guessed from the voice's speed so far (None: not known yet, speak normally)."""
    if not seconds_per_char or chars * seconds_per_char <= room:
        return 1.0
    return max(MIN_LENGTH_SCALE, room / (chars * seconds_per_char))


# ---- Queue ---------------------------------------------------------------------

def claim() -> dict | None:
    """Takes the oldest requested dub. A dub cut off by a restart shows as failed (see the API)
    and starts again when someone asks for it again."""
    with engine.begin() as db:
        row = db.execute(
            text(
                """
                UPDATE video_dubs SET status = 'working', error = NULL, parts_done = 0, updated_at = now()
                 WHERE (video_id, lang) = (
                       SELECT video_id, lang FROM video_dubs WHERE status = 'queued'
                        ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
                RETURNING video_id, lang
                """
            )
        ).mappings().first()
    return dict(row) if row else None


def _update(video_id, lang: str, **values) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in values)
    with engine.begin() as db:
        db.execute(text(f"UPDATE video_dubs SET {sets}, updated_at = now() WHERE video_id = :id AND lang = :lang"),
                   {**values, "id": video_id, "lang": lang})


# ---- Making the track -------------------------------------------------------------

def load_voice(name: str):
    from piper_tts import PiperVoice  # only the worker needs Piper loaded
    from piper_tts.download_voices import download_voice

    model = VOICE_DIR / f"{name}.onnx"
    if not (model.exists() and model.with_suffix(".onnx.json").exists()):
        VOICE_DIR.mkdir(parents=True, exist_ok=True)
        log.info("downloading Piper voice %s", name)
        name = download_voice(name, VOICE_DIR)
        model = VOICE_DIR / f"{name}.onnx"
    return PiperVoice.load(model)


def _speak(voice, words: str, length_scale: float | None = None) -> bytes:
    from piper_tts import SynthesisConfig

    config = SynthesisConfig(length_scale=length_scale) if length_scale else None
    return b"".join(chunk.audio_int16_bytes for chunk in voice.synthesize(words, config))


def _write_silence(pipe, samples: int) -> None:
    left = samples * 2
    while left > 0:
        n = min(left, len(SILENCE_CHUNK))
        pipe.write(SILENCE_CHUNK[:n])
        left -= n


def make_track(voice, lines: list[tuple[float, float, str]], out: Path, duration_s: float | None,
               progress=lambda done: None) -> None:
    """Speaks the lines into an AAC file at out, as long as the video."""
    rate = voice.config.sample_rate
    base_scale = voice.config.length_scale or 1.0
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.stem + ".part.m4a")
    proc = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-y", "-v", "error", "-f", "s16le", "-ar", str(rate), "-ac", "1",
         "-i", "pipe:0", "-c:a", "aac", "-b:a", "48k", "-movflags", "+faststart", str(part)],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    written = 0  # samples so far
    chars = spoken = 0.0  # for the voice's seconds per character at normal speed
    try:
        for n, (start, room, words) in enumerate(lines, 1):
            scale = pace(len(words), room, spoken / chars if chars else None)
            audio = _speak(voice, words, base_scale * scale if scale < 1 else None)
            seconds = len(audio) / 2 / rate
            chars, spoken = chars + len(words), spoken + seconds / scale
            if seconds > room * REDO_OVER and scale > MIN_LENGTH_SCALE:
                audio = _speak(voice, words, base_scale * max(MIN_LENGTH_SCALE, scale * room / seconds))
            at = max(int(start * rate), written)
            _write_silence(proc.stdin, at - written)
            proc.stdin.write(audio)
            written = at + len(audio) // 2
            if n % PROGRESS_EVERY == 0:
                progress(n)
        if duration_s:
            _write_silence(proc.stdin, int(duration_s * rate) - written)
        proc.stdin.close()
    except BaseException:
        proc.kill()
        proc.wait()
        part.unlink(missing_ok=True)
        raise
    if proc.wait() != 0:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.read().decode(errors='replace')[-500:]}")
    os.replace(part, out)


def run(job: dict) -> None:
    """Makes one dub and records the result. Never raises."""
    video_id, lang = job["video_id"], job["lang"]
    try:
        voice_name = dubbing.VOICES.get(lang)
        if not voice_name:
            raise RuntimeError("No voice for this language")
        with engine.connect() as db:
            segments = [dict(r) for r in db.execute(
                text("SELECT start_s, end_s, sung FROM transcript_segments WHERE video_id = :id ORDER BY start_s, id"),
                {"id": video_id}).mappings()]
            tr = db.execute(text("SELECT status, content FROM video_translations WHERE video_id = :id AND lang = :lang"),
                            {"id": video_id, "lang": lang}).first()
            duration = db.execute(text("SELECT duration_s FROM videos WHERE id = :id"), {"id": video_id}).scalar()
        if not tr or tr.status != "done":
            raise RuntimeError("The translation is not ready")
        texts = tr.content.get("segments", [])
        if len(texts) != len(segments):
            raise RuntimeError("The transcript changed after it was translated: translate it again first")
        lines = plan(segments, texts)
        if not lines:
            raise RuntimeError("Nothing to speak: the video has no spoken lines")
        _update(video_id, lang, parts_total=len(lines), voice=voice_name)
        voice = load_voice(voice_name)
        rel = f"{video_id}/{dubbing.file_name(lang)}"
        make_track(voice, lines, Path(settings.media_dir) / rel, duration,
                   progress=lambda done: _update(video_id, lang, parts_done=done))
        _update(video_id, lang, status="done", path=rel, parts_done=len(lines), error=None)
        log.info("dubbed %s into %s: %d lines", video_id, lang, len(lines))
    except Exception as exc:  # noqa: BLE001
        log.exception("dubbing %s into %s failed", video_id, lang)
        _update(video_id, lang, status="failed", error=f"Dubbing failed: {exc}"[:500])
