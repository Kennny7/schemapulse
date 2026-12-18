# Security, Multi-Tenancy, and Guardrails

## 1. Authentication and RBAC

- Passwords are stored exclusively as **bcrypt** hashes in the `users` table (never plaintext).
- `POST /auth/login` returns a signed **HS256 JWT** containing `sub`, `email`, `role` (`admin` or `viewer`), and `tenant_id`.
- Read-only inspection and live demo queries work without authentication so presenters can test `/schema/context` and `/sandbox/query` smoothly.
- Control-plane mutations (`POST /catalog/discover`, `PUT /catalog/{entry_id}`, `POST /tenants/policy`, `POST /health/tune`, `POST /migrations/execute`, `POST /llm/probe`, `POST /llm/configure`, `POST /seed`) strictly require an `admin` Bearer token.
- Change `JWT_SECRET_KEY`, `ADMIN_PASSWORD`, and `VIEWER_PASSWORD` in `.env` before deploying outside a local machine.

## 2. Multi-Tenant Isolation

SchemaPulse automates three complementary tenant isolation strategies:

1. **PostgreSQL Row-Level Security (`rls`):** Enables `ENABLE ROW LEVEL SECURITY` on `portal_coastal_request`, `txn_frt_inv_hdr`, `ai_chat_traces`, and `ai_doc_embeddings` using `current_setting('app.current_tenant', true)`.
2. **Dedicated Schema (`schema`):** Provisions `tenant_<tenant_id>` schemas for stronger logical isolation.
3. **AST Metadata Filter Injection (`filter`):** Uses `sqlglot` to inject `alias.tenant_id = '<tenant>'` predicates onto every tenant-scoped table inside `SELECT`, `FROM`, and `JOIN` clauses before execution.

## 3. Read-Only SQL Sandbox (`sqlglot`)

Every query submitted to `POST /sandbox/query` or `uv run schemapulse sandbox` must pass:

- Single-statement parse check (blocks stacked injection `; DROP ...`).
- Root AST type whitelist (`Select` or `Union` only).
- Forbidden AST node scan (`Drop`, `Delete`, `Update`, `Insert`, `Alter`, `Create`, `Merge`, `Command`).
- Restricted table blocklist (`users`, `pg_shadow`, `pg_authid`).
- Sensitive column blocklist (`password_hash`, `jwt_secret`, `api_key`, `tax_ref_no`).
- Mandatory `tenant_id` predicate injection and capped `LIMIT`.
- `EXPLAIN (FORMAT JSON)` cost and large sequential-scan rejection on PostgreSQL/YugabyteDB.
- Read-only PostgreSQL role (`schemapulse_ro`), `SET TRANSACTION READ ONLY`, and `statement_timeout`.

## 4. Secret Hygiene

- `.env` and `docs/private/` are strictly listed in `.gitignore`.
- Never place API tokens, PATs, or private passwords inside `.env.example`, code, or public documentation.
