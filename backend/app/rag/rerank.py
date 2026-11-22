"""Cross-encoder re-ranking via the Jina rerank API (free with the same key as the embeddings).

Retrieval first finds candidates cheaply (vector + keyword search, fused with RRF). Those scores
only compare the message and each passage separately (embeddings) or count shared words
(keywords). A cross-encoder reads the message and a passage *together*, so it can tell "a
genuine OTP SMS" from "advice about OTP scams" even though both talk about OTPs. It is slower,
so it only re-scores the short list.
"""

import asyncio
import logging
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)

_RETRY_STATUS = {429, 500, 502, 503, 504}


class RerankError(Exception):
    pass


class Reranker(Protocol):
    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        """A relevance score (0-1) for each document, in the documents' order."""
        ...


class JinaReranker:
    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str,
        base_url: str = "https://api.jina.ai/v1",
        model: str = "jina-reranker-v2-base-multilingual",
        timeout: float = 10.0,
        attempts: int = 2,
        max_doc_chars: int = 1200,
    ) -> None:
        self._http = http
        self._url = base_url.rstrip("/") + "/rerank"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.model = model
        self._timeout = timeout
        self._attempts = attempts
        self._max_doc_chars = max_doc_chars  # bounds the free-token cost per analysis

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        if not documents:
            return []
        body = {
            "model": self.model,
            "query": query[:2000],
            "documents": [d[: self._max_doc_chars] for d in documents],
            "top_n": len(documents),
            "return_documents": False,
        }
        last: Exception | None = None
        for attempt in range(self._attempts):
            try:
                resp = await self._http.post(
                    self._url, json=body, headers=self._headers, timeout=self._timeout
                )
                if resp.status_code == 200:
                    scores = [0.0] * len(documents)
                    seen = set()
                    for item in resp.json()["results"]:
                        i = int(item["index"])
                        if not 0 <= i < len(documents):
                            raise RerankError("rerank API returned an unknown index")
                        scores[i] = float(item["relevance_score"])
                        seen.add(i)
                    if len(seen) != len(documents):
                        raise RerankError("rerank API did not score every document")
                    return scores
                if resp.status_code not in _RETRY_STATUS:
                    raise RerankError(f"rerank API returned {resp.status_code}: {resp.text[:300]}")
                last = RerankError(f"rerank API returned {resp.status_code}")
            except httpx.TransportError as exc:
                last = exc
            except (KeyError, TypeError, ValueError) as exc:
                raise RerankError(f"rerank API returned an unexpected body: {exc!r}") from exc
            if attempt < self._attempts - 1:
                await asyncio.sleep(0.5 * 2**attempt)
        raise RerankError(f"rerank API unavailable: {last!r}")
