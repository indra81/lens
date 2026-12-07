"""The voices that speak a dub (see worker/dub.py): Google Cloud Text-to-Speech or local Piper.

Both give 16-bit mono PCM through the same small interface: `speak(words, speed)` (speed 1 is
normal, 1.2 is 20% faster), `sample_rate`, `name` (stored with the dub) and `parallel` (how many
lines may be spoken at once).

Google (DUB_ENGINE=google, the default): natural Chirp 3 HD voices, through the drive service
account (Text-to-Speech API enabled in its Google Cloud project). Paid per character after a free
monthly allowance; under Google Cloud's terms the text is not used to train models. Piper: free
and local, but robotic; used when Google is off, fails or has no voice for the language.
"""

import base64
import io
import logging
import threading
import time
import wave

import httpx

from app import drive
from app.config import settings

log = logging.getLogger("worker.voices")

TTS_API = "https://texttospeech.googleapis.com/v1"
TTS_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
GOOGLE_RATE = 24000
GOOGLE_PARALLEL = 6       # lines spoken at once
# Google allows 200 Chirp 3 HD requests a minute per project; six at once would go past that.
REQUESTS_PER_MINUTE = 180
MAX_ATTEMPTS = 5
QUOTA_WAIT_S = 15         # after a 429, wait this times the attempt: 15, 30, 45, 60 s

# The region a language's voice comes from when Google has several.
REGIONS = {
    "en": "en-US", "es": "es-ES", "pt": "pt-BR", "fr": "fr-FR", "nl": "nl-NL", "de": "de-DE",
    "zh": "cmn-CN", "ar": "ar-XA", "sr": "sr-RS", "sw": "sw-KE", "no": "nb-NO",
}
# Voice families, best first. Chirp 3 HD names end in a star name (Charon, Aoede...).
FAMILIES = ("Chirp3-HD", "Neural2", "Wavenet")


class GoogleTTSError(RuntimeError):
    pass


# ---- Piper ---------------------------------------------------------------------

class PiperSpeaker:
    parallel = 1

    def __init__(self, voice, name: str):
        self._voice = voice
        self.name = name
        self.sample_rate = voice.config.sample_rate
        self._base = voice.config.length_scale or 1.0

    def speak(self, words: str, speed: float = 1.0) -> bytes:
        from piper_tts import SynthesisConfig

        config = SynthesisConfig(length_scale=self._base / speed) if speed != 1.0 else None
        return b"".join(chunk.audio_int16_bytes for chunk in self._voice.synthesize(words, config))


# ---- Google --------------------------------------------------------------------

_voices: dict[str, list[dict]] = {}
_voices_lock = threading.Lock()


def _headers() -> dict[str, str]:
    if not drive.uses_service_account():
        raise GoogleTTSError("No Google service account (GOOGLE_SERVICE_ACCOUNT_FILE)")
    return {"Authorization": f"Bearer {drive._access_token(TTS_SCOPE)}"}


_pace_lock = threading.Lock()
_next_request = 0.0


def _wait_turn() -> None:
    """Spaces requests out so the project stays under REQUESTS_PER_MINUTE, across threads."""
    global _next_request
    with _pace_lock:
        now = time.monotonic()
        at = max(now, _next_request)
        _next_request = at + 60 / REQUESTS_PER_MINUTE
    if at > now:
        time.sleep(at - now)


def _post_or_get(method: str, url: str, **kw) -> dict:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        _wait_turn()
        try:
            r = httpx.request(method, url, headers=_headers(), timeout=60, **kw)
        except httpx.TransportError as exc:
            if attempt == MAX_ATTEMPTS:
                raise GoogleTTSError(f"Text-to-Speech unreachable: {exc}") from exc
            continue
        if r.status_code in (429, 500, 502, 503, 504) and attempt < MAX_ATTEMPTS:
            # The quota is per minute, so a 429 needs a long wait; other errors a short one.
            time.sleep(QUOTA_WAIT_S * attempt if r.status_code == 429 else 2 ** attempt)
            continue
        if not r.is_success:
            try:
                message = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = r.text
            raise GoogleTTSError(f"Text-to-Speech {r.status_code}: {message[:300]}")
        return r.json()
    raise GoogleTTSError("Text-to-Speech failed after retries")


def pick_voice(voices: list[dict], lang: str, preferred: str) -> tuple[str, str] | None:
    """(language code, voice name) for a language ("nl"), from Google's voice list: the best
    family, the usual region, and the preferred voice (a star name like "Charon") if it has it."""
    region = REGIONS.get(lang)
    candidates = []
    for v in voices:
        for code in v.get("languageCodes", []):
            if code.split("-")[0].lower() == lang or code == region:
                candidates.append((code, v["name"]))
    if not candidates:
        return None

    def rank(c: tuple[str, str]) -> tuple:
        code, name = c
        family = next((i for i, f in enumerate(FAMILIES) if f"-{f}-" in name), len(FAMILIES))
        return (family, code != region, not name.endswith(f"-{preferred}"), name)

    return min(candidates, key=rank)


def _all_voices() -> list[dict]:
    with _voices_lock:
        if "all" not in _voices:
            _voices["all"] = _post_or_get("GET", f"{TTS_API}/voices").get("voices", [])
        return _voices["all"]


def pcm_from_wav(data: bytes) -> bytes:
    """The samples of a WAV file (Google's LINEAR16 answer has a WAV header)."""
    with wave.open(io.BytesIO(data)) as w:
        return w.readframes(w.getnframes())


class GoogleSpeaker:
    parallel = GOOGLE_PARALLEL
    sample_rate = GOOGLE_RATE

    def __init__(self, language_code: str, voice: str):
        self.language_code = language_code
        self.voice = voice
        self.name = f"google:{voice}"
        self.characters = 0  # billed characters, for the log
        self._lock = threading.Lock()
        self._rate_ok = True  # a voice that refuses a speaking rate is asked without one

    def speak(self, words: str, speed: float = 1.0) -> bytes:
        body = {
            "input": {"text": words},
            "voice": {"languageCode": self.language_code, "name": self.voice},
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": GOOGLE_RATE},
        }
        if speed != 1.0 and self._rate_ok:
            body["audioConfig"]["speakingRate"] = round(speed, 3)
        try:
            data = _post_or_get("POST", f"{TTS_API}/text:synthesize", json=body)
        except GoogleTTSError as exc:
            if "speakingRate" not in body["audioConfig"] or " 400:" not in str(exc):
                raise
            log.warning("%s refuses a speaking rate, speaking at normal speed: %s", self.voice, exc)
            self._rate_ok = False
            return self.speak(words, 1.0)
        with self._lock:
            self.characters += len(words)
        return pcm_from_wav(base64.b64decode(data["audioContent"]))


def google_speaker(lang: str) -> GoogleSpeaker | None:
    """A Google voice for the language, or None when Google has none. Raises GoogleTTSError when
    Google can't be used (API off, no service account)."""
    choice = pick_voice(_all_voices(), lang, settings.dub_google_voice)
    return GoogleSpeaker(*choice) if choice else None
