"""Small Gemini REST client: JSON answers with a schema, retries, token counting.

The API key goes in the x-goog-api-key header, never in the URL (so it can't end up in logs).
"""

import base64
import json
import logging
import time
from dataclasses import dataclass, field

import httpx

from app.config import settings

log = logging.getLogger("worker.gemini")

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 6
MAX_WAIT = 300.0  # seconds; caps the retryDelay Gemini asks for

# List prices per million tokens (USD): (input, output), for the cost estimates. Audio input costs
# the same as text on these models. Unknown models are counted at Flash prices.
PRICES = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.5-flash": (1.50, 9.00),
}


class GeminiError(RuntimeError):
    pass


class GeminiOutOfCredits(GeminiError):
    """The Gemini project ran out of prepaid credits (HTTP 402). Not the video's fault:
    the worker pauses until credits are added instead of failing every video in the queue."""


class GeminiRefused(GeminiError):
    """Gemini declined to answer (copyrighted text such as lyrics, or a safety filter).
    Asking the same thing again won't help, so the caller decides what to skip."""

    REASONS = {"RECITATION", "SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "IMAGE_SAFETY"}


@dataclass
class Usage:
    """Tokens used while processing one video."""

    prompt: int = 0
    audio: int = 0
    output: int = 0
    calls: int = 0
    cost_usd: float = 0.0
    by_step: dict[str, int] = field(default_factory=dict)

    def add(self, meta: dict, step: str, model: str | None = None) -> None:
        self.calls += 1
        prompt = meta.get("promptTokenCount", 0)
        out = meta.get("candidatesTokenCount", 0) + meta.get("thoughtsTokenCount", 0)
        audio = sum(d.get("tokenCount", 0) for d in meta.get("promptTokensDetails", []) if d.get("modality") == "AUDIO")
        self.prompt += prompt
        self.audio += audio
        self.output += out
        price_in, price_out = PRICES.get(model or settings.gemini_model, PRICES["gemini-3.5-flash"])
        self.cost_usd += (prompt * price_in + out * price_out) / 1e6
        self.by_step[step] = self.by_step.get(step, 0) + prompt + out

    def __str__(self) -> str:
        return (
            f"{self.calls} Gemini calls, {self.prompt:,} tokens in ({self.audio:,} audio), "
            f"{self.output:,} out, about ${self.cost_usd:.4f}"
            f" ({', '.join(f'{k} {v:,}' for k, v in self.by_step.items())})"
        )


def is_configured() -> bool:
    return bool(settings.gemini_api_key)


def inline(data: bytes, mime_type: str) -> dict:
    return {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(data).decode()}}


def generate_json(
    parts: list[dict | str],
    schema: dict,
    usage: Usage,
    step: str,
    system: str | None = None,
    max_output_tokens: int = 8192,
    media_resolution: str | None = None,
    thinking: str = "minimal",
    model: str | None = None,
) -> dict:
    """Sends one request and returns the parsed JSON answer (shaped by `schema`)."""
    if not is_configured():
        raise GeminiError("GEMINI_API_KEY is not set in .env")
    body: dict = {
        "contents": [{"role": "user", "parts": [{"text": p} if isinstance(p, str) else p for p in parts]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": schema,
            "temperature": 0.2,
            "maxOutputTokens": max_output_tokens,
            # Transcribing and describing need no reasoning; thinking tokens are billed as output.
            "thinkingConfig": {"thinkingLevel": thinking},
        },
    }
    if media_resolution:  # LOW / MEDIUM / HIGH: fewer tokens per image
        body["generationConfig"]["mediaResolution"] = f"MEDIA_RESOLUTION_{media_resolution}"
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}

    url = API.format(model=model or settings.gemini_model)
    headers = {"x-goog-api-key": settings.gemini_api_key}
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            r = httpx.post(url, json=body, headers=headers, timeout=300)
        except httpx.TransportError as exc:
            if attempt == MAX_ATTEMPTS:
                raise GeminiError(f"Gemini unreachable: {exc}") from exc
            _wait(attempt, None)
            continue
        if r.status_code in RETRY_STATUS and attempt < MAX_ATTEMPTS:
            # The message says which limit was hit (per minute or per day, requests or tokens).
            log.warning("Gemini %s (attempt %d), retrying: %s", r.status_code, attempt, _message(r)[:300])
            _wait(attempt, r)
            continue
        if r.status_code == 402:
            raise GeminiOutOfCredits(f"Gemini 402: {_message(r)}")
        if r.status_code != 200:
            raise GeminiError(f"Gemini {r.status_code}: {_message(r)}")

        data = r.json()
        usage.add(data.get("usageMetadata", {}), step, model or settings.gemini_model)
        candidates = data.get("candidates") or []
        if not candidates:
            reason = data.get("promptFeedback", {}).get("blockReason", "no answer")
            raise GeminiRefused(f"Gemini returned nothing ({reason})")
        cand = candidates[0]
        if cand.get("finishReason") in GeminiRefused.REASONS:
            raise GeminiRefused(f"Gemini declined ({cand['finishReason']})")
        text_ = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
        try:
            return _strip_nul(json.loads(text_))
        except json.JSONDecodeError as exc:
            finish = cand.get("finishReason")
            if attempt < MAX_ATTEMPTS and finish != "MAX_TOKENS":
                log.warning("Gemini sent invalid JSON (%s), retrying", finish)
                continue
            raise GeminiError(f"Gemini answer was not valid JSON (finish reason {finish})") from exc
    raise GeminiError("Gemini failed after retries")


def _strip_nul(value):
    """Gemini sometimes puts NUL characters (\\u0000) in OCR text; PostgreSQL text can't store them."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_strip_nul(v) for v in value]
    if isinstance(value, dict):
        return {k: _strip_nul(v) for k, v in value.items()}
    return value


def _wait(attempt: int, r: httpx.Response | None) -> float:
    delay = min(120.0, 5.0 * 2 ** (attempt - 1))
    if r is not None:
        # Rate limits say how long to wait: details[].retryDelay = "17s"
        try:
            for d in r.json().get("error", {}).get("details", []):
                if d.get("retryDelay"):
                    delay = max(delay, float(d["retryDelay"].rstrip("s")) + 1)
        except (ValueError, AttributeError, TypeError):
            pass
    # Never trust the server's delay blindly: one 429 once put the worker to sleep for hours.
    # Waiting at most MAX_WAIT and asking again is harmless; a still-exhausted quota just
    # answers 429 again, and after MAX_ATTEMPTS the job fails and the queue retries it later.
    if delay > MAX_WAIT:
        log.warning("Gemini asked to wait %.0fs; waiting %.0fs and trying again", delay, MAX_WAIT)
        delay = MAX_WAIT
    time.sleep(delay)
    return delay


def _message(r: httpx.Response) -> str:
    try:
        error = r.json()["error"]
    except (ValueError, KeyError, TypeError):
        return r.text[:300]
    # A 429 names the exhausted quota, e.g. GenerateContentInputTokensPerModelPerDay-PaidTier1.
    quotas = [
        f"{v.get('quotaId')} (limit {v.get('quotaValue')})"
        for d in error.get("details", [])
        for v in d.get("violations", [])
        if v.get("quotaId")
    ]
    message = error.get("message", "").split(" For more information")[0]
    return f"{message} [{', '.join(quotas)}]" if quotas else message
