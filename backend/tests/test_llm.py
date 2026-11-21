import json

import httpx
import pytest
from pydantic import BaseModel

from app.core import llm as llm_module
from app.core.llm import LLMError, OpenAICompatibleLLM


class Answer(BaseModel):
    value: int


def reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}], "usage": {}})


@pytest.fixture
def sleeps(monkeypatch):
    waited: list[float] = []

    async def fake_sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(llm_module.asyncio, "sleep", fake_sleep)
    return waited


def make_llm(handler) -> OpenAICompatibleLLM:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatibleLLM(http, "https://llm.test/v1", "key", "model", reasoning_effort="low")


async def test_returns_validated_object_and_sends_json_mode(sleeps):
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return reply('{"value": 3}')

    assert (await make_llm(handler).complete_json("sys", "user", Answer)).value == 3
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert seen[0]["reasoning_effort"] == "low"


async def test_honours_retry_after_on_rate_limit(sleeps):
    responses = iter([httpx.Response(429, headers={"retry-after": "7"}), reply('{"value": 1}')])
    out = await make_llm(lambda req: next(responses)).complete_json("s", "u", Answer)
    assert out.value == 1
    assert sleeps == [7.0]


async def test_long_retry_after_fails_at_once(sleeps):
    """A wait longer than MAX_RETRY_WAIT (e.g. the daily limit) isn't worth retrying."""
    responses = iter([httpx.Response(429, headers={"retry-after": "600"}), reply('{"value": 1}')])
    with pytest.raises(LLMError) as err:
        await make_llm(lambda req: next(responses)).complete_json("s", "u", Answer)
    assert err.value.rate_limited
    assert sleeps == []
    assert llm_module.MAX_RETRY_WAIT < 600


async def test_repairs_invalid_json_once(sleeps):
    responses = iter([reply('{"value": "lots"}'), reply('{"value": 5}')])
    assert (await make_llm(lambda req: next(responses)).complete_json("s", "u", Answer)).value == 5


async def test_gives_up_when_repair_also_fails(sleeps):
    with pytest.raises(LLMError):
        await make_llm(lambda req: reply("not json")).complete_json("s", "u", Answer)


async def test_client_errors_are_not_retried(sleeps):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(404, json={"error": {"message": "model does not exist"}})

    with pytest.raises(LLMError, match="model does not exist"):
        await make_llm(handler).complete_json("s", "u", Answer)
    assert len(calls) == 1
