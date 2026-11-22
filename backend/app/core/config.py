from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """App configuration, read from environment variables (and `.env` if present).

    `.env` is looked up in the repo root and in backend/, so it works whether the API is started
    from either folder. Real environment variables always win (that's how Docker passes them).
    """

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"

    database_url: str = "postgresql://kavach:kavach@localhost:5432/kavach"
    redis_url: str = "redis://localhost:6379/0"

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    # Per-dependency timeout for readiness checks, in seconds.
    ready_check_timeout: float = 2.0

    # LLM: any OpenAI-compatible chat API. Default is Groq.
    groq_api_key: SecretStr | None = None
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "openai/gpt-oss-120b"
    llm_timeout: float = 30.0
    # Reasoning models spend part of this budget thinking before they answer.
    llm_max_tokens: int = 4000
    # For reasoning models that support it ("low" | "medium" | "high"); empty to omit.
    llm_reasoning_effort: str = "low"

    # Screenshots: any OpenAI-compatible vision model (free on Groq's free tier).
    vision_model: str = "qwen/qwen3.8-27b"
    # Call recordings: OpenAI-compatible /audio/transcriptions (Groq Whisper, free tier).
    stt_model: str = "whisper-large-v3"
    stt_timeout: float = 60.0
    max_image_bytes: int = 10 * 1024 * 1024
    max_audio_bytes: int = 15 * 1024 * 1024  # roughly 15 minutes of a typical voice note

    # Link reputation (Phase 6). Each provider is used only if its free key is set.
    safe_browsing_api_key: SecretStr | None = None
    virustotal_api_key: SecretStr | None = None
    urlhaus_auth_key: SecretStr | None = None

    # Community reports (POST /reports)
    report_min_reporters: int = 3  # distinct reporters before a value counts as "reported"
    report_window_days: int = 180
    reports_per_hour: int = 10  # per client IP
    reports_per_day: int = 30
    # Only set true behind a reverse proxy that sets X-Forwarded-For (else clients could spoof it).
    trust_proxy_headers: bool = False

    # Recovery mode (Phase 7)
    recovery_retention_days: int = 30  # cases are deleted after this
    recovery_per_hour: int = 60  # recovery steps per client IP
    recovery_llm_timeout: float = 45.0  # then fall back to rule-based extraction

    # /analyze limits (Phase 9). Each analysis spends ~3-5k tokens of the free daily LLM budget,
    # so one client can't use it all up. Fails open if Redis is down.
    analyze_per_minute: int = 6  # per client IP
    analyze_per_hour: int = 40
    analyze_per_day: int = 150
    # Analyses running at once (each holds LLM calls open). More wait briefly, then get "busy".
    max_concurrent_analyses: int = 8
    analysis_queue_wait: float = 10.0
    # Whole request body, checked before anything is parsed (multipart uploads are otherwise
    # spooled to disk first). Must exceed the largest allowed upload plus form overhead.
    max_request_bytes: int = 16 * 1024 * 1024

    # Telemetry (Phase 9). Stats are kept in Redis; GET /stats needs this token (unset: off).
    stats_token: SecretStr | None = None
    stats_keep: int = 2000  # most recent requests kept for /stats
    # Free daily token allowance of LLM_MODEL, to show how much of it is used (Groq free tier).
    llm_daily_token_budget: int = 200_000
    # Langfuse tracing, optional (free Hobby plan at cloud.langfuse.com, or self-hosted).
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"
    # By default only timings, token counts, tool names and verdict labels are sent. True also
    # sends the (already redacted) prompts and answers, which Langfuse keeps beyond 30 days.
    langfuse_send_content: bool = False

    # Offline stand-in for the LLM, for load tests and demos without a key. Never in prod.
    llm_fake: bool = False
    llm_fake_latency: float = 0.4  # seconds per simulated call

    # Agent limits
    max_tool_calls: int = 8
    tool_timeout: float = 8.0
    analyze_timeout: float = 90.0  # allows waiting out a rate limit
    max_text_chars: int = 5000
    min_confidence: float = 0.55  # below this, the verdict becomes "unsure"
    # Investigation: when the first verdict is unsure/suspicious or below this confidence, the
    # model may pick up to `max_investigation_steps` extra checks (open a link's page, search the
    # advisories again), then the verdict is decided once more. Costs ~2 extra model calls.
    investigate_enabled: bool = True
    investigate_below_confidence: float = 0.7
    max_investigation_steps: int = 2

    # Cache TTL for external lookups (domain age, redirects), in seconds.
    cache_ttl: int = 24 * 60 * 60

    # Knowledge base (RAG). Embeddings via any Jina-compatible API.
    jina_api_key: SecretStr | None = None
    embedding_base_url: str = "https://api.jina.ai/v1"
    embedding_model: str = "jina-embeddings-v3"
    embedding_dims: int = 1024
    # Repo-root data/ folder locally; /data inside the Docker image (mounted by compose).
    kb_data_dir: Path = Path(__file__).resolve().parents[3] / "data"
    rag_top_k: int = 3  # per kind: up to 3 advisories + 3 examples
    # Matches below these query-to-passage cosine similarities are dropped. Calibrated on Jina v3:
    # relevant examples scored 0.25-0.52 and unrelated ones below 0.15. Advisories are written as
    # advice, not as scam messages, so relevant ones score lower (0.21-0.52). Keyword hits alone
    # are not enough (common words like "account" match almost everything).
    rag_min_similarity: float = 0.25
    rag_min_similarity_advisory: float = 0.20
    # Re-ranking: a cross-encoder (Jina reranker, same free key) re-scores the fused short list.
    # With it on, examples need rag_min_rerank_score, and advisories need both
    # rag_min_rerank_score_advisory and rag_min_similarity. Calibrated with evals/retrieval.py.
    rerank_enabled: bool = True
    rerank_model: str = "jina-reranker-v2-base-multilingual"
    rerank_pool: int = 8  # candidates per kind sent to the reranker
    rag_min_rerank_score: float = 0.30
    rag_min_rerank_score_advisory: float = 0.10

    @property
    def rag_cutoffs(self):
        from app.tools.patterns import Cutoffs

        return Cutoffs(
            similarity=self.rag_min_similarity,
            similarity_advisory=self.rag_min_similarity_advisory,
            rerank=self.rag_min_rerank_score,
            rerank_advisory=self.rag_min_rerank_score_advisory,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
