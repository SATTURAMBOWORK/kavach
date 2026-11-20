import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.health import get_checks
from app.main import app


async def _ok() -> None:
    return None


async def _fail() -> None:
    raise ConnectionError("down")


async def _hang() -> None:
    await asyncio.sleep(10)


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def test_health_is_ok(client):
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_ready_when_all_dependencies_up(client):
    app.dependency_overrides[get_checks] = lambda: {"postgres": _ok, "redis": _ok}
    resp = await client.get("/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}


async def test_not_ready_when_a_dependency_fails(client):
    app.dependency_overrides[get_checks] = lambda: {"postgres": _ok, "redis": _fail}
    resp = await client.get("/ready")
    assert resp.status_code == 503
    assert resp.json()["checks"] == {"postgres": "ok", "redis": "unavailable"}


async def test_not_ready_when_a_dependency_times_out(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "ready_check_timeout", 0.05)
    app.dependency_overrides[get_checks] = lambda: {"postgres": _hang}
    resp = await client.get("/ready")
    assert resp.status_code == 503
    assert resp.json()["checks"] == {"postgres": "unavailable"}
