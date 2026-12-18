# SchemaPulse API Reference

Base URL: `http://127.0.0.1:28000`
Interactive OpenAPI / Swagger UI: `http://127.0.0.1:28000/docs`

## Endpoints Overview

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | Liveness probe returning service name and version (`0.1.0`) |
| `GET` | `/ready` | Public | Readiness check across DB, pgvector, YugabyteDB, Milvus, MinIO, Redis, LLM, Langfuse |
| `GET` | `/metrics` | Public | Prometheus exposition metrics |
| `GET` | `/demo/presets` | Public | Built-in live demo questions, SQL sandbox cases, and DDL examples |
| `POST` | `/auth/login` | Public | Exchange email/password for a signed JWT Bearer token |
| `POST` | `/auth/register` | Public | Create a new `viewer` account |
| `GET` | `/auth/me` | Bearer | Return currently authenticated user profile and tenant scope |
| `GET` | `/schema/context` | Public | VeriLoop contract export (query parameters: `question`, `tenant_id`, `top_k`) |
| `POST` | `/schema/context` | Public | VeriLoop contract export (JSON body) |
| `GET` | `/catalog` | Public | List cataloged tables/columns (`?table_name=&cryptic_only=true`) |
| `POST` | `/catalog/discover` | Admin | Trigger LangGraph schema profiling & semantic indexing run |
| `PUT` | `/catalog/{entry_id}` | Admin | Override plain-English description, aliases, or sensitive flag |
| `GET` | `/tenants` | Public | List registered tenants, isolation modes, and row counts |
| `POST` | `/tenants/policy` | Admin | Apply `rls`, `schema`, or `filter` policy for a tenant |
| `POST` | `/tenants/verify-isolation` | Public | Verify tenant A cannot view tenant B records |
| `GET` | `/health/indexes` | Public | pgvector, VACUUM, dead-tuple bloat, slow query, and PgBouncer telemetry |
| `POST` | `/health/tune` | Admin | Update `hnsw.ef_search` and `ivfflat.probes` with audit logging |
| `POST` | `/migrations/assess` | Public | Analyze DDL lock risk and generate expand/contract plan |
| `POST` | `/migrations/execute` | Admin | Safely execute low/medium-risk DDL on AI state tables (supports `dry_run`) |
| `GET` | `/migrations/history` | Public | View assessed and executed migration history |
| `POST` | `/sandbox/query` | Public | Validate (`sqlglot`), inject tenant/LIMIT, EXPLAIN-check, execute read-only SQL |
| `GET` | `/sandbox/audit-logs` | Public | Inspect SQL sandbox allow/block audit trail |
| `GET` | `/llm/status` | Public | Active LLM endpoint, model, context window, token mode, adaptation log |
| `POST` | `/llm/probe` | Admin | Force re-probe of primary and fallback LLM endpoints |
| `POST` | `/llm/configure` | Admin | Override LLM URL, model, token mode (`unlimited`/`auto`/`fixed`), or chunking |
| `POST` | `/seed` | Admin | Re-seed public maritime and country datasets (`?force_download=true`) |
| `GET` | `/logs` | Public | Retrieve structured JSON logs (`?limit=&event_prefix=&level=`) |

## Example 1: `POST /schema/context` (PowerShell)

```powershell
$body = @{
  question = "How many pending coastal clearance requests are bound for ports in high income countries?"
  tenant_id = "acme_maritime"
  top_k = 4
} | ConvertTo-Json

Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:28000/schema/context" -ContentType "application/json" -Body $body | ConvertTo-Json -Depth 6
```

## Example 2: `POST /sandbox/query` (curl)

```bash
curl -X POST http://127.0.0.1:28000/sandbox/query \
  -H "Content-Type: application/json" \
  -d '{
    "sql": "SELECT req_id, vessel_nm, req_status_cd FROM portal_coastal_request WHERE req_status_cd = '\''PENDING'\''",
    "tenant_id": "acme_maritime",
    "limit": 10
  }'
```

## Example 3: Admin Login and Discovery Trigger (PowerShell)

```powershell
$login = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:28000/auth/login" -ContentType "application/json" -Body (@{
  email = "admin@schemapulse.local"
  password = "SchemaPulseAdmin!2026"
} | ConvertTo-Json)

$headers = @{ Authorization = "Bearer $($login.access_token)" }
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:28000/catalog/discover?use_llm=true" -Headers $headers | ConvertTo-Json -Depth 4
```
