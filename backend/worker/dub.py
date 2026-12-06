"""Makes dubbed audio tracks (see app/dubbing.py): the worker takes a requested dub, speaks each
translated transcript line with a local Piper voice at the moment the line was said, and saves
the result as an AAC file in the media folder.

Timing: a line may use the time until the next line starts. A spoken translation that is longer
is said faster (at most a third), and if it still doesn't fit, the next line waits for it; the
dub catches up at the next pause. Sung lines are skipped: the page lets the original song play.

Fitting: a translation is often longer than the original, and a voice may speak slower than
the speaker (a Dutch test: 24% more text, and Piper 15 characters a second against the speaker's
18). Speeding up alone left the dub up to 20 s behind. So, like a dubbing script, lines too long
for their time are first rewritten shorter by Gemini (text only, a fraction of a cent a video);
the subtitles keep the full translation.

Speed: the remaining difference is made up by speaking faster; the speed of each line is guessed
before speaking it, from the voice's seconds per character so far. Speaking every line twice
(once to measure, once faster) made dubs ~40% slower; now only a badly guessed line is redone.
"""

import json
import logging
import os
import re
import subprocess
from pathlib import Path

from sqlalchemy import text

from app import dubbing, translate
from app.config import settings
from app.db import engine
from worker import gemini

log = logging.getLogger("worker.dub")

VOICE_DIR = Path(settings.work_dir) / "piper-voices"  # downloaded once, kept on the work volume
MIN_LENGTH_SCALE = 0.75  # speak at most a third faster to fit a line in its time
REDO_OVER = 1.15         # a line still this much too long after the guess is said again, faster
TAIL_S = 1.5             # the last line may run this far past its end
PROGRESS_EVERY = 20      # lines between progress updates
FIT_SPEED = 1.1          # lines are shortened to fit when spoken this much faster than normal
SHORTEN_PART = 80        # lines per Gemini call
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


def budget(room: float, chars_per_s: float) -> int:
    """At most how many characters fit in `room` seconds, spoken a little faster than normal."""
    return max(8, int(room * chars_per_s * FIT_SPEED))


SHORTEN_SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "string"}}},
                  "required": ["items"]}


def shorten_prompt(lang_name: str) -> str:
    return (
        f"You adapt a {lang_name} dubbing script. Each input item has a line of the script and the most "
        "characters it may have to fit the time the speaker took. Rewrite each line in natural spoken "
        f"{lang_name} within its limit: keep the meaning and the names, drop filler words (um, uh, you know), "
        "repetitions and false starts, use shorter words and phrasing. Return one line per item, same order."
    )


def _shorten_part(items: list[dict], lang_name: str, usage: gemini.Usage) -> list[str] | None:
    listing = json.dumps(items, ensure_ascii=False)
    out = gemini.generate_json([listing], SHORTEN_SCHEMA, usage, "dub-shorten", system=shorten_prompt(lang_name),
                               max_output_tokens=16384)["items"]
    return [o.strip() for o in out] if len(out) == len(items) else None


def shorten(lines: list[tuple[float, float, str]], chars_per_s: float, lang_name: str,
            usage: gemini.Usage) -> list[tuple[float, float, str]]:
    """Lines too long for their time, rewritten shorter (see the module notes). A line Gemini
    can't shorten (an error, a wrong count, a longer answer) keeps its full translation."""
    long = [i for i, (_, room, words) in enumerate(lines) if len(words) > budget(room, chars_per_s)]
    out = list(lines)
    for b in range(0, len(long), SHORTEN_PART):
        part = long[b:b + SHORTEN_PART]
        items = [{"line": lines[i][2], "max_characters": budget(lines[i][1], chars_per_s)} for i in part]
        try:
            short = _shorten_part(items, lang_name, usage)
        except gemini.GeminiError as exc:
            log.warning("shortening dub lines failed, speaking them in full: %s", exc)
            short = None
        for i, words in zip(part, short or []):
            words = speakable(words)
            if words and len(words) < len(lines[i][2]):
                out[i] = (lines[i][0], lines[i][1], words)
    return out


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


def voice_speed(voice, lines: list[tuple[float, float, str]]) -> float:
    """The voice's characters per second at normal speed, measured on the first lines."""
    sample = " ".join(words for _, _, words in lines[:12])[:600]
    return len(sample) / max(len(_speak(voice, sample)) / 2 / voice.config.sample_rate, 0.1)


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
        if gemini.is_configured():
            usage = gemini.Usage()
            lines = shorten(lines, voice_speed(voice, lines), translate.resolve(lang)[1], usage)
            log.info("dub %s %s: lines shortened, %s", video_id, lang, usage)
        rel = f"{video_id}/{dubbing.file_name(lang)}"
        make_track(voice, lines, Path(settings.media_dir) / rel, duration,
                   progress=lambda done: _update(video_id, lang, parts_done=done))
        _update(video_id, lang, status="done", path=rel, parts_done=len(lines), error=None)
        log.info("dubbed %s into %s: %d lines", video_id, lang, len(lines))
    except Exception as exc:  # noqa: BLE001
        log.exception("dubbing %s into %s failed", video_id, lang)
        _update(video_id, lang, status="failed", error=f"Dubbing failed: {exc}"[:500])
