"""Video analysis pipeline. One call to `process_video` per job.

    download -> probe -> thumbnail -> extract_audio -> extract_keyframes -> transcribe
    -> analyze_frames -> identify_music -> summarize_and_tag -> embed

Each step replaces its own earlier results, so processing a video again is safe. Member notes
and member tags are never touched.
"""

import hashlib
import io
import json
import logging
import re
import shutil
import subprocess
import time
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import httpx
from PIL import Image, ImageChops, ImageEnhance, ImageOps, ImageStat
from sqlalchemy import text

from app import embeddings
from app import drive
from app import refusals
from app.config import settings
from app.db import engine
from app import translate
from app.services import (
    ANALYSIS_VERSION, clean_tag_name, corrected_song, delete_unused_tags, get_or_create_tag, slugify,
)
from worker import gemini
from worker import speech

log = logging.getLogger("worker.pipeline")

EMPTY_PIECE_BYTES = 6000      # an audio piece with no sound in it is ~4 KB of Ogg header
AUDIO_CHUNK_S = 300          # audio sent to Gemini in 5-minute pieces (keeps timestamps accurate)
MIN_REFUSED_SPAN_S = 30      # a refused piece is halved down to about this, to lose only the verse
FRAME_MIN_GAP_S = 2          # at most one frame per 2 s, even with fast cuts
FRAME_MAX_GAP_S = 20         # at least one frame per 20 s, even without cuts
# How different a keyframe must be to count as a new shot. Low on purpose: a slide of white text
# on black scores only ~0.1 against black or another slide (thin text covers few pixels); frames
# that didn't really change are dropped afterwards by the perceptual hash (FRAME_DUPLICATE_BITS).
FRAME_SCENE_CHANGE = 0.06
FRAME_DUPLICATE_BITS = 6     # frames whose perceptual hashes differ by fewer bits are dropped
# Text that appears over an unchanged picture (a name card on a portrait) changes only a few per cent
# of the pixels: below the shot-change score and the perceptual hash, and no more than a person
# moving. So the keyframes skipped above are read (Tesseract, local, free) and kept when new words
# appear. Only words read with this confidence count (textures give low-confidence junk), at the
# screenshot size (a 640 px frame read "Ioannis" at 82%, the 1280 px one at 97%).
FRAME_TEXT_MIN_CONF = 75
FRAME_TEXT_MIN_CHANGE = 0.01  # share of pixels that must change before a frame is read at all
FRAME_TEXT_SHARE = 3          # text frames take at most a third of the frame limit

# Which writing systems Tesseract reads. Its script models cover every language written in them
# (Latin: English, Spanish, Dutch, Romanian...). Reading all 32 at once takes ~4 s a frame, so
# every frame is read in these three (~0.25 s), plus the scripts of the languages the video
# speaks and of its title (Arabic for an Arabic video, say), at most OCR_MAX_EXTRA of them.
OCR_BASE_SCRIPTS = ["Latin", "Greek", "Cyrillic"]
OCR_MAX_EXTRA = 3
# Spoken language (ISO 639-1, from the transcript) -> script models.
LANGUAGE_SCRIPTS = {
    "ar": ["Arabic"], "fa": ["Arabic"], "ur": ["Arabic"], "ps": ["Arabic"], "ug": ["Arabic"],
    "he": ["Hebrew"], "yi": ["Hebrew"],
    "hi": ["Devanagari"], "mr": ["Devanagari"], "ne": ["Devanagari"], "sa": ["Devanagari"],
    "bn": ["Bengali"], "as": ["Bengali"], "pa": ["Gurmukhi"], "gu": ["Gujarati"], "or": ["Oriya"],
    "ta": ["Tamil"], "te": ["Telugu"], "kn": ["Kannada"], "ml": ["Malayalam"], "si": ["Sinhala"],
    "th": ["Thai"], "lo": ["Lao"], "km": ["Khmer"], "my": ["Myanmar"], "bo": ["Tibetan"],
    "ka": ["Georgian"], "hy": ["Armenian"], "am": ["Ethiopic"], "ti": ["Ethiopic"], "dv": ["Thaana"],
    "zh": ["HanS", "HanT"], "ja": ["Japanese"], "ko": ["Hangul"], "vi": ["Vietnamese"],
    "iu": ["Canadian_Aboriginal"], "cr": ["Canadian_Aboriginal"], "chr": ["Cherokee"], "syr": ["Syriac"],
}
# First word of a character's Unicode name -> script model (for titles and descriptions).
UNICODE_SCRIPTS = {
    "ARABIC": ["Arabic"], "HEBREW": ["Hebrew"], "DEVANAGARI": ["Devanagari"], "BENGALI": ["Bengali"],
    "GURMUKHI": ["Gurmukhi"], "GUJARATI": ["Gujarati"], "ORIYA": ["Oriya"], "TAMIL": ["Tamil"],
    "TELUGU": ["Telugu"], "KANNADA": ["Kannada"], "MALAYALAM": ["Malayalam"], "SINHALA": ["Sinhala"],
    "THAI": ["Thai"], "LAO": ["Lao"], "KHMER": ["Khmer"], "MYANMAR": ["Myanmar"], "TIBETAN": ["Tibetan"],
    "GEORGIAN": ["Georgian"], "ARMENIAN": ["Armenian"], "ETHIOPIC": ["Ethiopic"], "THAANA": ["Thaana"],
    "CJK": ["HanS", "HanT"], "HIRAGANA": ["Japanese"], "KATAKANA": ["Japanese"], "HANGUL": ["Hangul"],
    "SYRIAC": ["Syriac"], "CHEROKEE": ["Cherokee"], "CANADIAN": ["Canadian_Aboriginal"],
}
# Long videos keep this many frames, spread evenly: 150, or 5 a minute if that is more (a 76-minute
# talk of scrolling text slides had ~600 distinct frames, and 150 skipped its first minute of slides).
MAX_FRAMES = 150
MAX_FRAMES_PER_MINUTE = 5
FRAMES_PER_CALL = 12
FRAME_SAVE_WIDTH = 1280      # screenshots of frames with text
FRAME_SEND_WIDTH = 768       # what Gemini sees (cheaper, still readable)
MUSIC_MIN_S = 20             # shorter music stretches are ignored
TAG_KINDS = ["topic", "person", "place", "landmark", "event", "period", "dynasty", "other"]


@dataclass
class Keyframe:
    t_s: float
    path: Path


@dataclass
class MusicPart:
    start_s: float
    end_s: float
    title: str = ""
    artist: str = ""


class Context:
    """Everything a step needs about the video being processed."""

    def __init__(self, video: dict):
        self.video = video
        self.id = str(video["id"])
        self.work = Path(settings.work_dir) / self.id
        self.media = Path(settings.media_dir) / self.id
        self.video_path = self.work / "video"
        self.audio_path = self.work / "audio.ogg"
        self.duration = 0.0
        self.has_audio = False
        self.keyframes: list[Keyframe] = []
        self.music: list[MusicPart] = []
        self.usage = gemini.Usage()
        # A refresh (see refresh_video) keeps what is stored and only adds what is new, all at the
        # end in one transaction; until then the new results wait here.
        self.merge = False
        self.new_segments: list[dict] = []
        self.new_frames: list[dict] = []
        self.refused: dict[str, list[dict]] = {}
        self.saved_translations: list[dict] = []   # see translate.saved_translations
        self.ocr_models = "eng"   # Tesseract's -l for this video (see video_ocr_models)


def _set(video_id: str, **fields) -> None:
    assignments = ", ".join(f"{k} = :{k}" for k in fields)
    with engine.begin() as db:
        db.execute(text(f"UPDATE videos SET {assignments}, updated_at = now() WHERE id = :id"), {"id": video_id, **fields})


def _ffmpeg(*args: str, capture: bool = False) -> str:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-y", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr.strip()[-500:]}")
    return r.stderr if capture else ""


# ---- Helpers (pure, unit tested) -----------------------------------------------


def parse_ts(value) -> float | None:
    """Gemini timestamps: 75, "75.5", "1:15", "01:15.5", "1:01:15" -> seconds."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    parts = str(value).strip().split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    seconds = 0.0
    for n in nums:
        seconds = seconds * 60 + n
    return seconds


def merge_music(parts: list[MusicPart], gap_s: float = 3.0) -> list[MusicPart]:
    """Joins music stretches that touch (also across audio pieces) and drops short ones."""
    merged: list[MusicPart] = []
    for p in sorted(parts, key=lambda p: p.start_s):
        last = merged[-1] if merged else None
        if last and p.start_s - last.end_s <= gap_s and (not p.title or not last.title or p.title == last.title):
            last.end_s = max(last.end_s, p.end_s)
            last.title = last.title or p.title
            last.artist = last.artist or p.artist
        else:
            merged.append(MusicPart(p.start_s, p.end_s, p.title, p.artist))
    return [m for m in merged if m.end_s - m.start_s >= MUSIC_MIN_S]


def spread(items: list, limit: int) -> list:
    """Keeps `limit` items spread evenly, first and last included."""
    if len(items) <= limit:
        return items
    step = (len(items) - 1) / (limit - 1)
    return [items[round(i * step)] for i in range(limit)]


def changed_share(a: Image.Image, b: Image.Image, size=(160, 90), threshold: int = 40) -> float:
    """Share of pixels that clearly changed between two frames (0-1)."""
    diff = ImageChops.difference(a.convert("L").resize(size), b.convert("L").resize(size))
    return sum(1 for v in diff.getdata() if v > threshold) / (size[0] * size[1])


TEXT_WORD = re.compile(r"[^\W\d_]{3,}")


@lru_cache
def installed_ocr_models() -> frozenset[str]:
    try:
        r = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    return frozenset(r.stdout.split()[1:])   # after "List of available languages in ...:"


def scripts_in(text_: str | None) -> list[str]:
    """Script models for the non-Latin writing in a text ("Ιωάννης" -> none extra; Arabic -> Arabic)."""
    found: list[str] = []
    for ch in text_ or "":
        if ch.isalpha() and ord(ch) > 0x24F:
            for model in UNICODE_SCRIPTS.get(unicodedata.name(ch, "").split(" ")[0], []):
                if model not in found:
                    found.append(model)
    return found


def ocr_models(languages, *texts: str | None, installed: frozenset[str] | None = None) -> str:
    """Tesseract's -l for a video: the base scripts, plus those of its spoken languages and of the
    writing in its title and description; only models that are installed ("eng" without them)."""
    installed = installed_ocr_models() if installed is None else installed
    extra: list[str] = []
    for lang in languages:
        extra += LANGUAGE_SCRIPTS.get((lang or "").lower().split("-")[0], [])
    for t in texts:
        extra += scripts_in(t)
    extra = [m for m in dict.fromkeys(extra) if m not in OCR_BASE_SCRIPTS][:OCR_MAX_EXTRA]
    models = [m for m in OCR_BASE_SCRIPTS + extra if m in installed]
    return "+".join(models) if "Latin" in models else "eng"


def video_ocr_models(ctx: "Context") -> str:
    """ocr_models for this video: languages from its transcript (stored, or just made)."""
    with engine.connect() as db:
        stored = db.execute(text("SELECT DISTINCT language FROM transcript_segments WHERE video_id = :id"),
                            {"id": ctx.id}).scalars().all()
    spoken = set(stored) | {s.get("language") for s in ctx.new_segments}
    return ocr_models(sorted(x for x in spoken if x), ctx.video.get("title"), ctx.video.get("description"))


OCR_SMALL_WIDTH = 1000  # narrower frames (480p videos) are also read at twice the size


def ocr_words(path: Path, models: str = "eng") -> set[str]:
    """Words of 3+ letters Tesseract reads on a frame with FRAME_TEXT_MIN_CONF confidence. A small
    frame is read at its own size and at twice it: either one alone misses text (in a 480p video
    the Greek "Ιωάννης" was read at 49% as it is and 96% enlarged; "His name is" only as it is)."""
    words = _ocr_words(path, models)
    try:
        with Image.open(path) as img:
            if img.width >= OCR_SMALL_WIDTH:
                return words
            big = path.with_name(path.stem + "-x2.png")
            img.convert("L").resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS).save(big)
    except OSError as exc:
        log.warning("enlarged copy of %s failed: %s", path.name, exc)
        return words
    try:
        return words | _ocr_words(big, models)
    finally:
        big.unlink(missing_ok=True)


def _ocr_words(path: Path, models: str) -> set[str]:
    try:
        r = subprocess.run(["tesseract", str(path), "-", "-l", models, "--psm", "11", "tsv"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("tesseract failed: %s", exc)
        return set()
    words: set[str] = set()
    for line in r.stdout.splitlines()[1:]:
        cols = line.split("\t")
        try:
            if len(cols) == 12 and cols[11].strip() and float(cols[10]) >= FRAME_TEXT_MIN_CONF:
                words |= {w.lower() for w in TEXT_WORD.findall(cols[11])}
        except ValueError:
            continue
    return words


def has_new_text(before: set[str], now: set[str]) -> bool:
    """New words on screen: two or more, or one of 5+ letters (a name)."""
    new = now - before
    return len(new) >= 2 or any(len(w) >= 5 for w in new)


def with_text_frames(kept: list, text_frames: list, limit: int) -> list:
    """The frame limit, shared: text frames (at most a third) first, the rest spread evenly."""
    text_frames = spread(text_frames, limit // FRAME_TEXT_SHARE) if text_frames else []
    return sorted(spread(kept, limit - len(text_frames)) + text_frames, key=lambda k: k.t_s)


def frame_limit(duration_s: float) -> int:
    """How many frames a video of this length keeps (see MAX_FRAMES)."""
    return max(MAX_FRAMES, round((duration_s or 0) / 60 * MAX_FRAMES_PER_MINUTE))


def dhash(img: Image.Image) -> int:
    """64-bit perceptual hash: near-identical frames differ in only a few bits."""
    px = list(img.convert("L").resize((9, 8), Image.Resampling.LANCZOS).getdata())
    return sum(1 << i for i in range(64) if px[(i // 8) * 9 + i % 8] > px[(i // 8) * 9 + i % 8 + 1])


def is_blank(img: Image.Image) -> bool:
    """Frames that are (nearly) one flat colour, like fades to black."""
    return ImageStat.Stat(img.convert("L").resize((64, 36))).stddev[0] < 4


def mmss(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def build_chunks(speech: list[tuple[float, float, str]], frames: list[tuple],
                 summary: str | None, window_s: float = 60, max_words: int = 160) -> list[dict]:
    """Text to embed: the transcript in ~1 minute windows, one chunk per frame, and the summary."""
    chunks: list[dict] = []
    cur: list[str] = []
    cur_start = cur_end = 0.0
    words = 0
    for start, end, said in speech:
        if cur and (end - cur_start > window_s or words + len(said.split()) > max_words):
            chunks.append({"type": "transcript", "start": cur_start, "end": cur_end, "text": " ".join(cur)})
            cur, words = [], 0
        if not cur:
            cur_start = start
        cur.append(said)
        cur_end = end
        words += len(said.split())
    if cur:
        chunks.append({"type": "transcript", "start": cur_start, "end": cur_end, "text": " ".join(cur)})
    for t, ocr, desc, *more in frames:  # (t, ocr, description[, elements])
        elements = more[0] if more else None
        body = " ".join(x for x in (desc, f"Visible: {elements}." if elements else None,
                                    f"On screen: {ocr}" if ocr else None) if x)
        if body:
            chunks.append({"type": "frame", "start": t, "end": t, "text": body})
    if summary:
        chunks.append({"type": "summary", "start": None, "end": None, "text": summary})
    return chunks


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
    ctx.has_audio = any(s.get("codec_type") == "audio" for s in info["streams"])
    ctx.duration = float(info["format"].get("duration", 0) or 0)
    # A cut-off upload still claims its full length in the header. Every later step (thumbnail
    # position, audio pieces) needs the length that really plays: the last packet's time.
    playable = _last_packet_time(ctx.video_path, "v:0" if video_stream else "a:0")
    if playable is not None and playable < ctx.duration - 5:
        log.warning("file is cut off: plays %s of the %s it claims", mmss(playable), mmss(ctx.duration))
        ctx.duration = playable
    _set(
        ctx.id,
        duration_s=ctx.duration or None,
        width=video_stream.get("width"),
        height=video_stream.get("height"),
    )


def _last_packet_time(path: Path, stream: str) -> float | None:
    """Time of the stream's last packet. Reads the packet index only (no decoding): seconds."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "packet=pts_time",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    times = [float(t) for t in r.stdout.split() if t.replace(".", "", 1).isdigit()]
    return max(times) if times else None


def thumbnail(ctx: Context) -> None:
    """Small poster for the video grid, taken 10% into the video."""
    ctx.media.mkdir(parents=True, exist_ok=True)
    dest = ctx.media / "thumb.jpg"
    _ffmpeg("-v", "error", "-ss", f"{ctx.duration * 0.1:.2f}", "-i", str(ctx.video_path),
            "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", str(dest))
    _set(ctx.id, thumbnail_path=f"{ctx.id}/thumb.jpg")


def extract_audio(ctx: Context) -> None:
    """Mono 16 kHz Opus at 24 kbit/s: plenty for speech, about 10 MB per hour."""
    if not ctx.has_audio:
        log.info("no audio track")
        return
    _ffmpeg("-v", "error", "-i", str(ctx.video_path), "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "libopus", "-b:a", "24k", str(ctx.audio_path))


def extract_keyframes(ctx: Context) -> None:
    """Decodes only the keyframes (fast, even for long videos), keeps one per shot change
    (and at least one per FRAME_MAX_GAP_S), then drops near-identical frames."""
    out_dir = ctx.work / "frames"
    out_dir.mkdir(exist_ok=True)
    select = (
        f"isnan(prev_selected_t)+gte(t-prev_selected_t,{FRAME_MAX_GAP_S})"
        f"+gt(scene,{FRAME_SCENE_CHANGE})*gte(t-prev_selected_t,{FRAME_MIN_GAP_S})"
    )
    stderr = _ffmpeg(
        "-skip_frame", "nokey", "-i", str(ctx.video_path),
        "-vf", f"select='{select}',scale='min({FRAME_SAVE_WIDTH},iw)':-2,showinfo",
        "-fps_mode", "vfr", "-q:v", "3", str(out_dir / "%05d.jpg"),
        capture=True,
    )
    times = [float(m) for m in re.findall(r"Parsed_showinfo.*?pts_time:\s*([\d.]+)", stderr)]
    files = sorted(out_dir.glob("*.jpg"))
    frames = [Keyframe(t, f) for t, f in zip(times, files)]

    kept: list[Keyframe] = []
    last_hash: int | None = None
    for kf in frames:
        with Image.open(kf.path) as img:
            if is_blank(img):  # black or single-colour frames (fades, title cards without text)
                continue
            h = dhash(img)
        if last_hash is not None and bin(h ^ last_hash).count("1") < FRAME_DUPLICATE_BITS:
            continue
        kept.append(kf)
        last_hash = h
    ctx.ocr_models = video_ocr_models(ctx)
    text_frames = find_text_frames(ctx, kept)
    ctx.keyframes = with_text_frames(kept, text_frames, frame_limit(ctx.duration))
    log.info("keyframes: %d decoded, %d distinct, %d with new text (%s), %d kept",
             len(frames), len(kept), len(text_frames), ctx.ocr_models, len(ctx.keyframes))


def find_text_frames(ctx: Context, kept: list[Keyframe]) -> list[Keyframe]:
    """Keyframes skipped by extract_keyframes that show new words (see FRAME_TEXT_MIN_CONF):
    each is compared with the frame kept or added just before it."""
    out_dir = ctx.work / "text-frames"
    out_dir.mkdir(exist_ok=True)
    stderr = _ffmpeg(
        "-skip_frame", "nokey", "-i", str(ctx.video_path),
        "-vf", f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{FRAME_MIN_GAP_S})',"
               f"scale='min({FRAME_SAVE_WIDTH},iw)':-2,showinfo",
        "-fps_mode", "vfr", "-q:v", "3", str(out_dir / "%05d.jpg"),
        capture=True,
    )
    times = [float(m) for m in re.findall(r"Parsed_showinfo.*?pts_time:\s*([\d.]+)", stderr)]
    candidates = [Keyframe(t, f) for t, f in zip(times, sorted(out_dir.glob("*.jpg")))]
    if not candidates:
        return []
    near = lambda t: min(candidates, key=lambda c: abs(c.t_s - t))  # noqa: E731 — same size as candidates
    events = sorted([(k.t_s, True, near(k.t_s)) for k in kept]
                    + [(c.t_s, False, c) for c in candidates if all(abs(c.t_s - k.t_s) > 0.05 for k in kept)],
                    key=lambda e: e[0])
    found: list[Keyframe] = []
    ref: Keyframe | None = None
    ref_img: Image.Image | None = None
    ref_words: set[str] | None = None
    for _, is_kept, kf in events:
        with Image.open(kf.path) as img:
            img = img.convert("L")
        if is_kept:
            ref, ref_img, ref_words = kf, img, None
            continue
        if ref_img is None or is_blank(img) or changed_share(ref_img, img) < FRAME_TEXT_MIN_CHANGE:
            continue
        if ref_words is None:
            ref_words = ocr_words(ref.path, ctx.ocr_models)
        words = ocr_words(kf.path, ctx.ocr_models)
        if has_new_text(ref_words, words):
            found.append(kf)
            ref, ref_img, ref_words = kf, img, words
    return found


TRANSCRIBE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "segments": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "start": {"type": "STRING", "description": "MM:SS from the start of this clip"},
                    "end": {"type": "STRING", "description": "MM:SS from the start of this clip"},
                    "text": {"type": "STRING"},
                    "language": {"type": "STRING", "description": "ISO 639-1 code"},
                    "translation": {"type": "STRING", "description": "English translation, empty if English"},
                    "sung": {"type": "BOOLEAN", "description": "true for song lyrics (sung), false for speech"},
                },
                "required": ["start", "end", "text", "language", "translation", "sung"],
            },
        },
        "music": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "start": {"type": "STRING"},
                    "end": {"type": "STRING"},
                    "title": {"type": "STRING", "description": "only if you are sure which song it is, else empty"},
                    "artist": {"type": "STRING", "description": "only if you are sure, else empty"},
                },
                "required": ["start", "end", "title", "artist"],
            },
        },
    },
    "required": ["segments", "music"],
}

TRANSCRIBE_PROMPT = """Transcribe all speech and singing in this audio clip.

- One segment per sentence or short phrase, at most about 15 seconds long.
- Songs matter: the lyrics were chosen on purpose. Transcribe sung words too, one segment per
  sung line, with sung true (speech: sung false). Repeated choruses each get their own segments.
- start and end are MM:SS from the start of THIS clip.
- text is exactly what is said, in the spoken language. Do not summarise.
- language is the ISO 639-1 code of the spoken language (for example en, es, nl; pap for Papiamento).
- translation: for EVERY segment that is not in English, its English translation (also for short
  phrases and swearing); for English segments "".
- Leave out silence and do not invent speech. No speech at all: return no segments.
- music lists stretches where music plays (also under speech). Give title and artist only when
  you are certain which recording it is; otherwise leave them empty."""


# When Gemini declines to repeat lyrics word for word (its recitation check on well-known songs):
# keep what each sung line says, in its own words, so the meaning of the song isn't lost.
PARAPHRASE_LYRICS = """
- Do NOT write out song lyrics word for word. For each sung line, give a short paraphrase of what
  it says (in the sung language), starting the text with "(paraphrased)", with sung true.
- If a passage is a well-known speech, broadcast or recording, transcribe it in your own
  shortened words instead of verbatim, starting the text with "(paraphrased)"."""

NO_LYRICS = """
- Do NOT write out song lyrics: give a sung part as one segment with text "[music]" and sung true.
- If a passage is a well-known speech, broadcast or recording, transcribe it in your own
  shortened words instead of verbatim, starting the text with "(paraphrased)"."""


def _transcribe_span(ctx: Context, offset: float, length: float,
                     refused: list[dict]) -> tuple[list[dict], list[MusicPart]]:
    """Transcript rows and music of the audio from offset, length seconds long. A stretch Gemini
    refuses (its recitation check on a quoted verse or song) is halved and asked again, so the
    rest keeps its exact words; a short one still refused is asked for a paraphrase, and failing
    that left out. Both are noted in refused."""
    piece = ctx.work / "piece.ogg"
    # Re-encoded, not "-c copy": a copied Ogg cut can start with broken timestamps
    # ("huge granule pos") that Gemini rejects as malformed. About a second per piece.
    _ffmpeg("-v", "error", "-ss", f"{offset:.2f}", "-t", f"{length:.2f}",
            "-i", str(ctx.audio_path), "-c:a", "libopus", "-b:a", "24k", str(piece))
    if piece.stat().st_size < EMPTY_PIECE_BYTES:  # only the Ogg header: the audio ended early
        log.warning("transcript %s-%s: no audio left, skipped", mmss(offset), mmss(offset + length))
        return [], []
    audio = gemini.inline(piece.read_bytes(), "audio/ogg")
    try:
        result = gemini.generate_json([audio, TRANSCRIBE_PROMPT], TRANSCRIBE_SCHEMA, ctx.usage,
                                      "transcribe", max_output_tokens=16384)
    except gemini.GeminiRefused as exc:
        if length >= 2 * MIN_REFUSED_SPAN_S:
            log.warning("transcript %s-%s: %s; asking again in halves", mmss(offset), mmss(offset + length), exc)
            half = length / 2
            first = _transcribe_span(ctx, offset, half, refused)
            second = _transcribe_span(ctx, offset + half, length - half, refused)
            return first[0] + second[0], first[1] + second[1]
        # Usually song lyrics or a quoted passage Gemini won't repeat word for word: ask for it
        # paraphrased, and as a last resort without lyrics.
        log.warning("transcript %s-%s: %s; retrying paraphrased", mmss(offset), mmss(offset + length), exc)
        result = {}
        for extra in (PARAPHRASE_LYRICS, NO_LYRICS):
            try:
                result = gemini.generate_json([audio, TRANSCRIBE_PROMPT + extra], TRANSCRIBE_SCHEMA,
                                              ctx.usage, "transcribe", max_output_tokens=16384)
                refused.append(refusals.refusal(offset, offset + length, "paraphrased"))
                break
            except gemini.GeminiRefused:
                log.warning("transcript %s-%s: declined again", mmss(offset), mmss(offset + length))
        else:
            return _speech_to_text(ctx, piece, offset, length, refused), []
    rows: list[dict] = []
    music: list[MusicPart] = []
    for s in result.get("segments", []):
        start, end, words = parse_ts(s.get("start")), parse_ts(s.get("end")), (s.get("text") or "").strip()
        if start is None or not words:
            continue
        end = end if end is not None and end >= start else start + 2
        language = (s.get("language") or "").strip().lower()[:8] or None
        translation = (s.get("translation") or "").strip()
        rows.append({
            "id": ctx.id,
            "start": offset + min(start, length),
            "end": offset + min(end, length),
            "text": words,
            "language": language,
            "translation": translation if translation and language != "en" and translation != words else None,
            "sung": bool(s.get("sung")),
        })
    for m in result.get("music", []):
        start, end = parse_ts(m.get("start")), parse_ts(m.get("end"))
        if start is not None and end is not None and end > start:
            music.append(MusicPart(offset + start, offset + min(end, length),
                                   (m.get("title") or "").strip(), (m.get("artist") or "").strip()))
    return rows, music


def _speech_to_text(ctx: Context, piece: Path, offset: float, length: float, refused: list[dict]) -> list[dict]:
    """Rows for a stretch Gemini refused three times, from Google Speech-to-Text (no recitation
    check); none when that is off or fails, and the stretch is noted as missing."""
    lines: list[dict] = []
    if speech.enabled() and length <= speech.MAX_SECONDS:
        try:
            lines = speech.transcribe_clip(piece)
        except speech.SpeechError as exc:
            log.warning("transcript %s-%s: Speech-to-Text failed: %s", mmss(offset), mmss(offset + length), exc)
    if not lines:
        log.warning("transcript %s-%s left out (declined three times)", mmss(offset), mmss(offset + length))
        refused.append(refusals.refusal(offset, offset + length, "missing"))
        return []
    log.info("transcript %s-%s: %d lines from Speech-to-Text", mmss(offset), mmss(offset + length), len(lines))
    refused.append(refusals.refusal(offset, offset + length, "speech-to-text", " ".join(l["text"] for l in lines)))
    return [{"id": ctx.id, "start": offset + min(l["start"], length), "end": offset + min(l["end"], length),
             "text": l["text"], "language": l["language"], "translation": None, "sung": False} for l in lines]


def transcribe(ctx: Context) -> None:
    if not ctx.merge:
        with engine.begin() as db:
            # Saved translations and dubs follow the old transcript line by line: they go with it.
            # What each translation said is kept, and redone at the end reusing every unchanged line.
            ctx.saved_translations = translate.saved_translations(db, ctx.id)
            db.execute(text("DELETE FROM transcript_segments WHERE video_id = :id"), {"id": ctx.id})
            db.execute(text("DELETE FROM video_translations WHERE video_id = :id"), {"id": ctx.id})
            db.execute(text("DELETE FROM video_dubs WHERE video_id = :id"), {"id": ctx.id})
            db.execute(text("DELETE FROM gemini_refusals WHERE video_id = :id AND step IN ('transcript', 'translation')"),
                       {"id": ctx.id})
        for f in (Path(settings.media_dir) / ctx.id).glob("dub-*.m4a"):
            f.unlink(missing_ok=True)
    ctx.music = []
    if not ctx.audio_path.exists():
        return

    rows: list[dict] = []
    music: list[MusicPart] = []
    refused: list[dict] = []
    total = ctx.duration or AUDIO_CHUNK_S
    offset = 0.0
    while total - offset >= 1:
        length = min(AUDIO_CHUNK_S, total - offset)
        piece_rows, piece_music = _transcribe_span(ctx, offset, length, refused)
        rows += piece_rows
        music += piece_music
        offset += AUDIO_CHUNK_S
    if ctx.merge:
        ctx.new_segments, ctx.refused["transcript"] = rows, refused
        log.info("transcript: %d segments found, merged at the end", len(rows))
        return
    refusals.replace(ctx.id, "transcript", refused)

    if rows:
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO transcript_segments (video_id, start_s, end_s, text, language, translation, sung)"
                    " VALUES (:id, :start, :end, :text, :language, :translation, :sung)"
                ),
                rows,
            )
    ctx.music = merge_music(music)
    log.info("transcript: %d segments, %d music stretches", len(rows), len(ctx.music))


# Kinds of "key visuals": notable things worth a screenshot on the detail page.
# Each subject gets one screenshot per video (its first sighting); there is no limit.
# What makes a picture findable when nobody says the word: the description names the main thing,
# this lists the rest, small and background details included.
ELEMENTS_RULE = """- elements: up to 12 short names of the distinct things visible in the frame, including small,
  partly hidden or background details someone might search for: objects, symbols and emblems,
  logos, flags, artworks, statues, buildings, animals, plants, vehicles, notable clothing or
  jewellery, signs. Be specific when recognisable ("Eye of Providence", "owl statue", "Coca-Cola
  logo", "Masonic apron", "black cat"); otherwise plain ("candle", "skull", "pyramid painting").
  Lowercase unless a proper name. Leave out people's names (never from a face), everyday
  surroundings (person, man, woman, wall, sky, trees, grass, building, street, room, table, chair,
  plate, screen, clothing in general) and the burned-in subtitles. [] when nothing is notable."""

SUBJECT_KINDS = ["landmark", "statue", "place", "artifact", "artwork", "map", "event", "symbol"]

FRAMES_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "frames": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "frame": {"type": "INTEGER"},
                    "has_text": {"type": "BOOLEAN"},
                    "ocr_text": {"type": "STRING"},
                    "description": {"type": "STRING"},
                    "subject": {"type": "STRING"},
                    "subject_kind": {"type": "STRING", "enum": SUBJECT_KINDS + ["none"]},
                    "elements": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["frame", "has_text", "ocr_text", "description", "subject", "subject_kind",
                             "elements"],
            },
        }
    },
    "required": ["frames"],
}

FRAMES_PROMPT = """These are numbered stills from one video. For every frame:

- has_text: true only when the frame shows text worth reading: a document, letter, slide,
  headline, chart, sign, chat or social media screenshot, name caption, information graphic.
  false when the only text is burned-in subtitles of what is being said, TV channel or programme
  logos (FOX NEWS, C-SPAN), LIVE / BREAKING NEWS labels, clocks, watermarks, or the buttons and
  menus of a video player. A news headline or name caption next to such a logo does count.
  Also false when you can't actually read it: scribbles, illegible handwriting, made-up symbols
  or letters, text too small or blurred to make out. Describe such writing instead.
- ocr_text: when has_text, the text exactly as shown (keep the original language; add an English
  translation in [brackets] if it is not English). Only what you can read: never guess letters
  or fill in characters. Otherwise "".
- description: one plain English sentence on what is shown: people (name them only if a caption
  or text names them, or they are clearly a well-known public figure), place, landmark,
  objects, what is happening.
- subject / subject_kind: the one notable thing the frame is about, if any, worth remembering
  from the video. subject_kind is one of:
    landmark  a monument, famous building, ruin, temple, pyramid, bridge
    statue    a statue, sculpture, relief, carving
    place     a recognisable city, site, region or natural feature (not generic scenery)
    artifact  a historical or museum object, tool, weapon, coin, manuscript, inscription
    artwork   a painting, mural, mosaic, illustration of a historical scene
    map       a map, diagram of a site, reconstruction drawing
    event     archival photo or footage of a historical event (a war, disaster, launch, ceremony)
    symbol    a symbol, emblem or hidden motif the frame draws attention to, often esoteric or
              easy to miss: Eye of Providence, ouroboros, compass and square, pentagram, ankh,
              Flower of Life or other sacred geometry, a symbol hidden in a painting, building
              or banknote. Prefer symbol over the kind of the object it is on when the frame is
              about the symbol. Name the symbol and where it appears ("Eye of Providence on the
              dollar bill"). A channel, brand or company logo is not a symbol.
  subject is a short specific name, e.g. "Great Sphinx of Giza", "Hagia Sophia interior",
  "Apollo 11 launch", "Map of the Roman Empire", "Ouroboros in an alchemy manuscript"; when unsure of the exact identity, describe it
  briefly instead ("Bronze statue of a seated pharaoh"). Use subject "" and subject_kind "none"
  for presenters, interviews, talking heads, crowds, generic scenery or stock footage, logos,
  title cards, and frames that only show text. Never identify a person by their face: people
  are not subjects.
""" + ELEMENTS_RULE


# When Gemini declines to copy a frame's text (its recitation check: scripture, lyrics, a famous
# passage on a slide): keep the meaning, so the slide can still be searched and translated.
PARAPHRASE_SCREEN_TEXT = """
If the text on screen is a well-known passage (scripture, song lyrics, a famous book or speech) that
you can't copy word for word, give ocr_text as its reference if shown (such as "Leviticus 16:8")
followed by a close paraphrase, starting with "(paraphrased)"."""



def tidy_ocr(raw: str) -> str:
    """Tesseract's lines joined back into paragraphs: hyphenated breaks mended, noise lines
    (stray marks, mostly symbols) dropped."""
    paragraphs, current = [], []
    for line in raw.splitlines():
        line = " ".join(line.split())
        letters = sum(c.isalnum() for c in line)
        if not line or letters < max(3, len(line) // 2):
            if current:
                paragraphs.append(current)
                current = []
            continue
        current.append(line)
    if current:
        paragraphs.append(current)
    out = []
    for lines in paragraphs:
        text_ = lines[0]
        for line in lines[1:]:
            text_ = text_[:-1] + line if text_.endswith("-") else f"{text_} {line}"
        out.append(text_)
    return "\n\n".join(out)


def _tesseract(path: Path, models: str = "eng") -> str:
    try:
        r = subprocess.run(["tesseract", str(path), "-", "-l", models, "--psm", "3"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("tesseract failed: %s", exc)
        return ""
    words = tidy_ocr(r.stdout)
    return words if len(words) >= 20 else ""


def high_contrast(img: Image.Image) -> Image.Image:
    """A copy Tesseract reads better: grey, twice the size, and 2.2 times the contrast. For dim
    slides (light-grey text on a dark-grey page, a darkened scan), where Tesseract's
    black-and-white split loses the text in the background. (Stretching the darkest to the
    lightest pixel isn't enough: black bars or redaction boxes already span the full range.)"""
    grey = ImageOps.grayscale(img)
    grey = grey.resize((grey.width * 2, grey.height * 2), Image.LANCZOS)
    return ImageEnhance.Contrast(grey).enhance(2.2)


def read_text_locally(path: Path, models: str = "eng") -> str:
    """The text on a frame, read by Tesseract (in the video's scripts, see video_ocr_models); when
    that finds nothing, again on a high-contrast copy. Empty when there is none or it fails."""
    words = _tesseract(path, models)
    if words:
        return words
    try:
        with Image.open(path) as img:
            enhanced = path.with_name(path.stem + "-contrast.png")
            high_contrast(img).save(enhanced)
    except OSError as exc:
        log.warning("high-contrast copy of %s failed: %s", path.name, exc)
        return ""
    try:
        return _tesseract(enhanced, models)
    finally:
        enhanced.unlink(missing_ok=True)


def _describe_frames(batch: list[Keyframe], usage: gemini.Usage, extra: str = "",
                     refused: list[dict] | None = None, ocr: str = "eng") -> list[tuple[Keyframe, dict]]:
    """Gemini's description of each frame of the batch. A refused batch (recitation of a quoted
    passage, say) is split and asked again, so one slide can't drop eleven others; a single
    refused frame is asked again for a paraphrase of its text, then read with Tesseract."""
    parts: list[dict | str] = [FRAMES_PROMPT + extra]
    for i, kf in enumerate(batch, 1):
        parts.append(f"Frame {i} (at {mmss(kf.t_s)}):")
        parts.append(gemini.inline(_jpeg_for_gemini(kf.path), "image/jpeg"))
    try:
        result = gemini.generate_json(parts, FRAMES_SCHEMA, usage, "frames", media_resolution="MEDIUM")
    except gemini.GeminiRefused as exc:
        if len(batch) > 1:
            mid = len(batch) // 2
            return (_describe_frames(batch[:mid], usage, extra, refused, ocr)
                    + _describe_frames(batch[mid:], usage, extra, refused, ocr))
        if not extra:
            return _describe_frames(batch, usage, PARAPHRASE_SCREEN_TEXT, refused, ocr)
        # Still declined (even a summary is: the check blocks the image, not the wording):
        # read the text locally instead.
        words = read_text_locally(batch[0].path, ocr)
        log.warning("frame %s: %s; read %d characters with Tesseract",
                    mmss(batch[0].t_s), exc, len(words))
        if refused is not None:
            t = batch[0].t_s
            refused.append(refusals.refusal(t, t, "tesseract", words) if words else refusals.refusal(t, t, "missing"))
        return [(batch[0], {"has_text": bool(words), "ocr_text": words})] if words else []
    out: list[tuple[Keyframe, dict]] = []
    done: set[int] = set()
    for f in result.get("frames", []):
        n = f.get("frame")
        if isinstance(n, int) and 1 <= n <= len(batch) and n not in done:
            done.add(n)
            out.append((batch[n - 1], f))
    return out


def analyze_frames(ctx: Context) -> None:
    shots_dir = ctx.media / "frames"
    if not ctx.merge:
        shutil.rmtree(shots_dir, ignore_errors=True)
        with engine.begin() as db:
            # Screenshots members added stay (their files are in media/<id>/added).
            db.execute(text("DELETE FROM frames WHERE video_id = :id AND source = 'ai'"), {"id": ctx.id})
    refused: list[dict] = []
    rows: list[dict] = []
    seen_subjects: set[str] = set()
    for b in range(0, len(ctx.keyframes), FRAMES_PER_CALL):
        for kf, f in _describe_frames(ctx.keyframes[b:b + FRAMES_PER_CALL], ctx.usage, refused=refused,
                                      ocr=ctx.ocr_models):
            ocr = (f.get("ocr_text") or "").strip()
            has_text = bool(f.get("has_text")) and bool(ocr)
            subject, kind = clean_subject(f.get("subject"), f.get("subject_kind"))
            new_subject = bool(subject) and subject.lower() not in seen_subjects
            if new_subject:
                seen_subjects.add(subject.lower())
            rows.append({
                "id": ctx.id,
                "t": kf.t_s,
                "has_text": has_text,
                "ocr": ocr if has_text else None,
                "desc": (f.get("description") or "").strip() or None,
                "src": kf.path,  # the screenshot is copied only for rows that are stored
                "subject": subject if new_subject else None,
                "kind": kind if new_subject else None,
                "elements": clean_elements(f.get("elements")),
            })
    if ctx.merge:
        ctx.new_frames, ctx.refused["frames"] = rows, refused
        log.info("frames: %d analysed, merged at the end", len(rows))
        return
    save_screenshots(ctx, rows)
    insert_frames(rows)
    refusals.replace(ctx.id, "frames", refused)
    log.info("frames: %d analysed, %d with text, %d key visuals",
             len(rows), sum(r["has_text"] for r in rows), sum(bool(r["subject"]) for r in rows))


def save_screenshots(ctx: Context, rows: list[dict]) -> None:
    """Copies the frame of each row with text or a key visual to the media folder."""
    shots_dir = ctx.media / "frames"
    for r in rows:
        r["shot"] = None
        if r["has_text"] or r["subject"]:
            shots_dir.mkdir(parents=True, exist_ok=True)
            name = f"{r['t']:08.1f}.jpg"
            shutil.copyfile(r["src"], shots_dir / name)
            r["shot"] = f"{ctx.id}/frames/{name}"


def insert_frames(rows: list[dict], db=None) -> list[int]:
    """Stores the rows (after save_screenshots); returns their ids in order."""
    if not rows:
        return []
    rows = [{"elements": None, **r} for r in rows]  # a Tesseract-only row has none
    sql = text("INSERT INTO frames (video_id, t_s, has_text, ocr_text, description, screenshot_path,"
               " subject, subject_kind, elements, elements_at)"
               " VALUES (:id, :t, :has_text, :ocr, :desc, :shot, :subject, :kind, :elements, now())"
               " RETURNING id")
    if db is None:
        with engine.begin() as conn:
            return [conn.execute(sql, r).scalar_one() for r in rows]
    return [db.execute(sql, r).scalar_one() for r in rows]


def clean_elements(raw) -> str | None:
    """Gemini's element list as stored: "owl statue, Eye of Providence", without repeats."""
    seen: dict[str, str] = {}
    for e in raw if isinstance(raw, list) else []:
        e = " ".join(str(e).split()).strip(" .,;")[:60]
        if len(e) >= 2 and e.lower() not in seen:
            seen[e.lower()] = e
    return ", ".join(list(seen.values())[:12]) or None


def clean_subject(subject, kind) -> tuple[str | None, str | None]:
    """The model's subject, or (None, None) when it isn't a usable key visual."""
    subject = " ".join(str(subject or "").split()).strip(" .")[:120]
    if kind not in SUBJECT_KINDS or len(subject) < 3:
        return None, None
    return subject, kind


def _jpeg_for_gemini(path: Path) -> bytes:
    with Image.open(path) as img:
        if img.width > FRAME_SEND_WIDTH:
            img = img.resize((FRAME_SEND_WIDTH, round(img.height * FRAME_SEND_WIDTH / img.width)))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=80)
        return buf.getvalue()


def identify_music(ctx: Context) -> None:
    """Music stretches found while transcribing: looked up by fingerprint on AcoustID when
    ACOUSTID_API_KEY is set; otherwise only songs Gemini named with certainty are kept."""
    with engine.begin() as db:
        db.execute(text("DELETE FROM music_tracks WHERE video_id = :id AND source <> 'member'"), {"id": ctx.id})
    for old in ctx.media.glob("cover-*.jpg"):
        old.unlink()
    rows: list[dict] = []
    for m in ctx.music:
        found = _acoustid(ctx, m) if settings.acoustid_api_key else None
        if found:
            row = {"start": m.start_s, "end": m.end_s, **found, "source": "acoustid"}
        elif m.title:
            row = {"start": m.start_s, "end": m.end_s, "title": m.title, "artist": m.artist or None,
                   "album": None, "release_group": None, "source": "gemini", "confidence": None}
        else:
            continue
        # A name an admin corrected on the Music page wins (before the album lookup, which uses it).
        with engine.connect() as db:
            row["title"], row["artist"] = corrected_song(db, row["title"], row["artist"])
        shop = _itunes_search(row["title"], row["artist"]) or {}
        row["album"] = shop.get("album") or row["album"]
        row["id"] = ctx.id
        row["cover"] = _cover_art(ctx, shop.get("cover_url"), row.get("release_group"))
        rows.append(row)
    if rows:
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO music_tracks (video_id, start_s, end_s, title, artist, album, source, confidence,"
                    " musicbrainz_release_group, cover_path)"
                    " VALUES (:id, :start, :end, :title, :artist, :album, :source, :confidence,"
                    " :release_group, :cover)"
                ),
                rows,
            )
    log.info("music: %d stretches, %d identified", len(ctx.music), len(rows))


def _acoustid(ctx: Context, m: MusicPart) -> dict | None:
    clip = ctx.work / "music.ogg"
    _ffmpeg("-v", "error", "-ss", f"{m.start_s:.2f}", "-t", f"{min(m.end_s - m.start_s, 120):.2f}",
            "-i", str(ctx.audio_path), "-c", "copy", str(clip))
    fp = subprocess.run(["fpcalc", "-json", str(clip)], capture_output=True, text=True)
    if fp.returncode != 0:
        return None
    info = json.loads(fp.stdout)
    time.sleep(0.4)  # AcoustID allows 3 requests a second
    try:
        # POST, so the client key is in the body rather than the URL.
        r = httpx.post(
            "https://api.acoustid.org/v2/lookup",
            data={"client": settings.acoustid_api_key, "duration": int(info["duration"]),
                  "fingerprint": info["fingerprint"], "meta": "recordings releasegroups"},
            timeout=30,
        )
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("AcoustID lookup failed: %s", exc)
        return None
    if data.get("status") != "ok":
        # e.g. "invalid API key": lookups need an application key, not the user key.
        log.warning("AcoustID error: %s", (data.get("error") or {}).get("message", r.status_code))
        return None
    results = data.get("results", [])
    for res in sorted(results, key=lambda x: -x.get("score", 0)):
        if res.get("score", 0) < 0.5 or not res.get("recordings"):
            continue
        rec = res["recordings"][0]
        if not rec.get("title"):
            continue
        album = _pick_album(rec.get("releasegroups") or [])
        return {
            "title": rec["title"],
            "artist": ", ".join(a["name"] for a in rec.get("artists", [])) or None,
            "album": album.get("title"),
            "release_group": album.get("id"),
            "confidence": res["score"],
        }
    return None


# MusicBrainz asks for a descriptive User-Agent and at most one request a second.
MB_HEADERS = {"User-Agent": "Lens/1.0 (personal video library)", "Accept": "application/json"}


def _album_rank(group: dict, date: str | None = None, status: str | None = "Official") -> tuple:
    """Lower is better: official releases before bootlegs, albums before EPs and singles,
    originals before compilations and live albums, then the earliest release."""
    kind = group.get("type") or group.get("primary-type")
    extra = group.get("secondarytypes") or group.get("secondary-types") or []
    return (status != "Official", {"Album": 0, "EP": 1, "Single": 2}.get(kind, 3), len(extra), date or "9999")


def _pick_album(groups: list[dict]) -> dict:
    return min(groups, key=_album_rank) if groups else {}


def _same_artist(a: str | None, b: str | None) -> bool:
    """'The Jimi Hendrix Experience' matches 'Jimi Hendrix'; 'Queen' doesn't match 'Madonna'."""
    words = lambda x: set(re.findall(r"\w+", slugify(x or "").replace("-", " "))) - {"the", "and", "feat"}  # noqa: E731
    wa, wb = words(a), words(b)
    return bool(wa and wb and (wa <= wb or wb <= wa or len(wa & wb) >= 2))


def _itunes_search(title: str, artist: str | None) -> dict | None:
    """Album and cover from Apple's free iTunes Search API: popularity-ranked, so it finds the
    album a song is known from (Billie Jean -> Thriller) rather than a box set or live album."""
    time.sleep(0.5)
    try:
        r = httpx.get("https://itunes.apple.com/search",
                      params={"term": f"{title} {artist or ''}".strip(), "entity": "song", "limit": 10}, timeout=20)
        results = r.json().get("results", []) if r.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return None
    for res in results:
        if artist and not _same_artist(artist, res.get("artistName")):
            continue
        if slugify(title)[:12] not in slugify(res.get("trackName", "")):
            continue
        art = res.get("artworkUrl100") or ""
        return {
            "album": res.get("collectionName"),
            "cover_url": art.replace("100x100bb", "600x600bb") if art else None,
        }
    return None


def _cover_art(ctx: Context, url: str | None, release_group: str | None) -> str | None:
    """Saves the album cover in the video's media folder: from iTunes when found, otherwise
    from the Cover Art Archive for the MusicBrainz album."""
    candidates = []
    if url and url.startswith("https://") and ".mzstatic.com/" in url:
        candidates.append(url)
    if release_group and re.fullmatch(r"[0-9a-f-]{36}", release_group):
        candidates.append(f"https://coverartarchive.org/release-group/{release_group}/front-500")
    for src in candidates:
        name = f"cover-{hashlib.sha1(src.encode()).hexdigest()[:16]}.jpg"
        dest = ctx.media / name
        if not dest.exists():
            try:
                r = httpx.get(src, follow_redirects=True, timeout=30, headers=MB_HEADERS)
            except httpx.HTTPError:
                continue
            if r.status_code != 200 or not r.content.startswith(b"\xff\xd8"):
                continue
            ctx.media.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(r.content)
        return f"{ctx.id}/{name}"
    return None


DATE_PRECISIONS = ["day", "month", "year", "decade", "century", "millennium", "approx"]
MAX_DATES = 40

SUMMARY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "summary": {"type": "STRING"},
        "tags": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING"},
                    "kind": {"type": "STRING", "enum": TAG_KINDS},
                    "at": {"type": "STRING", "description": "MM:SS where it first comes up, or empty"},
                },
                "required": ["name", "kind", "at"],
            },
        },
        "dates": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "label": {"type": "STRING", "description": "the date as the video puts it"},
                    "year_from": {"type": "INTEGER", "description": "negative for BC"},
                    "year_to": {"type": "INTEGER", "description": "same as year_from unless a span"},
                    "month": {"type": "INTEGER", "description": "1-12, or 0 when not given"},
                    "day": {"type": "INTEGER", "description": "1-31, or 0 when not given"},
                    "precision": {"type": "STRING", "enum": DATE_PRECISIONS},
                    "years_ago": {"type": "INTEGER", "description": "N for \"N years ago\", else 0"},
                    "event": {"type": "STRING"},
                    "at": {"type": "STRING", "description": "MM:SS where it first comes up, or empty"},
                },
                "required": ["label", "year_from", "year_to", "month", "day", "precision", "years_ago", "event", "at"],
            },
        },
        "dynasties": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING"},
                    "at": {"type": "STRING", "description": "MM:SS where it first comes up, or empty"},
                },
                "required": ["name", "at"],
            },
        },
    },
    "required": ["summary", "tags", "dynasties", "dates"],
}

SUMMARY_PROMPT = """Below are the title, transcript and on-screen content of one video.

Write:
- summary: 2 to 4 plain English sentences on what the video is about and what is said or shown.
  Report claims as claims ("he says…"); don't judge them.
- tags: up to 12 tags someone would search for: people named in the video, places, landmarks,
  organisations or events, time periods, and the main topics. Short names in English
  ("Aruba", "Simón Bolívar", "World War II", "Climate"), no hashtags, no generic tags like "video"
  or "news".
  Dynasties don't go in tags; they have their own list.
- dynasties: every dynasty, royal house or ruling family named anywhere in the transcript or on
  screen, even once in passing ("a Merovingian necropolis" -> Merovingian dynasty, "one of the
  Ptolemies" -> Ptolemaic dynasty), also when a member is in the tags (Cleopatra). Not a single
  member alone, not a country or empire (Ottoman Empire), not a person who only shares the
  name. One name per dynasty, in this form: "<Adjective> dynasty" where English uses one
  ("Merovingian dynasty", "Ming dynasty", "Tudor dynasty"), otherwise "House of <Name>"
  ("House of Savoy", "House of Habsburg") or "<Name> family" for non-royal ones ("Medici family",
  "Rothschild family"). Only dynasties named in this video's material; the existing tags at
  the end are a naming guide, never a source. Empty when there are none.
- dates: the dates and years the video names for things that happened (or are said to have
  happened, or are predicted), in the order they come up, at most 40. Only dates actually said or
  shown, never ones you work out yourself, and not the video's own upload or recording date.
  label: as the video puts it ("14 July 1789", "1307", "the 1300s", "312 BC", "World War I"
  only when it gives the years). year_from/year_to: the years covered, negative for BC, both the
  same for one year or day; a span ("1914 to 1918") from first to last; "the 1300s" or "the 14th
  century" 1301 to 1400; "the 1960s" 1960 to 1969. month/day only for an exact date, else 0.
  precision: day, month, year, decade, century or millennium. event: what happened then, at
  most 8 words, in English ("Templars arrested in France"). One entry per date and event.
  Times given as "N years ago" ("10,000 years ago", "about 17,000 years ago") count too:
  years_ago = N, precision approx, label as said, year_from and year_to 0 (worked out later).
  Otherwise years_ago 0. Not durations ("it took 10,000 years") or ages ("17,000 years later").
  at = MM:SS where it first comes up, if you can tell.
  The material ends with the library's existing tags. When one means the same thing as a tag
  you would give, use its exact name ("Aliens", not "Alien" or "The Aliens"). Only reuse a tag
  for the same person, place or subject: names that look alike can be different (World War I
  and World War II; two people with similar names), so give a new tag when in doubt."""

MAX_TAGS = 12
MAX_DYNASTY_TAGS = 6
EXISTING_TAGS_IN_PROMPT = 500  # the most used ones; enough to cover the recurring subjects


_DYNASTY_FILLER = re.compile(r"\b(dynasty|dynasties|house|of|the|family|families|royal|clan|de|von|van)\b", re.I)


def named_in(material: str, name: str) -> bool:
    """True when a dynasty's name really occurs in the material: a word of it (filler such as
    "House of" or "dynasty" left out) appears, matched on its first 6 letters at a word start,
    so "Ptolemaic dynasty" matches "the Ptolemies" and "Merovingian dynasty" "Merovingians".
    Guards against Gemini borrowing a dynasty from the existing-tags list."""
    words = [w for w in re.findall(r"[^\W\d_]+", _DYNASTY_FILLER.sub(" ", name)) if len(w) >= 3]
    return any(re.search(r"\b" + re.escape(w[:6]), material, re.I) for w in words)


def clean_dates(raw: list[dict], source: str, ref_year: int | None = None) -> list[dict]:
    """Checks Gemini's dates: plausible years (BC as negatives, no year 0), a valid month/day only
    for exact dates, and for a year, month or day the year's number has to occur in the video's
    material, so dates Gemini works out (or borrows) itself are left out. "N years ago" becomes an
    approximate year, counted back from ref_year (when the video was posted; else this year), and
    N has to occur in the material. Duplicates dropped."""
    from datetime import date

    ref_year = ref_year or date.today().year
    # "13,000" and "13.000" count as 13000 when checking that a number occurs.
    source = re.sub(r"(?<=\d)[,.](?=\d{3}(?!\d))", "", source)
    out: list[dict] = []
    seen: set[tuple] = set()
    for d in raw[:MAX_DATES * 2]:
        try:
            ago = int(d.get("years_ago") or 0)
            if ago > 0:
                # Only a point counted back from now ("10,000 years ago", "a 2,700-year-old
                # stone"), not a duration ("for 35 years") or a time after some event.
                if not re.search(r"\bago\b|years?[ -]old", str(d.get("label") or ""), re.I):
                    continue
                if not re.search(rf"(?<!\d){ago}(?!\d)", source):
                    continue
                year = ref_year - ago
                year = year if year > 0 else year - 1  # no year 0: 1 year before 1 AD is 1 BC
                d = {**d, "year_from": year, "year_to": year, "precision": "approx", "month": 0, "day": 0}
            y0, y1 = int(d.get("year_from")), int(d.get("year_to") or d.get("year_from"))
        except (TypeError, ValueError):
            continue
        if y1 < y0:
            y0, y1 = y1, y0
        precision = d.get("precision") if d.get("precision") in DATE_PRECISIONS else "year"
        label = " ".join(str(d.get("label") or "").split())[:80]
        event = " ".join(str(d.get("event") or "").split())[:120]
        if not label or not event or 0 in (y0, y1) or not (-100_000 <= y0 <= 3000 and -100_000 <= y1 <= 3000):
            continue
        if precision in ("day", "month", "year") and not re.search(rf"(?<!\d){abs(y0)}(?!\d)", source):
            continue
        month = d.get("month") if isinstance(d.get("month"), int) and 1 <= d["month"] <= 12 else None
        day = d.get("day") if month and isinstance(d.get("day"), int) and 1 <= d["day"] <= 31 else None
        if precision not in ("day", "month"):
            month = day = None
        elif month is None:
            precision = "year"  # "exact" without a month is just the year
        # An exact day is one entry (Gemini sometimes repeats it in other words); years and
        # spans can hold several events.
        key = (y0, month, day) if precision == "day" else (y0, y1, month, day, event.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append({"year_from": y0, "year_to": y1, "month": month, "day": day, "precision": precision,
                    "label": label, "event": event, "t_s": parse_ts(d.get("at"))})
        if len(out) >= MAX_DATES:
            break
    return out


def summarize_and_tag(ctx: Context) -> None:
    with engine.connect() as db:
        series = db.execute(
            text("SELECT s.name FROM videos v JOIN series s ON s.id = v.series_id WHERE v.id = :id"), {"id": ctx.id}
        ).scalar()
        speech = db.execute(
            text("SELECT start_s, coalesce(translation, text) FROM transcript_segments WHERE video_id = :id ORDER BY start_s"),
            {"id": ctx.id},
        ).all()
        frames = db.execute(
            text("SELECT t_s, ocr_text, concat_ws(' ', note, description) FROM frames"
                 " WHERE video_id = :id ORDER BY t_s"), {"id": ctx.id}
        ).all()
        existing_tags = db.execute(
            text(
                "SELECT t.name FROM tags t JOIN video_tags vt ON vt.tag_id = t.id WHERE vt.video_id <> :id"
                " GROUP BY t.id ORDER BY count(DISTINCT vt.video_id) DESC, t.name LIMIT :n"
            ),
            {"id": ctx.id, "n": EXISTING_TAGS_IN_PROMPT},
        ).scalars().all()
    if not speech and not frames:
        log.info("nothing to summarise")
        return

    lines = [f"Title: {ctx.video.get('title') or '(none)'}"]
    if series:
        lines.append(f"Series: {series}")
    if ctx.video.get("description"):
        lines.append(f"Description: {ctx.video['description']}")
    lines.append("\nTranscript:")
    lines += [f"[{mmss(t)}] {s}" for t, s in speech] or ["(no speech)"]
    lines.append("\nOn screen:")
    for t, ocr, desc in frames:
        lines.append(f"[{mmss(t)}] {desc or ''}" + (f" Text: {ocr}" if ocr else ""))
    material = "\n".join(lines)[:400_000]
    if existing_tags:
        material += "\n\nExisting tags: " + "; ".join(existing_tags)

    try:
        result = gemini.generate_json([SUMMARY_PROMPT, material], SUMMARY_SCHEMA, ctx.usage, "summary")
    except gemini.GeminiRefused as exc:
        log.warning("summary skipped: %s", exc)
        refusals.replace(ctx.id, "summary", [refusals.refusal(None, None, "missing")])
        return
    refusals.replace(ctx.id, "summary", [])
    summary = (result.get("summary") or "").strip() or None

    with engine.begin() as db:
        # A summary an admin corrected by hand is kept (summary_edited).
        db.execute(text("UPDATE videos SET summary = CASE WHEN summary_edited THEN summary ELSE :s END,"
                        " updated_at = now() WHERE id = :id"), {"s": summary, "id": ctx.id})
        old_tags = db.execute(
            text("DELETE FROM video_tags WHERE video_id = :id AND source = 'ai' RETURNING tag_id"), {"id": ctx.id}
        ).scalars().all()
        seen: set[int] = set()
        counts = {"dynasty": 0, "rest": 0}
        source = material.split("\nExisting tags:")[0]  # the video's own material, not the tag list
        wanted = list(result.get("tags", [])) + [
            {"name": d.get("name"), "kind": "dynasty", "at": d.get("at")} for d in result.get("dynasties", [])
        ]
        left_out: list[str] = []
        skipped: set[int] = set()
        for tag in wanted:
            name = clean_tag_name(tag.get("name") or "")[:80]
            if not slugify(name):
                continue
            kind = tag.get("kind") if tag.get("kind") in TAG_KINDS else "topic"
            # Up to 12 tags, plus up to MAX_DYNASTY_TAGS dynasties (listed even when named in passing).
            group = "dynasty" if kind == "dynasty" else "rest"
            if counts[group] >= (MAX_DYNASTY_TAGS if group == "dynasty" else MAX_TAGS):
                continue
            counts[group] += 1
            # Follows merges: a name an admin merged into another tag gets that tag.
            tag = get_or_create_tag(db, name, kind)
            tag_id = tag["id"]
            # A dynasty (however it arrived: the dynasties list, or a tag that already exists as
            # one) only when the video itself names it, not borrowed from the existing-tags list.
            if tag["kind"] == "dynasty" and not named_in(source, tag["name"]) and not named_in(source, name):
                left_out.append(name)
                skipped.add(tag_id)
                continue
            if tag_id in seen:
                continue
            seen.add(tag_id)
            db.execute(
                text(
                    "INSERT INTO video_tags (video_id, tag_id, source, t_s) VALUES (:v, :t, 'ai', :at)"
                    " ON CONFLICT (video_id, tag_id, source) DO NOTHING"
                ),
                {"v": ctx.id, "t": tag_id, "at": parse_ts(tag.get("at"))},
            )
        if left_out:
            log.info("dynasties the video doesn't name, left out: %s", left_out)
        db.execute(text("DELETE FROM video_dates WHERE video_id = :id"), {"id": ctx.id})
        posted = ctx.video.get("uploaded_on") or ctx.video.get("posted_at")  # "last year" is relative to this
        dates = clean_dates(result.get("dates", []), source, posted.year if posted else None)
        if dates:
            db.execute(
                text(
                    "INSERT INTO video_dates (video_id, year_from, year_to, month, day, precision, label, event, t_s)"
                    " VALUES (:v, :year_from, :year_to, :month, :day, :precision, :label, :event, :t_s)"
                ),
                [{"v": ctx.id, **d} for d in dates],
            )
        # Tags of the previous analysis that no video uses any more.
        dropped = delete_unused_tags(db, (set(old_tags) | skipped) - seen)
    log.info("summary: %d chars, %d tags, %d dates (%d unused old tags deleted)",
             len(summary or ""), len(seen), len(dates), dropped)


def embed(ctx: Context) -> None:
    """Embeddings (bge-small, runs locally, free) for semantic search and related moments."""
    with engine.connect() as db:
        speech = db.execute(
            text("SELECT start_s, end_s, coalesce(translation, text) FROM transcript_segments"
                 " WHERE video_id = :id ORDER BY start_s"), {"id": ctx.id}
        ).all()
        frames = db.execute(
            text("SELECT t_s, ocr_text, concat_ws(' ', note, description), elements FROM frames"
                 " WHERE video_id = :id ORDER BY t_s"), {"id": ctx.id}
        ).all()
        summary = db.execute(text("SELECT summary FROM videos WHERE id = :id"), {"id": ctx.id}).scalar()
    chunks = build_chunks([tuple(r) for r in speech], [tuple(r) for r in frames], summary)
    # Small batches keep memory low (the default of 256 long texts needs well over 1 GB).
    vectors = list(embeddings.model().embed([c["text"] for c in chunks], batch_size=16)) if chunks else []
    with engine.begin() as db:
        db.execute(text("DELETE FROM chunks WHERE video_id = :id AND source_type <> 'note'"), {"id": ctx.id})
        if chunks:
            db.execute(
                text(
                    "INSERT INTO chunks (video_id, source_type, start_s, end_s, text, embedding)"
                    " VALUES (:id, :type, :start, :end, :text, CAST(:vec AS vector))"
                ),
                [
                    {"id": ctx.id, **c, "vec": embeddings.to_vector(v)}
                    for c, v in zip(chunks, vectors)
                ],
            )
    log.info("embeddings: %d chunks", len(chunks))


# ---- Refresh: add what a newer analysis finds, keep the rest -------------------

GAP_PAD_S = 2.0             # a new line must be at least this far from every old line
SAME_TEXT_WITHIN_S = 60.0   # ... and its words not said in an old line this close
BROKEN_TIMES = 3            # this many new lines at one instant: Gemini lost the timing there
SLIDE_NEAR_S = 3.0          # a slide with text within this of an old one is the same slide


def _words(text_: str) -> str:
    return " ".join(re.findall(r"\w+", text_.lower()))


def new_lines(old: list[tuple[float, float, str]], rows: list[dict]) -> list[dict]:
    """The rows of a fresh transcript that fill a gap in the old one (a verse Gemini refused
    before, say). A second transcription splits and times lines a little differently, so a
    line only counts as new when it is clear of every old line, its words weren't said nearby,
    and its timing isn't broken."""
    at_once: dict[float, int] = {}
    for r in rows:
        at_once[round(r["start"], 1)] = at_once.get(round(r["start"], 1), 0) + 1
    out = []
    for r in rows:
        if at_once[round(r["start"], 1)] >= BROKEN_TIMES and r["end"] - r["start"] < 0.5:
            continue
        if any(a < r["end"] + GAP_PAD_S and b > r["start"] - GAP_PAD_S for a, b, _ in old):
            continue
        words = _words(r.get("text", ""))
        if words and any(abs(a - r["start"]) <= SAME_TEXT_WITHIN_S and words in _words(t) for a, _, t in old):
            continue
        out.append(r)
    return out


def new_slides(old_text_times: list[float], rows: list[dict]) -> list[dict]:
    """The frames of a fresh analysis with text on screen where the old one had none nearby.
    Only their text is added (no key visuals: the old ones stay)."""
    out = []
    for r in rows:
        if r["has_text"] and not any(abs(r["t"] - t) <= SLIDE_NEAR_S for t in old_text_times):
            out.append({**r, "subject": None, "kind": None})
    return out


def merge_new(ctx: Context) -> None:
    """End of a refresh: adds the new transcript lines and slides, and their translations, in one
    transaction, so a viewer never sees a half-updated video or a translation out of step.
    Old lines, slides, translations and corrections are kept as they are."""
    with engine.connect() as db:
        old = db.execute(text("SELECT id, start_s, end_s, text FROM transcript_segments WHERE video_id = :id"
                              " ORDER BY start_s, id"), {"id": ctx.id}).all()
        old_text_t = db.execute(text("SELECT t_s FROM frames WHERE video_id = :id AND has_text"),
                                {"id": ctx.id}).scalars().all()
    spans = [(o.start_s, o.end_s, o.text or "") for o in old]
    seg_rows = new_lines(spans, ctx.new_segments)
    frame_rows = new_slides(old_text_t, ctx.new_frames)
    # What is still refused, unless the old analysis had it.
    refused_speech = [r for r in ctx.refused.get("transcript", [])
                      if new_lines(spans, [{"start": r["start_s"], "end": r["end_s"]}])]
    refused_slides = [r for r in ctx.refused.get("frames", [])
                      if not any(abs(r["start_s"] - t) <= SLIDE_NEAR_S for t in old_text_t)]

    translated = translate.translate_new_lines(ctx.id, seg_rows, frame_rows, ctx.usage)  # Gemini, before locking
    save_screenshots(ctx, frame_rows)
    with engine.begin() as db:
        seg_ids = [db.execute(text("INSERT INTO transcript_segments (video_id, start_s, end_s, text, language,"
                                   " translation, sung) VALUES (:id, :start, :end, :text, :language,"
                                   " :translation, :sung) RETURNING id"), r).scalar_one() for r in seg_rows]
        frame_ids = insert_frames(frame_rows, db)
        order = db.execute(text("SELECT id FROM transcript_segments WHERE video_id = :id ORDER BY start_s, id"),
                           {"id": ctx.id}).scalars().all()
        changed = translate.apply_new_lines(db, ctx.id, translated, [o.id for o in old], seg_ids, order, frame_ids)
        if seg_ids and changed:  # the dubs speak the new lines too: made again (the old one plays meanwhile)
            db.execute(text("UPDATE video_dubs SET status = 'queued', parts_done = 0, updated_at = now()"
                            " WHERE video_id = :id AND status = 'done' AND lang = ANY(:langs)"),
                       {"id": ctx.id, "langs": changed})
    refusals.replace(ctx.id, "transcript", refused_speech)
    refusals.replace(ctx.id, "frames", refused_slides)
    for lang, t in translated.items():
        refusals.add(ctx.id, "translation", t["refused"], lang)
    log.info("refresh: %d new lines, %d new slides, translations updated: %s",
             len(seg_ids), len(frame_ids), ", ".join(changed) or "none")


# Keyframes after the transcript: its languages choose the scripts the frames are read in.
STEPS = [download, probe, thumbnail, extract_audio, transcribe, extract_keyframes,
         analyze_frames, identify_music, summarize_and_tag, embed]
# A refresh keeps the summary, tags, music and key visuals; it adds new lines and slides.
REFRESH_STEPS = [download, probe, extract_audio, transcribe, extract_keyframes, analyze_frames, merge_new, embed]


def retranslate(ctx: Context) -> None:
    """After a reprocess: the translations the video had are made again, reusing each line that
    didn't change (Gemini only gets new or changed text). A language a member asked for while
    the video was being reprocessed is left to that request."""
    for saved in ctx.saved_translations:
        with engine.begin() as db:
            claimed = db.execute(
                text("INSERT INTO video_translations (video_id, lang, lang_name, requested_by)"
                     " VALUES (:id, :lang, :name, :by) ON CONFLICT (video_id, lang) DO NOTHING RETURNING lang"),
                {"id": ctx.id, "lang": saved["lang"], "name": saved["lang_name"], "by": saved["requested_by"]},
            ).first()
        if claimed:
            translate.run(ctx.id, saved["lang"], saved["memory"])


def process_video(video_id) -> None:
    with engine.connect() as db:
        video = db.execute(text("SELECT * FROM videos WHERE id = :id"), {"id": video_id}).mappings().one()
    ctx = Context(dict(video))
    ctx.work.mkdir(parents=True, exist_ok=True)
    if video["status"] != "ready":  # an already watchable video stays visible while re-analysed
        _set(ctx.id, status="processing", error=None)
    try:
        for step in STEPS:
            log.info("video %s: %s", ctx.id, step.__name__)
            step(ctx)
        now = _now()
        _set(ctx.id, status="ready", processed_at=now, analyzed_at=now, analysis_version=ANALYSIS_VERSION)
        log.info("video %s done: %s", ctx.id, ctx.usage)
        retranslate(ctx)
    finally:
        shutil.rmtree(ctx.work, ignore_errors=True)  # never keep the full video on disk


def refresh_video(video_id) -> None:
    """Job kind "refresh": a video analysed with an older version, watched again. Analysed anew
    in the background, but only what is new (lines and slides the old analysis missed) is
    added; what members see meanwhile stays as it was."""
    with engine.connect() as db:
        video = db.execute(text("SELECT * FROM videos WHERE id = :id"), {"id": video_id}).mappings().one()
    if video["analysis_version"] >= ANALYSIS_VERSION:
        return
    ctx = Context(dict(video))
    ctx.merge = True
    ctx.work.mkdir(parents=True, exist_ok=True)
    try:
        for step in REFRESH_STEPS:
            log.info("video %s: refresh %s", ctx.id, step.__name__)
            step(ctx)
        _set(ctx.id, analyzed_at=_now(), analysis_version=ANALYSIS_VERSION)
        log.info("video %s refreshed: %s", ctx.id, ctx.usage)
    finally:
        shutil.rmtree(ctx.work, ignore_errors=True)


def retag_video(video_id) -> None:
    """Job kind "retag": only the summary, tags and embeddings again, from the transcript and
    screenshots already stored. No download, no audio or frame analysis: seconds and a fraction
    of a cent per video. For a changed tagging prompt (a new tag kind, say)."""
    with engine.connect() as db:
        video = db.execute(text("SELECT * FROM videos WHERE id = :id"), {"id": video_id}).mappings().one()
    ctx = Context(dict(video))
    log.info("video %s: retag", ctx.id)
    summarize_and_tag(ctx)
    embed(ctx)
    log.info("video %s retagged: %s", ctx.id, ctx.usage)


def describe_added(video_id) -> None:
    """Job kind "describe": screenshots members added (not described yet) get the same Gemini
    description as the analysis's own frames, a fraction of a cent each; then the embeddings
    again, so search by meaning finds them."""
    with engine.connect() as db:
        rows = db.execute(
            text("SELECT id, t_s, screenshot_path FROM frames WHERE video_id = :id AND source = 'member'"
                 " AND elements_at IS NULL ORDER BY t_s"), {"id": str(video_id)}
        ).all()
        video = db.execute(text("SELECT * FROM videos WHERE id = :id"), {"id": video_id}).mappings().one()
    ctx = Context(dict(video))
    shots = [(r.id, Keyframe(r.t_s, Path(settings.media_dir) / r.screenshot_path)) for r in rows]
    shots = [(i, kf) for i, kf in shots if kf.path.exists()]
    by_path = {kf.path: i for i, kf in shots}
    for b in range(0, len(shots), FRAMES_PER_CALL):
        for kf, f in _describe_frames([kf for _, kf in shots[b:b + FRAMES_PER_CALL]], ctx.usage):
            ocr = (f.get("ocr_text") or "").strip()
            subject, kind = clean_subject(f.get("subject"), f.get("subject_kind"))
            with engine.begin() as db:
                db.execute(
                    text("UPDATE frames SET has_text = :has_text, ocr_text = :ocr, description = :desc,"
                         " subject = :subject, subject_kind = :kind, elements = :elements, elements_at = now()"
                         " WHERE id = :fid"),
                    {"fid": by_path[kf.path], "has_text": bool(f.get("has_text")) and bool(ocr),
                     "ocr": ocr or None, "desc": (f.get("description") or "").strip() or None,
                     "subject": subject, "kind": kind, "elements": clean_elements(f.get("elements"))},
                )
    embed(ctx)
    log.info("video %s: %d added screenshots described: %s", ctx.id, len(shots), ctx.usage)


ELEMENTS_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "frames": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"frame": {"type": "INTEGER"}, "elements": {"type": "ARRAY", "items": {"type": "STRING"}}},
                "required": ["frame", "elements"],
            },
        }
    },
    "required": ["frames"],
}
SAME_FRAME_S = 0.05  # keyframe times are exact: the same video gives the same frames


def rescan_elements(video_id) -> None:
    """Job kind "elements": the visible elements for a video analysed before they were listed.
    Takes the same keyframes again (download, nothing else of the analysis; the exact moment for
    a frame an older analysis picked differently) and asks only for the elements, so
    descriptions, translations and corrections stay as they are."""
    with engine.connect() as db:
        video = db.execute(text("SELECT * FROM videos WHERE id = :id"), {"id": video_id}).mappings().one()
        stored = db.execute(
            text("SELECT id, t_s FROM frames WHERE video_id = :id AND source = 'ai' AND elements_at IS NULL"),
            {"id": str(video_id)},
        ).all()
    if not stored:
        return
    ctx = Context(dict(video))
    ctx.work.mkdir(parents=True, exist_ok=True)
    try:
        download(ctx)
        probe(ctx)
        extract_keyframes(ctx)
        pairs = []
        for row in stored:
            kf = min(ctx.keyframes, key=lambda k: abs(k.t_s - row.t_s), default=None)
            if not kf or abs(kf.t_s - row.t_s) > SAME_FRAME_S:
                # Picked by an older analysis (other settings, or added by a refresh): that moment.
                path = ctx.work / f"at-{row.id}.jpg"
                _ffmpeg("-v", "error", "-ss", f"{row.t_s:.3f}", "-i", str(ctx.video_path), "-frames:v", "1",
                        "-vf", f"scale='min({FRAME_SAVE_WIDTH},iw)':-2", "-q:v", "3", str(path))
                kf = Keyframe(row.t_s, path) if path.exists() else None
            if kf:
                pairs.append((row.id, kf))
        found = 0
        for b in range(0, len(pairs), FRAMES_PER_CALL):
            batch = pairs[b:b + FRAMES_PER_CALL]
            parts: list[dict | str] = ["These are numbered stills from one video. For every frame:\n\n" + ELEMENTS_RULE]
            for i, (_, kf) in enumerate(batch, 1):
                parts.append(f"Frame {i}:")
                parts.append(gemini.inline(_jpeg_for_gemini(kf.path), "image/jpeg"))
            try:
                result = gemini.generate_json(parts, ELEMENTS_SCHEMA, ctx.usage, "elements", media_resolution="MEDIUM")
            except gemini.GeminiRefused as exc:
                log.warning("elements: batch at %s refused (%s); skipped", mmss(batch[0][1].t_s), exc)
                continue
            got = {f.get("frame"): clean_elements(f.get("elements")) for f in result.get("frames", [])}
            with engine.begin() as db:
                for i, (fid, _) in enumerate(batch, 1):
                    if i in got:
                        found += bool(got[i])
                        db.execute(text("UPDATE frames SET elements = :e, elements_at = now() WHERE id = :fid"),
                                   {"e": got[i], "fid": fid})
        embed(ctx)
        log.info("video %s: %d frames looked at, %d with notable elements: %s",
                 ctx.id, len(pairs), found, ctx.usage)
    finally:
        shutil.rmtree(ctx.work, ignore_errors=True)


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)
