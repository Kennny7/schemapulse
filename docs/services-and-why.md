# Services Used in SchemaPulse and Why

This document explains every component in plain English: what it does, **why** it is included in SchemaPulse, and which port it uses. All host ports were checked against occupied Windows ports and VeriLoop (Service #3) ports before writing `docker-compose.yml`.

## Core Services

| Service / Tool | What It Does | Why It Is Used Here | Host Port |
|---|---|---|---|
| **FastAPI** | Python web API framework | Serves high-speed async REST endpoints, Swagger docs (`/docs`), and the `/schema/context` contract for VeriLoop | `28000` |
| **psycopg3 + SQLAlchemy** | PostgreSQL driver and ORM | Provides async-capable database pools, strict least-privilege read-only connections, and SQLite zero-Docker fallback | - |
| **sqlglot** | SQL parser and AST analyzer | Inspects generated SQL safely before execution to block `DROP`/`UPDATE`/`DELETE`, reject multi-statements, inject `tenant_id` filters, and enforce `LIMIT` | - |
| **uv + pyproject.toml** | Python package and environment manager | Installs reproducible, lockfile-pinned (`uv.lock`) dependencies in seconds instead of slow legacy `pip` installs | - |
| **PostgreSQL 16 + pgvector** | Production relational DB with vector search | Demonstrates real `pg_catalog` introspection, Row-Level Security (RLS), `pg_stat_statements`, HNSW/IVFFlat tuning, and `EXPLAIN (FORMAT JSON)` cost checks | `25432` |
| **PgBouncer** | Lightweight connection pooler | Prevents AI agent bursts from exhausting Postgres connections; exposes live `SHOW POOLS` saturation metrics | `26432` |
| **YugabyteDB** | Distributed PostgreSQL-compatible SQL DB | Proves SchemaPulse can introspect multiple distinct production SQL engines across a fleet | `25435` (YSQL), `27000` (Master UI), `29002` (TServer UI) |
| **Milvus Standalone** | Scalable HNSW vector database | Stores plain-English embeddings of tables and columns so natural-language queries find cryptic legacy tables fast | `29530` (gRPC), `29091` (Metrics) |
| **etcd** | Key-value metadata store | Required internal coordination service for Milvus Standalone | Internal only |
| **MinIO** | S3-compatible object storage | Stores raw public datasets, schema contract snapshots, and executed zero-downtime migration plans | `29000` (S3 API), `29001` (Console) |
| **Redis 7.4** | In-memory cache | Caches `/schema/context` responses and avoids repeated expensive vector/database lookups on repeated queries | `26379` |
| **LangGraph** | Stateful AI workflow orchestrator | Coordinates schema profiling, cryptic name enrichment, vector indexing, and contract snapshots as clear, observable steps | - |
| **Angular 22** | Open-source web application framework | Provides a clean, auth-protected live demo console for non-technical viewers and admins | `24200` (Docker) / `4200` (dev) |

## Optional Scalable Observability and LLM Profiles

| Service / Tool | What It Does | Why It Is Used Here | Profile | Host Port |
|---|---|---|---|---|
| **Prometheus** | Time-series metrics scraper | Collects live counters for blocked SQL queries, LLM adaptations, cataloged tables, and latency histograms | `monitoring`, `full` | `29090` |
| **Langfuse v2** | LLM and workflow tracing UI | Traces LangGraph cataloging runs and LLM enrichment calls with inputs, outputs, and latencies | `langfuse`, `full` | `23000` |
| **Elasticsearch** | Searchable log storage engine | Stores structured JSON events for instant search and auditing | `elk`, `full` | `29200` |
| **Logstash** | Log ingestion pipeline | Receives JSON logs over HTTP (`25000`) or Beats (`25044`) and writes indexed records into Elasticsearch | `elk`, `full` | `25000`, `25044` |
| **Kibana** | Log visualization dashboard | Lets presenters filter live `llm.adapted`, `sandbox.blocked`, and `migration.*` events in a browser | `elk`, `full` | `25601` |
| **vLLM** | High-throughput GPU LLM server | Optional OpenAI-compatible self-hosted LLM server when an NVIDIA GPU is available | `gpu` | `28088` |
| **Ollama (Host)** | Local laptop LLM and embedding server | Provides `nomic-embed-text:latest` embeddings and automatic `qwen2.5:7b` LLM fallback when `10.210.8.154` is offline | Host | `11434` |

## Why Zero Port Collisions Matter

On the development workstation:
- Local PostgreSQL instances already listen on `5432`, `5433`, and `5434`.
- `smart-committer` uses `8000`.
- Host Ollama uses `11434`.
- **VeriLoop (Service #3)** uses the `1xxxx` block (`13000`, `14200`, `15000`, `15044`, `15435`, `15601`, `16379`, `17000`, `18000`, `19000`–`19002`, `19091`, `19200`, `19530`).
- **SchemaPulse (Service #2)** uses the `2xxxx` block (`23000`, `24200`, `25000`, `25044`, `25432`, `25435`, `25601`, `26379`, `26432`, `27000`, `28000`, `28088`, `29000`–`29002`, `29090`, `29091`, `29200`, `29530`).

Both microservices can run simultaneously on the same computer with zero conflict.
