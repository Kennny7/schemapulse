<div align="center">
  <img src="assets/schemapulse-icon.svg" alt="SchemaPulse Icon" width="84" height="84" />
  <h1>SchemaPulse</h1>
  <p><strong>AI Database Control Plane, Postgres Health &amp; Read-Only SQL Sandbox</strong></p>
  <p>
    <a href="docs/user-guide.md">User Guide</a> &bull;
    <a href="https://github.com/Kennny7/evalgrid">EvalGrid</a> &bull;
    <a href="https://github.com/Kennny7/veriloop">VeriLoop</a> &bull;
    <a href="LICENSE">MIT License</a>
  </p>
</div>

**Version:** `v0.1.0` | **License:** MIT | **Topic:** DB Exploration for AI Workflows in Production & Postgres Usage in Deployments | **Role:** Service #2 (AI Database Control Plane & Schema Introspection Service) | **Stack:** FastAPI, psycopg3, SQLAlchemy, sqlglot, LangGraph, PostgreSQL (pgvector), PgBouncer, YugabyteDB, Milvus, MinIO, Redis, Prometheus, Langfuse, ELK, Angular

SchemaPulse is the foundation and runtime control plane for AI database workflows. While **VeriLoop (Service #3)** executes real-time queries and checks answers for hallucinations, **SchemaPulse (Service #2)** discovers what lives inside your production databases, translates cryptic legacy names into plain English, enforces multi-tenant isolation, tunes Postgres/pgvector performance, validates DDL migrations, and sandboxes every AI-generated SQL query before it touches live data.

This README contains zero emojis and uses expandable sections so diagrams and structures stay readable.

---

## Quick Start (3 Steps)

If you are new to Python, `uv`, or Docker, follow the complete beginner walkthrough in [docs/user-guide.md](docs/user-guide.md) (every single command is written out in full, including `uv run`).

### Option A: Zero-Docker Local Mode (Fastest for Demo and Testing)

```powershell
# 1. Install dependencies into a local virtual environment
uv sync --dev

# 2. Download real World Bank + World Port Index maritime data and seed local DB
uv run schemapulse seed --force-download

# 3. Start the SchemaPulse API server on port 28000
uv run schemapulse serve
```

Open `http://127.0.0.1:28000/docs` for the interactive Swagger API explorer.

### Option B: Full Scalable Docker Stack

```powershell
# Core stack (PostgreSQL+pgvector, PgBouncer, YugabyteDB, Redis, MinIO, etcd, Milvus, API, Angular UI)
.\scripts\start-core.ps1

# Full stack adding Prometheus, Langfuse LLM tracing, and ELK (Elasticsearch, Logstash, Kibana)
.\scripts\start-full.ps1
```

Open `http://localhost:24200` for the SchemaPulse Angular Control Plane and Auth Console.

---

## Expandable Architecture Overview

<details>
<summary>Unified Service Flow Diagram (Mermaid): SchemaPulse (#2) feeding VeriLoop (#3)</summary>

```mermaid
flowchart LR
    U[User / Presenter / App] --> UI[Angular Console :24200]
    U --> VLOOP[VeriLoop Service #3 :18000]
    UI --> API[SchemaPulse FastAPI :28000]
    VLOOP -->|1. POST /schema/context| API
    VLOOP -->|2. POST /sandbox/query| API

    API --> LG[LangGraph Cataloging Graph]
    LG --> PROF[Schema & Sample Profiler]
    PROF --> PG[(PostgreSQL + pgvector :25432)]
    PROF --> YB[(YugabyteDB YSQL :25435)]
    LG --> LLM[Dynamic LLM Adapter<br/>Primary 10.210.8.154 -> Ollama Fallback]
    LG --> MIL[(Milvus Dictionary Index :29530)]
    LG --> MIN[(MinIO Artifacts :29000)]

    API --> PGB[PgBouncer Pooler :26432]
    PGB --> PG
    API --> RED[(Redis Cache :26379)]
    API --> SBX[sqlglot AST Read-Only Sandbox]
    SBX --> PG

    API --> PROM[Prometheus :29090]
    API --> LF[Langfuse Traces :23000]
    API --> LS[Logstash :25000]
    LS --> ES[(Elasticsearch :29200)]
    ES --> KB[Kibana :25601]
```

</details>

<details>
<summary>Block Architecture Breakdown</summary>

```text
+-----------------------------------------------------------------------------+
|                           CLIENT & INTEGRATION LAYER                        |
|  Angular Console (:24200) | CLI (uv run schemapulse) | VeriLoop #3 (:18000) |
+-----------------------------------------------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
|                     SCHEMAPULSE CONTROL PLANE (:28000)                      |
|     FastAPI + JWT/RBAC Auth + Structured JSON Logs + Prometheus /metrics    |
|                                                                             |
|  [1. Semantic Catalog]    [2. Workload & Tenant Ops]   [3. SQL Sandbox]     |
|   - Read-only Profiler     - RLS / Schema / Filter      - sqlglot AST check |
|   - Cryptic Name Scorer    - pgvector HNSW/IVFFlat      - Tenant injection  |
|   - LangGraph Enrichment   - PgBouncer Pool Monitor     - LIMIT enforcement |
|   - /schema/context API    - Zero-Downtime DDL Planner  - EXPLAIN cost gate |
|                                                                             |
|  [Dynamic LLM Auto-Tuner]: Primary -> Fallback, context probe, token-mode   |
+-----------------------------------------------------------------------------+
            |                            |                            |
            v                            v                            v
+-----------------------+    +-----------------------+    +-------------------+
|     DATA LAYER        |    |     MODEL LAYER       |    |   OBSERVABILITY   |
| PostgreSQL 16  :25432 |    | 10.210.8.154 (vLLM/   |    | Prometheus :29090 |
| PgBouncer      :26432 |    |   llama.cpp primary)  |    | Langfuse   :23000 |
| YugabyteDB     :25435 |    | Ollama qwen2.5:7b     |    | Logstash   :25000 |
| Milvus Vector  :29530 |    |   (auto fallback)     |    | Elastic    :29200 |
| MinIO Objects  :29000 |    | nomic-embed-text      |    | Kibana     :25601 |
| Redis Cache    :26379 |    | vLLM GPU profile:28088|    | JSONL Ring Buffer |
+-----------------------+    +-----------------------+    +-------------------+
```

</details>

<details>
<summary>Project Directory Tree</summary>

```text
SchemaPulse/
|-- README.md                           # Entry point with links to all guides
|-- LICENSE                             # MIT License
|-- pyproject.toml                      # uv metadata, dependencies, CLI entrypoint, Ruff & Pytest
|-- uv.lock                             # Reproducible locked dependency graph
|-- Dockerfile                          # Multi-stage FastAPI container
|-- docker-compose.yml                  # Scalable stack (core, monitoring, langfuse, elk, gpu)
|-- .env.example                        # Safe environment template (no secrets)
|-- .github/workflows/
|   |-- ci.yml                          # Lint, tests, Angular build, and Docker Compose validation
|   `-- release.yml                     # Tag-triggered v* release, wheel, binary, GHCR image
|-- data/seed/                          # Cached World Bank + World Port Index (NGA Pub 150) JSON
|-- infra/
|   |-- postgres/init-schemapulse.sql   # pgvector, pg_stat_statements, RLS policies, demo tables
|   |-- yugabyte/init-yugabyte.sql      # Distributed YSQL fleet and berth tables
|   |-- prometheus/prometheus.yml       # Prometheus scrape configuration
|   |-- logstash/pipeline/              # Logstash HTTP/Beats -> Elasticsearch pipeline
|   `-- kibana/README.md                # Kibana data view and KQL filter guide
|-- scripts/
|   |-- download_dataset.py             # Fetches real public maritime & country datasets
|   |-- build_executable.py             # Compiles standalone CLI executable via PyInstaller
|   |-- start-core.ps1                  # Starts core Docker stack on Windows
|   |-- start-full.ps1                  # Starts core + Prometheus + Langfuse + ELK
|   `-- stop-stack.ps1                  # Stops containers cleanly while keeping volumes
|-- src/schemapulse/
|   |-- __init__.py                     # Package version (0.1.0)
|   |-- config.py                       # Pydantic Settings loader
|   |-- logging_setup.py                # Structured JSON logger + ring buffer + Logstash shipper
|   |-- telemetry.py                    # Prometheus metrics + optional Langfuse v2 tracer
|   |-- auth.py                         # bcrypt hashing, JWT issuance, RBAC guards
|   |-- runtime.py                      # Wires all subsystems for API and CLI
|   |-- cli.py                          # Typer CLI (uv run schemapulse ...)
|   |-- llm/adapter.py                  # Dynamic LLM prober, fallback router & logged auto-tuner
|   |-- storage/                        # database, embeddings, vector_index, object_store, cache
|   |-- ingestion/maritime_loader.py    # Seeds cryptic legacy & modern tables from real data
|   |-- core/                           # profiler, catalog_graph, tenant_manager, health_monitor,
|   |                                   # migration_manager, sandbox (sqlglot AST)
|   `-- api/app.py                      # FastAPI REST endpoints including /schema/context
|-- frontend/                           # Angular 22 open-source live demo & auth console
|-- tests/test_schemapulse.py           # Automated unit & integration tests (Pytest)
`-- docs/                               # Plain-English documentation suite (no emojis)
```

</details>

---

## Documentation Directory

| Guide | Audience | Summary |
|---|---|---|
| [docs/index.md](docs/index.md) | Everyone | Navigation map and quick answers |
| [docs/user-guide.md](docs/user-guide.md) | Beginners and non-technical users | Every single command written in full (never omits `uv run`) |
| [docs/services-and-why.md](docs/services-and-why.md) | Presenters and reviewers | What each service does, **why** it is used, and verified port map |
| [docs/architecture.md](docs/architecture.md) | Engineers and evaluators | Deep dive into all three core pillars and VeriLoop integration |
| [docs/demo-playbook.md](docs/demo-playbook.md) | Live presenters | Step-by-step demonstration script showing live outputs |
| [docs/api-reference.md](docs/api-reference.md) | Integrators | Full REST API contract including `/schema/context` with examples |
| [docs/deployment-and-scaling.md](docs/deployment-and-scaling.md) | DevOps and scaling | Docker profiles, port separation from VeriLoop, RAM sizing, vLLM GPU |
| [docs/observability-and-logging.md](docs/observability-and-logging.md) | Operators and auditors | JSON logs, LLM auto-adaptation logs, ELK, Langfuse, Prometheus |
| [docs/security-and-multi-tenancy.md](docs/security-and-multi-tenancy.md) | Security reviewers | JWT/RBAC, RLS policies, sqlglot AST sandbox, zero-downtime DDL |

---

## License

MIT License. See [LICENSE](LICENSE).
