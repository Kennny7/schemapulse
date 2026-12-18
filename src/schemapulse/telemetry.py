"""Prometheus metrics and optional Langfuse v2 tracing wrapper."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event

HTTP_REQUESTS = Counter(
    "schemapulse_http_requests_total",
    "Total HTTP requests handled by SchemaPulse",
    ["method", "path", "status"],
)
CATALOG_DISCOVERIES = Counter(
    "schemapulse_catalog_discoveries_total",
    "Total schema discovery and cataloging runs",
    ["status"],
)
CATALOG_TABLES = Gauge(
    "schemapulse_catalog_tables",
    "Total number of cataloged database tables",
)
CATALOG_CRYPTIC_OBJECTS = Gauge(
    "schemapulse_catalog_cryptic_objects",
    "Total cryptic table or column names detected and documented",
)
SANDBOX_QUERIES = Counter(
    "schemapulse_sandbox_queries_total",
    "SQL sandbox executions grouped by guardrail decision",
    ["decision"],
)
SANDBOX_LATENCY = Histogram(
    "schemapulse_sandbox_latency_seconds",
    "SQL sandbox validation and execution latency",
)
LLM_ADAPTATIONS = Counter(
    "schemapulse_llm_adaptations_total",
    "Dynamic LLM configuration adaptations logged",
    ["parameter"],
)
MIGRATIONS_TOTAL = Counter(
    "schemapulse_migrations_total",
    "Zero-downtime migration assessments and executions",
    ["status"],
)
TENANT_POLICY_UPDATES = Counter(
    "schemapulse_tenant_policy_updates_total",
    "Multi-tenant isolation policy updates applied",
    ["mode"],
)
INDEX_TUNING_EVENTS = Counter(
    "schemapulse_index_tuning_events_total",
    "pgvector and index tuning adjustments",
    ["parameter"],
)


def metrics_payload() -> tuple[bytes, str]:
    """Return Prometheus exposition bytes and content type."""
    return generate_latest(), CONTENT_TYPE_LATEST


class LangfuseTracer:
    """Thin optional wrapper around Langfuse v2 so tracing never breaks core paths."""

    def __init__(self, settings: Settings) -> None:
        self._client: Any = None
        self.enabled = False
        if (
            settings.langfuse_enabled
            and settings.langfuse_public_key
            and settings.langfuse_secret_key
        ):
            try:
                from langfuse import Langfuse

                self._client = Langfuse(
                    host=settings.langfuse_host,
                    public_key=settings.langfuse_public_key,
                    secret_key=settings.langfuse_secret_key,
                )
                self.enabled = True
                log_event("langfuse.initialized", host=settings.langfuse_host)
            except Exception as exc:
                log_event("langfuse.unavailable", level="WARNING", error=str(exc))

    @contextmanager
    def trace(
        self,
        name: str,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[Any]:
        if not self.enabled or self._client is None:
            yield None
            return
        span = None
        try:
            span = self._client.trace(name=name, metadata=metadata or {})
            yield span
        except Exception as exc:
            log_event("langfuse.trace_error", level="WARNING", error=str(exc))
            yield None
        finally:
            if span is not None:
                try:
                    self._client.flush()
                except Exception:
                    pass
