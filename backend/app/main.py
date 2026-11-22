import asyncio
import logging
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.agent.graph import Analyzer
from app.api import analyze, health, recovery, reports, stats
from app.core.cache import Cache
from app.core.config import get_settings
from app.core.db import Database
from app.core.fake_llm import FakeLLM
from app.core.limits import AnalysisSlots, BodySizeLimitMiddleware, SecurityHeadersMiddleware
from app.core.llm import OpenAICompatibleLLM
from app.core.logging import configure_logging
from app.core.ratelimit import RateLimiter
from app.core.stt import WhisperTranscriber
from app.core.telemetry import LangfuseExporter, Stats, Telemetry, TelemetryMiddleware
from app.rag.embeddings import JinaEmbedder
from app.rag.retrieve import HybridRetriever
from app.recovery.service import RecoveryService
from app.recovery.store import RecoveryStore
from app.reports.store import ReportStore
from app.tools.base import ToolContext
from app.tools.url_reputation import SafeBrowsing, URLhaus, VirusTotal

logger = logging.getLogger("kavach.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    app.state.db = Database(settings.database_url)
    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True)
    http = httpx.AsyncClient(timeout=settings.tool_timeout)
    app.state.reports = ReportStore(app.state.db, window_days=settings.report_window_days)
    app.state.rate_limiter = RateLimiter(app.state.redis)
    app.state.slots = AnalysisSlots(settings.max_concurrent_analyses, settings.analysis_queue_wait)
    app.state.stats = Stats(app.state.redis, keep=settings.stats_keep)
    langfuse = None
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        langfuse = LangfuseExporter(
            http,
            settings.langfuse_host,
            settings.langfuse_public_key.get_secret_value(),
            settings.langfuse_secret_key.get_secret_value(),
        )
        langfuse.start()
        logger.info("langfuse tracing on", extra={"content": settings.langfuse_send_content})
    app.state.telemetry = Telemetry(
        stats=app.state.stats, langfuse=langfuse, content=settings.langfuse_send_content
    )

    app.state.analyzer = None
    app.state.vision_llm = None
    app.state.transcriber = None
    llm = None
    if settings.llm_fake:
        if settings.app_env == "prod":
            raise RuntimeError("LLM_FAKE must not be used in production")
        logger.warning("LLM_FAKE=true: answers come from an offline stand-in, not an AI model")
        llm = FakeLLM(latency=settings.llm_fake_latency)
        app.state.vision_llm = llm
    elif settings.groq_api_key:
        llm = OpenAICompatibleLLM(
            http,
            base_url=settings.llm_base_url,
            api_key=settings.groq_api_key.get_secret_value(),
            model=settings.llm_model,
            timeout=settings.llm_timeout,
            max_tokens=settings.llm_max_tokens,
            reasoning_effort=settings.llm_reasoning_effort or None,
        )
        app.state.vision_llm = OpenAICompatibleLLM(
            http,
            base_url=settings.llm_base_url,
            api_key=settings.groq_api_key.get_secret_value(),
            model=settings.vision_model,
            timeout=settings.llm_timeout,
            max_tokens=settings.llm_max_tokens,
        )
        app.state.transcriber = WhisperTranscriber(
            http,
            base_url=settings.llm_base_url,
            api_key=settings.groq_api_key.get_secret_value(),
            model=settings.stt_model,
            timeout=settings.stt_timeout,
        )
    if llm is not None:
        ctx = ToolContext(
            http=http,
            cache=Cache(app.state.redis),
            llm=llm,
            cache_ttl=settings.cache_ttl,
            reports=app.state.reports,
            # Fake mode is for load tests: no external quota (link checkers, Jina) is spent.
            url_checkers=[] if settings.llm_fake else url_checkers(settings),
            report_min_reporters=settings.report_min_reporters,
        )
        logger.info(
            "link reputation providers",
            extra={"providers": [c.name for c in ctx.url_checkers] or "none (reports only)"},
        )
        retriever = None
        if settings.jina_api_key and not settings.llm_fake:
            embedder = JinaEmbedder(
                http,
                settings.jina_api_key.get_secret_value(),
                base_url=settings.embedding_base_url,
                model=settings.embedding_model,
                dims=settings.embedding_dims,
            )
            retriever = HybridRetriever(app.state.db, embedder)
        else:
            logger.warning("JINA_API_KEY not set: knowledge base search is disabled")
        app.state.analyzer = Analyzer(
            ctx,
            max_tool_calls=settings.max_tool_calls,
            tool_timeout=settings.tool_timeout,
            llm_timeout=settings.llm_timeout,
            min_confidence=settings.min_confidence,
            retriever=retriever,
            rag_top_k=settings.rag_top_k,
            rag_min_similarity=settings.rag_min_similarity,
            rag_min_similarity_advisory=settings.rag_min_similarity_advisory,
        )
    else:
        logger.warning("GROQ_API_KEY not set: /analyze is disabled")

    # Recovery works without the LLM too (rule-based extraction), so it is always available.
    recovery_store = RecoveryStore(app.state.db, retention_days=settings.recovery_retention_days)
    app.state.recovery = RecoveryService(
        recovery_store, llm=llm, llm_timeout=settings.recovery_llm_timeout
    )
    purge = asyncio.create_task(purge_expired_cases(recovery_store))

    logger.info("api started", extra={"env": settings.app_env, "llm_model": settings.llm_model})
    yield
    purge.cancel()
    if langfuse is not None:
        await langfuse.stop()
    await http.aclose()
    await app.state.db.close()
    await app.state.redis.aclose()


async def purge_expired_cases(store: RecoveryStore) -> None:
    """Delete expired recovery cases at startup, then daily. Never fatal."""
    while True:
        try:
            deleted = await store.purge_expired()
            logger.info("purged expired recovery cases", extra={"deleted": deleted})
        except Exception as exc:
            logger.warning("recovery purge failed", extra={"error": repr(exc)})
        await asyncio.sleep(24 * 60 * 60)


def url_checkers(settings) -> list:
    keys = [
        (settings.safe_browsing_api_key, SafeBrowsing),
        (settings.virustotal_api_key, VirusTotal),
        (settings.urlhaus_auth_key, URLhaus),
    ]
    return [cls(key.get_secret_value()) for key, cls in keys if key]


def create_app() -> FastAPI:
    settings = get_settings()
    prod = settings.app_env == "prod"
    # No interactive API docs in production: they map every endpoint for an attacker.
    docs = {} if not prod else {"docs_url": None, "redoc_url": None, "openapi_url": None}
    app = FastAPI(title="Kavach API", version="0.1.0", lifespan=lifespan, **docs)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Authorization"],
    )
    # Added last = runs first: size cap before anything reads the body.
    app.add_middleware(TelemetryMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, hsts=prod)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        logger.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - start) * 1000, 1),
            },
        )
        return response

    app.include_router(health.router)
    app.include_router(analyze.router)
    app.include_router(reports.router)
    app.include_router(recovery.router)
    app.include_router(stats.router)
    return app


app = create_app()
