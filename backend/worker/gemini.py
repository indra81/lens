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

# Gemini 3.5 Flash-Lite list prices per million tokens (USD), for the cost estimate in the logs.
PRICE_IN = 0.30
PRICE_IN_AUDIO = 0.30
PRICE_OUT = 2.50


class GeminiError(RuntimeError):
    pass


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
    by_step: dict[str, int] = field(default_factory=dict)

    def add(self, meta: dict, step: str) -> None:
        self.calls += 1
        prompt = meta.get("promptTokenCount", 0)
        out = meta.get("candidatesTokenCount", 0) + meta.get("thoughtsTokenCount", 0)
        audio = sum(d.get("tokenCount", 0) for d in meta.get("promptTokensDetails", []) if d.get("modality") == "AUDIO")
        self.prompt += prompt
        self.audio += audio
        self.output += out
        self.by_step[step] = self.by_step.get(step, 0) + prompt + out

    @property
    def cost_usd(self) -> float:
        return ((self.prompt - self.audio) * PRICE_IN + self.audio * PRICE_IN_AUDIO + self.output * PRICE_OUT) / 1e6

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
            "thinkingConfig": {"thinkingLevel": "minimal"},
        },
    }
    if media_resolution:  # LOW / MEDIUM / HIGH: fewer tokens per image
        body["generationConfig"]["mediaResolution"] = f"MEDIA_RESOLUTION_{media_resolution}"
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}

    url = API.format(model=settings.gemini_model)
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
            log.warning("Gemini %s (attempt %d), retrying", r.status_code, attempt)
            _wait(attempt, r)
            continue
        if r.status_code != 200:
            raise GeminiError(f"Gemini {r.status_code}: {_message(r)}")

        data = r.json()
        usage.add(data.get("usageMetadata", {}), step)
        candidates = data.get("candidates") or []
        if not candidates:
            reason = data.get("promptFeedback", {}).get("blockReason", "no answer")
            raise GeminiRefused(f"Gemini returned nothing ({reason})")
        cand = candidates[0]
        if cand.get("finishReason") in GeminiRefused.REASONS:
            raise GeminiRefused(f"Gemini declined ({cand['finishReason']})")
        text_ = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
        try:
            return json.loads(text_)
        except json.JSONDecodeError as exc:
            finish = cand.get("finishReason")
            if attempt < MAX_ATTEMPTS and finish != "MAX_TOKENS":
                log.warning("Gemini sent invalid JSON (%s), retrying", finish)
                continue
            raise GeminiError(f"Gemini answer was not valid JSON (finish reason {finish})") from exc
    raise GeminiError("Gemini failed after retries")


def _wait(attempt: int, r: httpx.Response | None) -> None:
    delay = min(120.0, 5.0 * 2 ** (attempt - 1))
    if r is not None:
        # Rate limits say how long to wait: details[].retryDelay = "17s"
        try:
            for d in r.json().get("error", {}).get("details", []):
                if d.get("retryDelay"):
                    delay = max(delay, float(d["retryDelay"].rstrip("s")) + 1)
        except (ValueError, AttributeError):
            pass
    time.sleep(delay)


def _message(r: httpx.Response) -> str:
    try:
        return r.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return r.text[:300]
