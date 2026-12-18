# Architecture Deep Dive

**Topic:** DB Exploration for AI Workflows in Production & Postgres Usage in Deployments

SchemaPulse is **Service #2** in a multi-service AI data platform. It handles production schema discovery, multi-tenant Postgres/pgvector management, zero-downtime migrations, and safe SQL sandboxing, feeding verified schema metadata to **VeriLoop (Service #3)**.

---

## 1. End-to-End Cataloging and Query Lifecycle

<details>
<summary>LangGraph Cataloging Pipeline (Mermaid)</summary>

```mermaid
flowchart TD
    S([Start Discovery]) --> P[profile_sources<br/>Read-only scan of Postgres, YugabyteDB, Milvus]
    P --> E[enrich_dictionary<br/>Score cryptic names + Glossary + Dynamic LLM]
    E --> I[persist_and_index<br/>Save catalog in SQL + Embed into Milvus/cosine]
    I --> SN[snapshot_contract<br/>Write latest_schema_contract.json to MinIO/disk]
    SN --> X([Invalidate Redis cache & Done])
```

</details>

<details>
<summary>Safe SQL Execution Pipeline (Sequence Diagram)</summary>

```mermaid
sequenceDiagram
    participant VL as VeriLoop / Client
    participant SP as SchemaPulse API
    participant RED as Redis Cache
    participant VEC as Milvus / Cosine Index
    participant SBX as sqlglot AST Sandbox
    participant PG as Postgres (ro role + RLS)

    VL->>SP: POST /schema/context (question, tenant_id)
    SP->>RED: Check cached contract
    alt Cache Miss
        SP->>VEC: Semantic lookup over data dictionary
        SP->>SP: Hybrid BM25 + dense score + FK neighbor closure
        SP->>RED: Store contract (TTL 120s)
    end
    SP-->>VL: Exact tables, allowed columns, joins, enums, blocked cols

    VL->>SP: POST /sandbox/query (generated SQL, tenant_id)
    SP->>SBX: Parse AST, block DML/DDL/sensitive cols
    SBX->>SBX: Inject tenant_id filter & LIMIT
    SBX->>PG: EXPLAIN (FORMAT JSON)
    alt Cost OK
        SP->>PG: Execute inside READ ONLY tx + app.current_tenant
        PG-->>SP: Filtered tenant rows
        SP-->>VL: Rows + rewritten SQL + EXPLAIN summary
    else Blocked / Too Expensive
        SP-->>VL: allowed=false + exact guardrail reason
    end
```

</details>

---

## 2. How Dynamic LLM Adaptation Works

Instead of hardcoding a single model limit, `src/schemapulse/llm/adapter.py` performs live capability discovery:

1. Probes `LLM_BASE_URL` (default `http://10.210.8.154:8080/v1`).
2. If unreachable, automatically probes `LLM_FALLBACK_BASE_URL` (default `http://127.0.0.1:11434/v1`).
3. Detects backend type (`vllm`, `llama.cpp`, `ollama`, or `openai-compatible`).
4. Queries `/v1/models` and (for Ollama) `/api/show` to read the real context window size.
5. Applies `LLM_TOKEN_MODE`:
   - `unlimited` (default): omits `max_tokens` so the model uses its full context capacity.
   - `auto`: computes a proportional output cap from the detected context window.
   - `fixed`: strictly caps output using `LLM_MAX_TOKENS`.
6. Computes adaptive `chunk_size` and `chunk_overlap` from the context window.
7. Emits an explicit structured log record (`event="llm.adapted"`) for every changed parameter (`active_base_url`, `active_model`, `context_window`, `effective_max_tokens`, `chunk_size`, `chunk_overlap`) so operators can audit every decision.

---

## 3. Core Pillar Breakdown

<details>
<summary>Pillar 1: Automated DB Exploration & Semantic Cataloging</summary>

- `src/schemapulse/core/profiler.py` connects strictly via the read-only pool (`schemapulse_ro` on PostgreSQL) and extracts column types, primary keys, foreign keys, null rates, distinct counts, min/max values, and low-cardinality enum values.
- Sensitive fields (`password_hash`, `tax_ref_no`, `api_key`, etc.) are flagged so their sample values are never profiled or exported in AI contracts.
- Cryptic abbreviations (`lrit_ddp_regular_mst`, `mst_cd`, `txn_frt_inv_hdr`, `inc_lvl_cd`) are scored automatically, enriched with plain-English meanings and business aliases, and indexed into Milvus (or local cosine fallback).
- `POST /schema/context` combines semantic vector similarity with BM25 lexical matching and automatically includes FK-referenced neighbor tables so LLM JOIN paths are never incomplete.

</details>

<details>
<summary>Pillar 2: Production Postgres & Vector Workload Management</summary>

- **Multi-Tenant Isolation (`tenant_manager.py`):** Supports `rls` (PostgreSQL Row-Level Security), `schema` (dedicated `tenant_<id>` namespace), and `filter` (mandatory `sqlglot` AST `tenant_id` injection). Includes a live leak-verification test endpoint (`POST /tenants/verify-isolation`).
- **pgvector & Index Health (`health_monitor.py`):** Reads `pg_stat_user_tables`, `pg_indexes`, `pg_stat_statements`, `pg_stat_activity`, and PgBouncer `SHOW POOLS`. Exposes safe tuning for `hnsw.ef_search` and `ivfflat.probes` with persistent audit history in `tuning_events`.
- **Zero-Downtime Schema Evolution (`migration_manager.py`):** Classifies DDL lock hazards (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`), blocks destructive/table-rewriting statements (`DROP TABLE`, `ALTER COLUMN TYPE`, `ADD COLUMN NOT NULL` without default), recommends expand/contract steps, rewrites `CREATE INDEX` to `CONCURRENTLY` on PostgreSQL, and enforces `lock_timeout` and `statement_timeout`.

</details>

<details>
<summary>Pillar 3: Safe Read-Only Query Sandbox</summary>

- `src/schemapulse/core/sandbox.py` parses SQL with `sqlglot` before execution.
- Rejects multi-statement payloads, non-SELECT roots, mutating/DDL nodes, auth tables (`users`), and sensitive columns (`tax_ref_no`, `password_hash`).
- Injects `tenant_id = '<tenant>'` predicates onto every tenant-scoped table alias referenced inside `SELECT`, `FROM`, and `JOIN` clauses.
- Injects or caps a mandatory `LIMIT`.
- Runs `EXPLAIN (FORMAT JSON)` on PostgreSQL/YugabyteDB (or `EXPLAIN QUERY PLAN` on SQLite) to block excessive cost or large sequential scans before executing read-only.

</details>
