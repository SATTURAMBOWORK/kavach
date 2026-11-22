"""Speech-to-text over any OpenAI-compatible `/audio/transcriptions` API (Groq Whisper by default,
which is free on the same key as the LLM)."""

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core import telemetry
from app.core.llm import _RETRY_STATUS, MAX_RETRY_WAIT, _retry_after

logger = logging.getLogger(__name__)

# Whisper reports the language by name. It sometimes writes Hindi speech in Urdu script; Kavach
# then transcribes again with Hindi forced, so the text comes out in Devanagari.
_RETRY_AS_HINDI = {"urdu", "ur"}
_LANG_CODES = {"english": "en", "en": "en", "hindi": "hi", "hi": "hi"}


class STTError(Exception):
    """Transcription failed."""


@dataclass
class Transcript:
    text: str
    language: str | None  # "en", "hi", or None if Whisper heard something else
    duration_s: float | None


class Transcriber(Protocol):
    async def transcribe(
        self, data: bytes, filename: str, language: str | None = None
    ) -> Transcript: ...


class WhisperTranscriber:
    def __init__(
        self,
        http: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        model: str = "whisper-large-v3",
        timeout: float = 60.0,
        attempts: int = 3,
    ) -> None:
        self._http = http
        self._url = base_url.rstrip("/") + "/audio/transcriptions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._model = model
        self._timeout = timeout
        self._attempts = attempts

    async def transcribe(
        self, data: bytes, filename: str, language: str | None = None
    ) -> Transcript:
        async with telemetry.span("speech_to_text"):
            body = await self._request(data, filename, language)
        detected = str(body.get("language") or "").lower()
        if language is None and detected in _RETRY_AS_HINDI:
            logger.info("transcript came back in Urdu script; retrying as Hindi")
            async with telemetry.span("speech_to_text (as Hindi)"):
                body = await self._request(data, filename, "hi")
            detected = "hindi"
        return Transcript(
            text=str(body.get("text") or "").strip(),
            language=_LANG_CODES.get(detected),
            duration_s=body.get("duration"),
        )

    async def _request(self, data: bytes, filename: str, language: str | None) -> dict:
        form = {"model": self._model, "response_format": "verbose_json", "temperature": "0"}
        if language:
            form["language"] = language
        last: Exception | None = None
        for attempt in range(self._attempts):
            delay = 0.5 * 2**attempt
            try:
                resp = await self._http.post(
                    self._url,
                    headers=self._headers,
                    data=form,
                    files={"file": (filename, data)},
                    timeout=self._timeout,
                )
                if resp.status_code in _RETRY_STATUS:
                    last = STTError(f"speech-to-text API returned {resp.status_code}")
                    delay = max(delay, _retry_after(resp))
                elif resp.status_code != 200:
                    raise STTError(
                        f"speech-to-text API returned {resp.status_code}: {resp.text[:300]}"
                    )
                else:
                    return resp.json()
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = exc
            if attempt < self._attempts - 1:
                await asyncio.sleep(min(delay, MAX_RETRY_WAIT))
        raise STTError(f"speech-to-text API unavailable: {last!r}")
