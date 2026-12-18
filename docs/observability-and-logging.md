# Observability and Logging Guide

Every action inside SchemaPulse produces structured JSON telemetry suitable for terminals, local JSONL files, ELK/Kibana, Langfuse, and Prometheus.

## 1. Where Logs Go

1. **Standard Output (JSON):** Captured automatically by `docker logs schemapulse-api`.
2. **Persistent JSONL File:** Written to `./logs/schemapulse.jsonl` (`LOG_FILE_PATH`).
3. **In-Memory Ring Buffer:** Last 500 events served live at `GET /logs` and shown in the Angular **Live Logs** view.
4. **ELK Stack (Optional Profile):** When `LOGSTASH_HTTP_URL=http://logstash:5000` (set automatically by `.\scripts\start-full.ps1`), events ship asynchronously to Logstash -> Elasticsearch (`schemapulse-logs-*`) -> Kibana (`http://localhost:25601`).

## 2. Key Structured Event Names

| Event | Level | What It Captures |
|---|---|---|
| `llm.adapted` | `INFO` | Every automatic change made by the Dynamic LLM Adapter (`parameter`, `previous_value`, `new_value`, `reason`, `active_base_url`, `active_model`) |
| `catalog.discovery_completed` | `INFO` | Sources scanned, table count, cryptic objects detected, vector count, snapshot URI |
| `schema.context_exported` | `INFO` | Tenant scope, question preview, exact tables returned to VeriLoop |
| `sandbox.executed` | `INFO` | Audit ID, tenant, row count, latency |
| `sandbox.blocked` | `WARNING` | Blocked destructive/DDL/multi-statement/sensitive query and reason |
| `sandbox.rejected_cost` | `WARNING` | Query rejected by `EXPLAIN (FORMAT JSON)` cost or full-table scan guardrail |
| `tenant.policy_applied` | `INFO` | Tenant ID, isolation mode (`rls` / `schema` / `filter`), DB actions applied |
| `tenant.isolation_verified` | `INFO` | Cross-tenant leak check verdict (`PASS` / `FAIL`) |
| `tuning.applied` | `INFO` | `hnsw.ef_search` or `ivfflat.probes` before/after values and reason |
| `migration.applied` / `migration.blocked` | `INFO` / `WARNING` | DDL risk level, hazards, and execution duration |
| `auth.login_success` / `auth.login_failed` | `INFO` / `WARNING` | Sign-in audit events |

## 3. Prometheus Metrics (`/metrics`)

- `schemapulse_http_requests_total{method, path, status}`
- `schemapulse_catalog_discoveries_total{status}`
- `schemapulse_catalog_tables`
- `schemapulse_catalog_cryptic_objects`
- `schemapulse_sandbox_queries_total{decision}`
- `schemapulse_sandbox_latency_seconds`
- `schemapulse_llm_adaptations_total{parameter}`
- `schemapulse_migrations_total{status}`
- `schemapulse_tenant_policy_updates_total{mode}`
- `schemapulse_index_tuning_events_total{parameter}`

## 4. Langfuse Tracing

Enable the `langfuse` or `full` Docker profile, create API keys in `http://localhost:23000`, and set:

```dotenv
LANGFUSE_ENABLED=true
LANGFUSE_HOST=http://127.0.0.1:23000
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
```

SchemaPulse wraps LangGraph schema cataloging runs cleanly in `LangfuseTracer.trace(...)` without crashing when Langfuse is disabled.
