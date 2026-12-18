# SchemaPulse Documentation Index

**Version:** `v0.1.0` | **Topic:** DB Exploration for AI Workflows in Production & Postgres Usage in Deployments | **Role:** Service #2 (AI Database Control Plane & Schema Introspection Service)

Use this map to jump directly to the guide that matches what you need.

| Document | Best For | What It Covers |
|---|---|---|
| [user-guide.md](user-guide.md) | Beginners and non-technical users | Every single command written in full (including `uv run`), setup from zero, CLI and UI basics |
| [services-and-why.md](services-and-why.md) | Presenters and reviewers | Plain-English list of every service, **why** it is used here, and the verified port map |
| [architecture.md](architecture.md) | Engineers and evaluators | Expandable Mermaid, block, and tree diagrams covering all three pillars and VeriLoop integration |
| [demo-playbook.md](demo-playbook.md) | Live presenters | Step-by-step live demo script covering DB exploration, Postgres operations, isolation, and SQL sandboxing |
| [api-reference.md](api-reference.md) | API developers | Complete REST endpoints including `/schema/context` with PowerShell and curl examples |
| [deployment-and-scaling.md](deployment-and-scaling.md) | DevOps and operators | Docker Compose profiles, WSL2 RAM guidance, vLLM GPU mode, horizontal scaling |
| [observability-and-logging.md](observability-and-logging.md) | Operators and auditors | Structured JSON logs, LLM adaptation logs, Prometheus, Langfuse, ELK/Kibana queries |
| [security-and-multi-tenancy.md](security-and-multi-tenancy.md) | Security reviewers | JWT/RBAC auth, PostgreSQL RLS, sqlglot AST sandbox, zero-downtime DDL safety |

## Quick Answers

- **Default API URL:** `http://127.0.0.1:28000`
- **Default Interactive API Docs (Swagger):** `http://127.0.0.1:28000/docs`
- **Default Angular Web Console:** `http://localhost:24200`
- **Default Admin Sign-In (change before exposing publicly):** `admin@schemapulse.local` / `SchemaPulseAdmin!2026`
- **Default Demo Viewer Sign-In:** `demo@schemapulse.local` / `SchemaPulseDemo!2026`
- **Return to main project overview:** [../README.md](../README.md)
