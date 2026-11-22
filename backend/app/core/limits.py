"""Request-level protections: body size cap, security headers, and a cap on concurrent analyses.

The middlewares are pure ASGI so they also cover streamed responses and run before FastAPI
parses anything (a multipart upload would otherwise be spooled to disk before any size check).
"""

import asyncio
import json
from contextlib import asynccontextmanager


async def _send_json(send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class BodySizeLimitMiddleware:
    """Refuse bodies over `max_bytes`: by Content-Length up front, and by counting the bytes
    actually received (chunked uploads have no Content-Length)."""

    def __init__(self, app, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        too_large = f"The upload is too large (max {self.max_bytes // (1024 * 1024)} MB)."
        length = next((v for k, v in scope.get("headers", []) if k == b"content-length"), None)
        if length is not None:
            try:
                if int(length) > self.max_bytes:
                    await _send_json(send, 413, too_large)
                    return
            except ValueError:
                await _send_json(send, 400, "Invalid Content-Length.")
                return
            # The server enforces Content-Length framing, so the body can't be longer.
            await self.app(scope, receive, send)
            return

        # Chunked: no length up front. Read it here (up to the cap), then hand it on. Raising
        # from `receive` instead wouldn't work: FastAPI turns body-reading errors into a 400.
        chunks: list[bytes] = []
        received = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return  # client went away
            chunk = message.get("body", b"")
            received += len(chunk)
            if received > self.max_bytes:
                await _send_json(send, 413, too_large)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break

        body_sent = False

        async def replay():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()  # later calls wait for disconnect, as usual

        await self.app(scope, replay, send)


# JSON and event streams never need to load anything. Other responses (the PDF, the API docs,
# the stats dashboard) set their own policy or none.
_API_CSP = b"default-src 'none'; frame-ancestors 'none'"


class SecurityHeadersMiddleware:
    def __init__(self, app, hsts: bool = False) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                extra = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                ]
                if self.hsts:
                    extra.append((b"strict-transport-security", b"max-age=31536000"))
                ctype = next((v for k, v in headers if k.lower() == b"content-type"), b"")
                if ctype.startswith((b"application/json", b"text/event-stream")):
                    extra.append((b"content-security-policy", _API_CSP))
                headers += [(k, v) for k, v in extra if k not in present]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class Busy(Exception):
    """All analysis slots stayed taken for the whole wait."""


class AnalysisSlots:
    """At most `size` analyses at once. A request waits up to `wait` seconds for a slot."""

    def __init__(self, size: int, wait: float) -> None:
        self._sem = asyncio.Semaphore(size)
        self.size = size
        self._wait = wait

    @property
    def in_use(self) -> int:
        return self.size - self._sem._value

    @asynccontextmanager
    async def slot(self):
        try:
            async with asyncio.timeout(self._wait):
                await self._sem.acquire()
        except TimeoutError as exc:
            raise Busy from exc
        try:
            yield
        finally:
            self._sem.release()
