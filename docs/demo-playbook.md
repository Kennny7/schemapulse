# Live Demo Playbook

Use this script for a crisp 8-minute demonstration tying SchemaPulse directly to the topic: **DB Exploration for AI Workflows in Production, and Postgres Usage in Deployments**.

---

## Scene 1: Dynamic Self-Adapting LLM Runtime (1 minute)

Run:

```powershell
uv run schemapulse llm-status
```

**Talking point:** SchemaPulse dynamically probes `http://10.210.8.154:8080/v1`, detects backend capabilities (`llama.cpp`, `vllm`, or `ollama`), switches automatically to local Ollama (`qwen2.5:7b`) if the primary server is offline, adjusts `max_tokens` (`unlimited`), scales chunking sizes to the detected context window, and **logs every single change**.

---

## Scene 2: Automated DB Exploration & Cryptic Legacy Schema Discovery (1.5 minutes)

1. Open the Angular Console (`http://localhost:24200` in Docker or `http://localhost:4200` in dev) -> **Schema Catalog**.
2. Toggle **Show cryptic names only**.
3. Show `lrit_ddp_regular_mst` (`mst_cd`, `hbr_sz_cd`, `ch_dpth_m`, `stat_flg`), `txn_frt_inv_hdr`, and `ref_ctry_iso_lkup` — populated with real **World Port Index** and **World Bank** records.

**Talking point:** Production databases rarely have AI-friendly names. Without automated schema profiling and plain-English cataloging, AI workflows guess nonexistent columns like `ports.country_name` instead of joining `lrit_ddp_regular_mst.iso_ctry_id -> ref_ctry_iso_lkup.ctry_nm`.

---

## Scene 3: Schema Contract Export for Service #3 VeriLoop (1.5 minutes)

1. Open **VeriLoop Contract** (or run `uv run schemapulse context "pending coastal requests for high income countries" --tenant acme_maritime`).
2. Highlight:
   - Exact resolved tables: `portal_coastal_request`, `lrit_ddp_regular_mst`, and FK-closed neighbor `ref_ctry_iso_lkup`.
   - Exact enum values (`PENDING`, `APPROVED`, `IN_TRANSIT`, `CLEARED`, `HOLD`).
   - Exact FK join paths.
   - Blocked sensitive column (`tax_ref_no`).
   - Required tenant filter (`tenant_id = 'acme_maritime'`).
3. Click **Generate Contract** a second time and point out `cache_hit: true`.

---

## Scene 4: Safe Read-Only SQL Sandbox (`sqlglot` AST) (2 minutes)

Open **SQL Sandbox**:

1. Click preset **Safe Join (Cryptic Legacy + Modern Tables)** -> **Validate & Execute**.
   - Show the **AST Rewrite & Guardrails** tab: mandatory `tenant_id = 'acme_maritime'` and `LIMIT 100` injected automatically.
   - Show the **Result Rows** tab: real maritime port names joined with country records.
2. Click **Blocked Destructive DROP TABLE** -> **Validate & Execute** -> blocked before reaching Postgres.
3. Click **Blocked Multi-Statement Injection** -> blocked immediately.
4. Click **Blocked Sensitive Column Access** (`tax_ref_no`) -> blocked immediately.

---

## Scene 5: Production Postgres Operations — Multi-Tenancy, pgvector Health & Zero-Downtime DDL (1.5 minutes)

1. Open **Multi-Tenancy** -> click **Verify Isolation** (`acme_maritime` vs `globex_logistics`). Show `leak_detected: false`, `verdict: PASS` (backed by PostgreSQL RLS policies in Docker mode and AST filters everywhere).
2. Open **Index Health** -> adjust `hnsw.ef_search` or `ivfflat.probes` to show logged workload tuning (alongside `pg_stat_statements`, `VACUUM` bloat checks, and PgBouncer pool saturation in Docker mode).
3. Open **Zero-Downtime DDL**:
   - Click **High-Risk Blocking Column Type Change** -> **Assess Lock Risk** -> `HIGH` (expand/contract plan generated, live execution blocked).
   - Click **Safe Zero-Downtime Nullable Column** -> **Assess Lock Risk** -> `LOW` (safe with `lock_timeout`).

---

## Scene 6: Observability & Audit Logs (0.5 minutes)

1. Open **Live Logs**, filter by `llm.` and `sandbox.` to show structured JSON audit events.
2. Open `http://127.0.0.1:28000/metrics` to show live Prometheus counters (`schemapulse_sandbox_queries_total`, `schemapulse_llm_adaptations_total`).
3. If running `.\scripts\start-full.ps1`, open Kibana (`http://localhost:25601`), Prometheus (`http://localhost:29090`), and Langfuse (`http://localhost:23000`).
