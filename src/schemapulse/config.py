"""Centralized Pydantic configuration for SchemaPulse."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed environment settings covering all SchemaPulse subsystems."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Core runtime
    schemapulse_env: str = "development"
    schemapulse_backend_mode: str = "local"  # "production" | "local"
    schemapulse_host: str = "0.0.0.0"
    schemapulse_port: int = 28000
    schemapulse_cors_origins: str = (
        "http://localhost:24200,http://127.0.0.1:24200,http://localhost:4200"
    )

    # Dynamic LLM gateway (OpenAI-compatible: vLLM, llama.cpp, Ollama /v1, OpenAI)
    llm_provider: str = "openai"
    llm_base_url: str = "http://10.210.8.154:8080/v1"
    llm_model: str = "Gemma-4-26B-A4B"
    llm_api_key: str = ""
    llm_timeout: float = 120.0
    llm_reasoning_effort: str = "none"
    llm_fallback_base_url: str = "http://127.0.0.1:11434/v1"
    llm_fallback_model: str = "qwen2.5:7b"
    # Optional ordered failover chain: comma-separated "base_url|model" entries
    llm_fallback_endpoints: str = ""
    # "unlimited" | "auto" | "fixed"
    llm_token_mode: str = "unlimited"
    llm_max_tokens: int = 0
    llm_context_window: int = 0
    llm_temperature: float = 0.1
    chunk_size: int = 0
    chunk_overlap: int = 0

    # Embeddings
    embedding_provider: str = "ollama"  # ollama | openai | hash
    embedding_base_url: str = "http://127.0.0.1:11434"
    embedding_model: str = "nomic-embed-text:latest"
    embedding_dim: int = 768
    embedding_api_key: str = ""

    # PostgreSQL + pgvector
    postgres_user: str = "schemapulse"
    postgres_password: str = "schemapulse_dev_pw"
    postgres_db: str = "schemapulse"
    database_url: str = "postgresql+psycopg://schemapulse:schemapulse_dev_pw@127.0.0.1:25432/schemapulse"
    readonly_database_url: str = (
        "postgresql+psycopg://schemapulse_ro:schemapulse_ro_pw@127.0.0.1:25432/schemapulse"
    )
    sqlite_fallback_path: str = "./data/schemapulse_local.db"

    # PgBouncer
    pgbouncer_host: str = "127.0.0.1"
    pgbouncer_port: int = 26432
    pgbouncer_database: str = "pgbouncer"
    pgbouncer_admin_user: str = "schemapulse"
    pgbouncer_admin_password: str = "schemapulse_dev_pw"

    # YugabyteDB target database
    yugabyte_database_url: str = "postgresql+psycopg://yugabyte:yugabyte@127.0.0.1:25435/yugabyte"

    # Milvus vector store
    milvus_mode: str = "auto_in_prod"  # "off" | "auto" | "auto_in_prod"
    milvus_host: str = "127.0.0.1"
    milvus_port: int = 29530
    milvus_collection: str = "schemapulse_dictionary"

    # MinIO object store
    minio_endpoint: str = "127.0.0.1:29000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin123"
    minio_bucket: str = "schemapulse-artifacts"
    minio_secure: bool = False
    local_object_dir: str = "./data/local_objects"

    # Redis cache
    redis_url: str = "redis://127.0.0.1:26379/0"
    schema_cache_ttl_seconds: int = 120

    # Service #3 (VeriLoop) integration
    veriloop_base_url: str = "http://127.0.0.1:18000"

    # Safe read-only SQL sandbox guardrails
    sandbox_default_limit: int = 100
    sandbox_max_limit: int = 500
    sandbox_max_explain_cost: float = 25000.0
    sandbox_statement_timeout_ms: int = 5000
    sandbox_block_seq_scan_min_rows: int = 5000

    # Zero-downtime migration guardrails
    migration_lock_timeout_ms: int = 2000
    migration_statement_timeout_ms: int = 30000

    # Auth & RBAC
    jwt_secret_key: str = Field(
        default="change-this-secret-key-before-production-deployment-32chars"
    )
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480
    admin_email: str = "admin@schemapulse.local"
    admin_password: str = "SchemaPulseAdmin!2026"
    viewer_email: str = "demo@schemapulse.local"
    viewer_password: str = "SchemaPulseDemo!2026"

    # Structured logging & ELK
    log_level: str = "INFO"
    log_format: str = "json"
    log_file_path: str = "./logs/schemapulse.jsonl"
    logstash_http_url: str = ""

    # Langfuse observability
    langfuse_enabled: bool = False
    langfuse_host: str = "http://127.0.0.1:23000"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""

    # Seed dataset
    seed_data_dir: str = "./data/seed"

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.schemapulse_cors_origins.split(",") if item.strip()]

    @property
    def is_local_mode(self) -> bool:
        return self.schemapulse_backend_mode.strip().lower() == "local"

    @property
    def llm_fallback_chain(self) -> list[tuple[str, str]]:
        """Ordered, deduplicated fallback (base_url, model) pairs after the primary endpoint."""
        seen: set[tuple[str, str]] = {(self.llm_base_url.rstrip("/"), self.llm_model.strip())}
        chain: list[tuple[str, str]] = []
        for raw in self.llm_fallback_endpoints.split(","):
            entry = raw.strip()
            if not entry:
                continue
            if "|" in entry:
                url_part, model_part = entry.split("|", 1)
            else:
                url_part, model_part = entry, ""
            url = url_part.strip().rstrip("/")
            model = model_part.strip()
            if not url or (url, model) in seen:
                continue
            seen.add((url, model))
            chain.append((url, model))
        fb_url = self.llm_fallback_base_url.strip().rstrip("/")
        fb_model = self.llm_fallback_model.strip()
        if fb_url and (fb_url, fb_model) not in seen:
            chain.append((fb_url, fb_model))
        return chain

    @property
    def should_init_milvus(self) -> bool:
        mode = self.milvus_mode.strip().lower()
        if mode == "off":
            return False
        if mode in ("auto", "on", "true", "required"):
            return True
        return not self.is_local_mode

    def ensure_local_dirs(self) -> None:
        Path(self.log_file_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.local_object_dir).parent.mkdir(parents=True, exist_ok=True)
        Path(self.local_object_dir).mkdir(parents=True, exist_ok=True)
        Path(self.sqlite_fallback_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.seed_data_dir).mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings instance."""
    return Settings()


def reset_settings_cache() -> None:
    """Clear cached settings (for tests and dynamic reload)."""
    get_settings.cache_clear()
