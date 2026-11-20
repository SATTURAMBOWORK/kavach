"""Text embeddings via the Jina embeddings API (or any API with the same request shape)."""

import asyncio
import logging
from typing import Literal, Protocol

import httpx

logger = logging.getLogger(__name__)

Task = Literal["query", "passage"]
_RETRY_STATUS = {429, 500, 502, 503, 504}


class EmbeddingError(Exception):
    pass


class Embedder(Protocol):
    dims: int

    async def embed(self, texts: list[str], task: Task) -> list[list[float]]: ...


class JinaEmbedder:
    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str,
        base_url: str = "https://api.jina.ai/v1",
        model: str = "jina-embeddings-v3",
        dims: int = 1024,
        batch_size: int = 32,
        timeout: float = 30.0,
        attempts: int = 3,
    ) -> None:
        self._http = http
        self._url = base_url.rstrip("/") + "/embeddings"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.model = model
        self.dims = dims
        self._batch_size = batch_size
        self._timeout = timeout
        self._attempts = attempts

    async def embed(self, texts: list[str], task: Task) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self._batch_size):
            out.extend(await self._embed_batch(texts[i : i + self._batch_size], task))
        return out

    async def _embed_batch(self, texts: list[str], task: Task) -> list[list[float]]:
        body = {
            "model": self.model,
            # Asymmetric retrieval: documents and search queries are embedded differently.
            "task": "retrieval.query" if task == "query" else "retrieval.passage",
            "dimensions": self.dims,
            "input": texts,
        }
        last: Exception | None = None
        for attempt in range(self._attempts):
            try:
                resp = await self._http.post(
                    self._url, json=body, headers=self._headers, timeout=self._timeout
                )
                if resp.status_code not in _RETRY_STATUS:
                    if resp.status_code != 200:
                        raise EmbeddingError(
                            f"embedding API returned {resp.status_code}: {resp.text[:300]}"
                        )
                    data = sorted(resp.json()["data"], key=lambda d: d["index"])
                    vectors = [d["embedding"] for d in data]
                    if len(vectors) != len(texts) or any(len(v) != self.dims for v in vectors):
                        raise EmbeddingError("embedding API returned unexpected shape")
                    return vectors
                last = EmbeddingError(f"embedding API returned {resp.status_code}")
            except httpx.TransportError as exc:
                last = exc
            if attempt < self._attempts - 1:
                await asyncio.sleep(0.5 * 2**attempt)
        raise EmbeddingError(f"embedding API unavailable: {last!r}")
