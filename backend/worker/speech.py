"""Google Cloud Speech-to-Text (Chirp 3) for the bits of speech Gemini refuses to transcribe.

Gemini's recitation check refuses a quoted Bible verse or a well-known speech word for word; the
transcript then had a gap. Speech-to-Text has no such check, so the worker sends it just those
short stretches (under a minute each) and fills the gap with its words. It uses the drive service
account (Speech-to-Text API enabled in its Google Cloud project); about $0.016 a minute, and
under Google Cloud's terms the audio is not used to train models.
"""

import base64
import json
import logging
import time
from functools import lru_cache
from pathlib import Path

import httpx

from app import drive
from app.config import settings

log = logging.getLogger("worker.speech")

SCOPE = "https://www.googleapis.com/auth/cloud-platform"
MAX_SECONDS = 60          # the synchronous recognize call takes up to a minute of audio
MAX_ATTEMPTS = 4
LANGUAGES = {"cmn": "zh", "yue": "zh", "nb": "no"}  # Google's codes where ours differ


class SpeechError(RuntimeError):
    pass


def enabled() -> bool:
    return settings.speech_fallback == "google" and drive.uses_service_account()


@lru_cache(maxsize=1)
def _project() -> str:
    with open(settings.google_service_account_file) as f:
        return json.load(f)["project_id"]


def seconds(value) -> float | None:
    """'1.200s' (a protobuf Duration in JSON) as 1.2."""
    if value is None:
        return None
    try:
        return float(str(value).rstrip("s"))
    except ValueError:
        return None


def language(code: str | None) -> str | None:
    """en-US -> en, cmn-Hans-CN -> zh."""
    if not code:
        return None
    base = code.lower().split("-")[0]
    return LANGUAGES.get(base, base)[:8]


LINE_MAX_S = 10.0  # a long result is cut into lines at sentence ends, or after this long


def _lines_from_words(words_text: str, words: list[dict]) -> list[tuple[float, float, str]] | None:
    """Lines cut at sentence ends (or every LINE_MAX_S), timed by the words. None when the
    punctuated transcript doesn't line up word for word with the timed words."""
    tokens = words_text.split()
    if not words or len(tokens) != len(words):
        return None
    out, line, start = [], [], None
    for tok, w in zip(tokens, words):
        ws, we = seconds(w.get("startOffset")), seconds(w.get("endOffset"))
        if ws is None or we is None:
            return None
        start = ws if start is None else start
        line.append(tok)
        if tok[-1] in ".?!" or we - start >= LINE_MAX_S:
            out.append((start, we, " ".join(line)))
            line, start = [], None
    if line:
        out.append((start, seconds(words[-1].get("endOffset")), " ".join(line)))
    return out


def segments(response: dict) -> list[dict]:
    """The recognize response as transcript lines: start and end (seconds into the clip), text,
    language. Lines are cut at sentence ends and timed by the words (Chirp 3 gives word times but
    no result end); without word times a result is one line."""
    out: list[dict] = []
    end_before = 0.0
    for r in response.get("results", []):
        alt = (r.get("alternatives") or [{}])[0]
        words_text = (alt.get("transcript") or "").strip()
        if not words_text:  # silence: the next line starts after it
            end_before = seconds(r.get("resultEndOffset")) or end_before
            continue
        lang = language(r.get("languageCode"))
        timed = _lines_from_words(words_text, alt.get("words") or [])
        if timed is None:
            words = alt.get("words") or []
            start = seconds((words[0] if words else {}).get("startOffset"))
            end = seconds((words[-1] if words else {}).get("endOffset")) or seconds(r.get("resultEndOffset"))
            start = start if start is not None else end_before
            timed = [(start, end if end is not None and end > start else start + 2, words_text)]
        for start, end, line in timed:
            out.append({"start": start, "end": max(end, start + 0.5), "text": line, "language": lang})
            end_before = end
    return out


def transcribe_clip(path: Path) -> list[dict]:
    """Transcript lines of a short audio clip (Ogg/Opus, under a minute). Raises SpeechError when
    Speech-to-Text can't be used (API not enabled, no service account) or keeps failing."""
    loc = settings.speech_location
    url = (f"https://{loc}-speech.googleapis.com/v2/projects/{_project()}/locations/{loc}"
           "/recognizers/_:recognize")
    body = {
        "config": {
            "autoDecodingConfig": {},
            "languageCodes": ["auto"],
            "model": "chirp_3",
            "features": {"enableWordTimeOffsets": True, "enableAutomaticPunctuation": True},
        },
        "content": base64.b64encode(path.read_bytes()).decode(),
    }
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            r = httpx.post(url, json=body, timeout=120,
                           headers={"Authorization": f"Bearer {drive._access_token(SCOPE)}"})
        except httpx.TransportError as exc:
            if attempt == MAX_ATTEMPTS:
                raise SpeechError(f"Speech-to-Text unreachable: {exc}") from exc
            continue
        if r.status_code in (429, 500, 502, 503, 504) and attempt < MAX_ATTEMPTS:
            time.sleep(15 * attempt if r.status_code == 429 else 2 ** attempt)
            continue
        if not r.is_success:
            try:
                message = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = r.text
            raise SpeechError(f"Speech-to-Text {r.status_code}: {message[:300]}")
        return segments(r.json())
    raise SpeechError("Speech-to-Text failed after retries")
