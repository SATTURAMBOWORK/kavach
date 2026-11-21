from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.tools.base import ToolContext


class FakeLLM:
    """Returns canned objects per schema. A value may be a callable (system, user) -> object."""

    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, str, str]] = []
        self.images: list = []

    async def complete_json(self, system: str, user: str, schema, images=None):
        self.calls.append((schema.__name__, system, user))
        self.images.append(images)
        value = self.responses[schema.__name__]
        if callable(value):
            value = value(system, user)
        return value if isinstance(value, schema) else schema.model_validate(value)


class DictCache:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    async def get(self, key: str):
        return self.data.get(key)

    async def set(self, key: str, value: Any, ttl: int) -> None:
        self.data[key] = value


def public_resolver(mapping: dict[str, str] | None = None):
    async def resolve(host: str) -> list[str]:
        return [(mapping or {}).get(host, "93.184.216.34")]

    return resolve


@pytest.fixture
def make_ctx():
    """Build a ToolContext whose HTTP calls go to `handler` instead of the network."""
    clients: list[httpx.AsyncClient] = []

    def _make(
        handler: Callable[[httpx.Request], httpx.Response] | None = None,
        llm: FakeLLM | None = None,
        resolver=None,
    ) -> ToolContext:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise AssertionError(f"unexpected HTTP call to {request.url}")

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler or refuse))
        clients.append(client)
        return ToolContext(
            http=client,
            cache=DictCache(),
            llm=llm or FakeLLM(),
            resolver=resolver or public_resolver(),
        )

    yield _make
    # MockTransport clients hold no sockets; nothing to close.
