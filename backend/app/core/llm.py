"""Provider-agnostic LLM client.

Talks to any OpenAI-compatible chat completions API (Groq by default) and always returns a
validated Pydantic object, so the rest of the app never handles free-form model text.
"""

import asyncio
import base64
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.core import telemetry

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_RETRY_WAIT = 20.0  # seconds


class LLMError(Exception):
    """The LLM call failed or kept returning output that doesn't match the schema.
    `status` is the provider's last HTTP status, if any (429 = rate limited)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status

    @property
    def rate_limited(self) -> bool:
        return self.status == 429


Image = tuple[bytes, str]  # (data, MIME type)


class LLMClient(Protocol):
    async def complete_json(
        self, system: str, user: str, schema: type[T], images: list[Image] | None = None
    ) -> T: ...


class OpenAICompatibleLLM:
    def __init__(
        self,
        http: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 30.0,
        max_tokens: int = 4000,
        reasoning_effort: str | None = None,
        attempts: int = 3,
    ) -> None:
        self._http = http
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._model = model
        self._timeout = timeout
        self._max_tokens = max_tokens
        self._reasoning_effort = reasoning_effort
        self._attempts = attempts

    async def complete_json(
        self, system: str, user: str, schema: type[T], images: list[Image] | None = None
    ) -> T:
        """`images` need a vision model; they are sent after the user text."""
        schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        messages = [
            {
                "role": "system",
                "content": f"{system}\n\nRespond with a single JSON object matching this JSON "
                f"Schema, and nothing else:\n{schema_json}",
            },
            {"role": "user", "content": _user_content(user, images)},
        ]
        content = await self._chat(messages, schema.__name__)
        try:
            return schema.model_validate_json(content)
        except ValidationError as exc:
            # One repair attempt: show the model its own output and the validation error.
            logger.warning(
                "llm output failed validation, retrying", extra={"schema": schema.__name__}
            )
            messages += [
                {"role": "assistant", "content": content},
                {
                    "role": "user",
                    "content": f"That JSON did not match the schema: {exc.errors()[:3]}. "
                    "Return the corrected JSON object only.",
                },
            ]
            content = await self._chat(messages, schema.__name__ + " (repair)")
            try:
                return schema.model_validate_json(content)
            except ValidationError as exc2:
                raise LLMError(f"invalid {schema.__name__} from model") from exc2

    async def stream_text(self, system: str, user: str) -> AsyncIterator[str]:
        """Plain-text answer, yielded piece by piece as the model writes it. Rate limits and
        server errors are retried only before the first piece; after that a failure raises
        LLMError (the caller keeps what it already has)."""
        body = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,
            "max_tokens": self._max_tokens,
            "stream": True,
        }
        if self._reasoning_effort:
            body["reasoning_effort"] = self._reasoning_effort
        obs = _observation("explanation (stream)", self._model, body["messages"])
        parts: list[str] = []
        try:
            async for piece in self._stream_attempts(body, obs):
                parts.append(piece)
                yield piece
            obs.ok = True
        except LLMError as exc:
            obs.error = str(exc)[:200]
            raise
        finally:
            obs.end = time.time()
            if obs.input is not None:
                obs.output = "".join(parts)
            telemetry.record(obs)

    async def _stream_attempts(self, body: dict, obs: telemetry.Observation) -> AsyncIterator[str]:
        last_error: Exception | None = None
        yielded = False
        for attempt in range(self._attempts):
            delay = 0.5 * 2**attempt
            try:
                async with self._http.stream(
                    "POST", self._url, json=body, headers=self._headers, timeout=self._timeout
                ) as resp:
                    if resp.status_code in _RETRY_STATUS:
                        await resp.aread()
                        last_error = LLMError(
                            f"LLM API returned {resp.status_code}", status=resp.status_code
                        )
                        delay = max(delay, _retry_after(resp))
                        logger.warning(
                            "llm stream retry", extra={"status": resp.status_code, "wait_s": delay}
                        )
                    elif resp.status_code >= 400:
                        detail = (await resp.aread())[:300].decode(errors="replace")
                        raise LLMError(f"LLM API returned {resp.status_code}: {detail}")
                    else:
                        async for line in resp.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                return
                            chunk = json.loads(data)
                            usage = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage")
                            if usage:  # sent with the last chunk
                                obs.input_tokens = usage.get("prompt_tokens")
                                obs.output_tokens = usage.get("completion_tokens")
                            choices = chunk.get("choices") or []
                            # Reasoning models stream their thinking separately; only the
                            # answer (`content`) is passed on.
                            piece = (
                                (choices[0].get("delta") or {}).get("content") if choices else None
                            )
                            if piece:
                                yielded = True
                                yield piece
                        return
            except (httpx.TimeoutException, httpx.TransportError, json.JSONDecodeError) as exc:
                if yielded:
                    raise LLMError(f"LLM stream broke off: {exc!r}") from exc
                last_error = exc
            if attempt < self._attempts - 1:
                await asyncio.sleep(delay)
        raise LLMError(
            f"LLM API unavailable: {last_error!r}", status=getattr(last_error, "status", None)
        )

    async def _chat(self, messages: list[dict], name: str = "chat") -> str:
        obs = _observation(name, self._model, messages)
        try:
            content, usage = await self._chat_attempts(messages)
            obs.ok = True
            obs.input_tokens = usage.get("prompt_tokens")
            obs.output_tokens = usage.get("completion_tokens")
            if obs.input is not None:
                obs.output = content
            return content
        except LLMError as exc:
            obs.error = str(exc)[:200]
            raise
        finally:
            obs.end = time.time()
            telemetry.record(obs)

    async def _chat_attempts(self, messages: list[dict]) -> tuple[str, dict]:
        body = {
            "model": self._model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": self._max_tokens,
            "response_format": {"type": "json_object"},
        }
        if self._reasoning_effort:
            body["reasoning_effort"] = self._reasoning_effort
        last_error: Exception | None = None
        for attempt in range(self._attempts):
            delay = 0.5 * 2**attempt
            try:
                resp = await self._http.post(
                    self._url, json=body, headers=self._headers, timeout=self._timeout
                )
                if resp.status_code in _RETRY_STATUS:
                    last_error = LLMError(
                        f"LLM API returned {resp.status_code}", status=resp.status_code
                    )
                    # Rate limited: wait as long as the provider asks, within reason.
                    delay = max(delay, _retry_after(resp))
                    logger.warning("llm retry", extra={"status": resp.status_code, "wait_s": delay})
                else:
                    resp.raise_for_status()
                    data = resp.json()
                    usage = data.get("usage", {})
                    logger.info(
                        "llm call",
                        extra={
                            "model": self._model,
                            "prompt_tokens": usage.get("prompt_tokens"),
                            "completion_tokens": usage.get("completion_tokens"),
                        },
                    )
                    return data["choices"][0]["message"]["content"], usage
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
            except httpx.HTTPStatusError as exc:
                # 4xx other than 429: bad request, bad key or unknown model — retrying won't help.
                detail = exc.response.text[:300]
                raise LLMError(f"LLM API returned {exc.response.status_code}: {detail}") from exc
            if attempt < self._attempts - 1:
                await asyncio.sleep(delay)
        raise LLMError(
            f"LLM API unavailable: {last_error!r}", status=getattr(last_error, "status", None)
        )


def _observation(name: str, model: str, messages: list[dict]) -> telemetry.Observation:
    """A generation record; `ok`/`end`/tokens are filled in when the call finishes. Prompts are
    kept only when telemetry content is enabled (images are never kept)."""
    keep = telemetry.content_enabled()
    return telemetry.Observation(
        kind="generation",
        name=name,
        start=time.time(),
        end=0.0,
        model=model,
        ok=False,
        input=[m for m in messages if isinstance(m.get("content"), str)] if keep else None,
    )


def _user_content(text: str, images: list[Image] | None) -> str | list[dict]:
    if not images:
        return text
    return [{"type": "text", "text": text}] + [
        {
            "type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"},
        }
        for data, mime in images
    ]


def _retry_after(resp: httpx.Response) -> float:
    """Seconds the provider asks us to wait. If that's longer than MAX_RETRY_WAIT (e.g. the
    daily token limit, "try again in 7 minutes"), retrying is pointless: fail now, so the user
    hears "busy" at once instead of after a minute of retries."""
    try:
        wait = float(resp.headers.get("retry-after", 0))
    except ValueError:
        return 0.0
    if wait > MAX_RETRY_WAIT:
        raise LLMError(f"rate limited for {wait:.0f}s", status=resp.status_code)
    return wait
