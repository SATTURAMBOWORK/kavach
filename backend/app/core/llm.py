"""Provider-agnostic LLM client.

Talks to any OpenAI-compatible chat completions API (Groq by default) and always returns a
validated Pydantic object, so the rest of the app never handles free-form model text.
"""

import asyncio
import base64
import json
import logging
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_RETRY_WAIT = 20.0  # seconds


class LLMError(Exception):
    """The LLM call failed or kept returning output that doesn't match the schema."""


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
        content = await self._chat(messages)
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
            content = await self._chat(messages)
            try:
                return schema.model_validate_json(content)
            except ValidationError as exc2:
                raise LLMError(f"invalid {schema.__name__} from model") from exc2

    async def _chat(self, messages: list[dict]) -> str:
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
                    last_error = LLMError(f"LLM API returned {resp.status_code}")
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
                    return data["choices"][0]["message"]["content"]
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
            except httpx.HTTPStatusError as exc:
                # 4xx other than 429: bad request, bad key or unknown model — retrying won't help.
                detail = exc.response.text[:300]
                raise LLMError(f"LLM API returned {exc.response.status_code}: {detail}") from exc
            if attempt < self._attempts - 1:
                await asyncio.sleep(delay)
        raise LLMError(f"LLM API unavailable: {last_error!r}")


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
    try:
        return min(float(resp.headers.get("retry-after", 0)), MAX_RETRY_WAIT)
    except ValueError:
        return 0.0
