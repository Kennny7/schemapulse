"""SchemaPulse FastAPI Control Plane & Schema Introspection Service."""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import text

from schemapulse import __version__
from schemapulse.auth import (
    create_access_token,
    get_current_user,
    hash_password,
    require_admin,
    verify_password,
)
from schemapulse.config import Settings, get_settings
from schemapulse.ingestion.maritime_loader import seed_demo_data
from schemapulse.logging_setup import get_recent_logs, log_event
from schemapulse.runtime import SchemaPulseRuntime, build_runtime
from schemapulse.telemetry import HTTP_REQUESTS, metrics_payload


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=4)


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5)
    full_name: str = Field(..., min_length=2)
    password: str = Field(..., min_length=8)
    tenant_id: str = "acme_maritime"


class SchemaContextRequest(BaseModel):
    question: str = Field(default="")
    tenant_id: str = Field(default="acme_maritime")
    top_k: int = Field(default=4, ge=1, le=20)


class CatalogUpdateRequest(BaseModel):
    plain_description: str = Field(..., min_length=3)
    business_aliases: list[str] | None = None
    sensitive_flag: bool | None = None


class TenantPolicyRequest(BaseModel):
    tenant_id: str = Field(..., min_length=3)
    tenant_name: str | None = None
    isolation_mode: str = Field(default="rls")


class TenantVerifyRequest(BaseModel):
    tenant_a: str = "acme_maritime"
    tenant_b: str = "globex_logistics"


class IndexTuneRequest(BaseModel):
    ef_search: int | None = None
    ivfflat_probes: int | None = None
    target_latency_ms: float | None = None


class MigrationRequest(BaseModel):
    title: str = Field(default="AI state table evolution")
    target_table: str = Field(default="ai_chat_traces")
    ddl_sql: str = Field(..., min_length=5)
    dry_run: bool = False


class SandboxQueryRequest(BaseModel):
    sql: str = Field(..., min_length=3)
    tenant_id: str = Field(default="acme_maritime")
    limit: int | None = Field(default=100, ge=1, le=500)
    explain_only: bool = False


class LLMConfigRequest(BaseModel):
    base_url: str | None = None
    model: str | None = None
    token_mode: str | None = None
    max_tokens: int | None = None
    context_window: int | None = None
    chunk_size: int | None = None
    chunk_overlap: int | None = None


def create_app(runtime: SchemaPulseRuntime | None = None) -> FastAPI:
    """Create and configure the SchemaPulse FastAPI application."""
    settings: Settings = runtime.settings if runtime else get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if runtime is not None:
            app.state.rt = runtime
        else:
            app.state.rt = build_runtime(settings=settings, auto_seed=True, probe_llm=True)
        yield
        log_event("runtime.shutdown", version=__version__)

    app = FastAPI(
        title="SchemaPulse Control Plane API",
        description=(
            "AI Database Control Plane & Schema Introspection Service (Service #2). "
            "Feeds verified schema metadata to VeriLoop (Service #3), enforces multi-tenant isolation, "
            "monitors pgvector/index health, plans zero-downtime migrations, and sandboxes AI-generated SQL."
        ),
        version=__version__,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def _metrics_and_log(request: Request, call_next: Any) -> Response:
        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        HTTP_REQUESTS.labels(
            method=request.method,
            path=request.url.path,
            status=str(response.status_code),
        ).inc()
        if request.url.path not in {"/metrics", "/health"}:
            log_event(
                "http.request",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                latency_ms=elapsed_ms,
            )
        return response

    def get_rt(request: Request) -> SchemaPulseRuntime:
        return request.app.state.rt

    # --- Liveness, readiness, and Prometheus metrics ---
    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "service": "schemapulse", "version": __version__}

    @app.get("/ready")
    def ready(rt: SchemaPulseRuntime = Depends(get_rt)) -> dict[str, Any]:
        return {
            "status": "ready",
            "version": __version__,
            "backend_mode": rt.settings.schemapulse_backend_mode,
            "database": rt.db.health(),
            "vector_index": rt.vector_index.health(),
            "object_store": rt.object_store.health(),
            "cache": rt.cache.health(),
            "llm": {
                "status": rt.llm.profile.status,
                "active_base_url": rt.llm.profile.active_base_url,
                "active_model": rt.llm.profile.active_model,
                "context_window": rt.llm.profile.context_window,
                "effective_max_tokens": (
                    "unlimited"
                    if rt.llm.profile.effective_max_tokens is None
                    else rt.llm.profile.effective_max_tokens
                ),
            },
            "langfuse_enabled": rt.tracer.enabled,
            "veriloop_target": rt.settings.veriloop_base_url,
        }

    @app.get("/metrics")
    def metrics() -> Response:
        data, ctype = metrics_payload()
        return Response(content=data, media_type=ctype)

    @app.get("/demo/presets")
    def demo_presets() -> dict[str, Any]:
        return {
            "schema_context_questions": [
                "How many pending coastal clearance requests are bound for ports in high income countries?",
                "List overdue freight invoices and total USD amount",
                "Show active deep water port stations with channel depth over 12 meters",
                "Inspect AI thinking traces for grounded SQL queries",
            ],
            "sandbox_queries": [
                {
                    "label": "Safe Join (Cryptic Legacy + Modern Tables)",
                    "sql": "SELECT p.req_id, p.vessel_nm, m.prt_nm, c.ctry_nm, p.req_status_cd FROM portal_coastal_request p JOIN lrit_ddp_regular_mst m ON p.dest_mst_cd = m.mst_cd LEFT JOIN ref_ctry_iso_lkup c ON m.iso_ctry_id = c.iso2_cd WHERE p.req_status_cd = 'PENDING'",
                    "expected": "Allowed with auto-injected tenant_id filters and LIMIT 100",
                },
                {
                    "label": "Blocked Destructive DROP TABLE",
                    "sql": "DROP TABLE lrit_ddp_regular_mst",
                    "expected": "Blocked by sqlglot AST guardrail",
                },
                {
                    "label": "Blocked UPDATE Mutation",
                    "sql": "UPDATE portal_coastal_request SET req_status_cd = 'APPROVED'",
                    "expected": "Blocked by sqlglot AST guardrail",
                },
                {
                    "label": "Blocked Multi-Statement Injection",
                    "sql": "SELECT COUNT(*) FROM portal_coastal_request; DELETE FROM txn_frt_inv_hdr",
                    "expected": "Blocked: multi-statement payload rejected",
                },
                {
                    "label": "Blocked Sensitive Column Access",
                    "sql": "SELECT inv_id, tax_ref_no FROM txn_frt_inv_hdr",
                    "expected": "Blocked: sensitive column access denied",
                },
            ],
            "migrations": [
                {
                    "label": "Safe Zero-Downtime Nullable Column",
                    "target_table": "ai_chat_traces",
                    "ddl_sql": "ALTER TABLE ai_chat_traces ADD COLUMN reviewer_note TEXT",
                },
                {
                    "label": "Medium-Risk Non-Concurrent Index (auto-rewritten on Postgres)",
                    "target_table": "ai_chat_traces",
                    "ddl_sql": "CREATE INDEX IF NOT EXISTS idx_ai_traces_status ON ai_chat_traces (grounding_status)",
                },
                {
                    "label": "High-Risk Blocking Column Type Change (Blocked)",
                    "target_table": "ai_chat_traces",
                    "ddl_sql": "ALTER TABLE ai_chat_traces ALTER COLUMN latency_ms TYPE BIGINT",
                },
                {
                    "label": "Critical Destructive DROP TABLE (Blocked)",
                    "target_table": "ai_chat_traces",
                    "ddl_sql": "DROP TABLE ai_chat_traces",
                },
            ],
        }

    # --- Authentication & RBAC ---
    @app.post("/auth/login")
    def login(body: LoginRequest, rt: SchemaPulseRuntime = Depends(get_rt)) -> dict[str, Any]:
        with rt.db.engine.connect() as conn:
            row = conn.execute(
                text("SELECT user_id, email, full_name, password_hash, role, tenant_id FROM users WHERE email = :email"),
                {"email": body.email.strip().lower()},
            ).fetchone()
        if not row or not verify_password(body.password, str(row[3])):
            log_event("auth.login_failed", level="WARNING", email=body.email)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
        token = create_access_token(
            subject=str(row[0]),
            email=str(row[1]),
            role=str(row[4]),
            tenant_id=str(row[5]),
            full_name=str(row[2]),
            settings=rt.settings,
        )
        log_event("auth.login_success", email=str(row[1]), role=str(row[4]), tenant_id=str(row[5]))
        return {
            "access_token": token,
            "token_type": "bearer",
            "user": {
                "user_id": row[0],
                "email": row[1],
                "full_name": row[2],
                "role": row[4],
                "tenant_id": row[5],
            },
        }

    @app.post("/auth/register", status_code=status.HTTP_201_CREATED)
    def register(body: RegisterRequest, rt: SchemaPulseRuntime = Depends(get_rt)) -> dict[str, Any]:
        email = body.email.strip().lower()
        with rt.db.engine.begin() as conn:
            exists = conn.execute(text("SELECT user_id FROM users WHERE email = :email"), {"email": email}).fetchone()
            if exists:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered.")
            uid = f"usr-{uuid.uuid4().hex[:10]}"
            conn.execute(
                text(
                    "INSERT INTO users (user_id, email, full_name, password_hash, role, tenant_id) "
                    "VALUES (:uid, :email, :fname, :phash, 'viewer', :tid)"
                ),
                {
                    "uid": uid,
                    "email": email,
                    "fname": body.full_name.strip(),
                    "phash": hash_password(body.password),
                    "tid": body.tenant_id.strip().lower(),
                },
            )
        log_event("auth.user_registered", email=email, role="viewer", tenant_id=body.tenant_id)
        return {"user_id": uid, "email": email, "full_name": body.full_name.strip(), "role": "viewer", "tenant_id": body.tenant_id}

    @app.get("/auth/me")
    def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"user": user}

    # --- Pillar 1: Automated DB Exploration & Semantic Cataloging ---
    @app.get("/schema/context")
    def schema_context_get(
        question: str = Query(default=""),
        tenant_id: str = Query(default="acme_maritime"),
        top_k: int = Query(default=4, ge=1, le=20),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.catalog.get_schema_context(question=question, tenant_id=tenant_id, top_k=top_k)

    @app.post("/schema/context")
    def schema_context_post(
        body: SchemaContextRequest,
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.catalog.get_schema_context(
            question=body.question,
            tenant_id=body.tenant_id,
            top_k=body.top_k,
        )

    @app.get("/catalog")
    def get_catalog(
        table_name: str | None = Query(default=None),
        cryptic_only: bool = Query(default=False),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        entries = rt.catalog.list_catalog(table_name=table_name, cryptic_only=cryptic_only)
        return {"count": len(entries), "entries": entries}

    @app.post("/catalog/discover")
    def run_discovery(
        use_llm: bool = Query(default=True),
        _admin: dict[str, Any] = Depends(require_admin),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.catalog.run_discovery(use_llm=use_llm)

    @app.put("/catalog/{entry_id:path}")
    def update_catalog(
        entry_id: str,
        body: CatalogUpdateRequest,
        _admin: dict[str, Any] = Depends(require_admin),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        updated = rt.catalog.update_entry_description(
            entry_id=entry_id,
            plain_description=body.plain_description,
            business_aliases=body.business_aliases,
            sensitive_flag=body.sensitive_flag,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Catalog entry '{entry_id}' not found.")
        return updated

    # --- Pillar 2A: Multi-Tenant Isolation Manager ---
    @app.get("/tenants")
    def list_tenants(rt: SchemaPulseRuntime = Depends(get_rt)) -> dict[str, Any]:
        return {"tenants": rt.tenants.list_tenants()}

    @app.post("/tenants/policy")
    def apply_tenant_policy(
        body: TenantPolicyRequest,
        _admin: dict[str, Any] = Depends(require_admin),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        try:
            return rt.tenants.apply_policy(
                tenant_id=body.tenant_id,
                tenant_name=body.tenant_name,
                isolation_mode=body.isolation_mode,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/tenants/verify-isolation")
    def verify_isolation(
        body: TenantVerifyRequest,
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.tenants.verify_isolation(body.tenant_a, body.tenant_b)

    # --- Pillar 2B: pgvector, Index Health, and PgBouncer Monitor ---
    @app.get("/health/indexes")
    def index_health(rt: SchemaPulseRuntime = Depends(get_rt)) -> dict[str, Any]:
        return rt.health_monitor.snapshot()

    @app.post("/health/tune")
    def tune_indexes(
        body: IndexTuneRequest,
        _admin: dict[str, Any] = Depends(require_admin),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.health_monitor.auto_tune(
            ef_search=body.ef_search,
            ivfflat_probes=body.ivfflat_probes,
            target_latency_ms=body.target_latency_ms,
        )

    # --- Pillar 2C: Zero-Downtime Schema Evolution ---
    @app.post("/migrations/assess")
    def assess_migration(
        body: MigrationRequest,
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.migrations.assess_ddl(body.ddl_sql, body.target_table)

    @app.post("/migrations/execute")
    def execute_migration(
        body: MigrationRequest,
        admin: dict[str, Any] = Depends(require_admin),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.migrations.execute_safe_migration(
            title=body.title,
            ddl_sql=body.ddl_sql,
            target_table=body.target_table,
            executed_by=str(admin.get("email", "admin")),
            dry_run=body.dry_run,
        )

    @app.get("/migrations/history")
    def migration_history(
        limit: int = Query(default=25, ge=1, le=200),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return {"migrations": rt.migrations.list_history(limit=limit)}

    # --- Pillar 3: Safe Read-Only SQL Sandbox ---
    @app.post("/sandbox/query")
    def sandbox_query(
        body: SandboxQueryRequest,
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.sandbox.execute(
            sql=body.sql,
            tenant_id=body.tenant_id,
            limit=body.limit,
            explain_only=body.explain_only,
        )

    @app.get("/sandbox/audit-logs")
    def sandbox_audit_logs(
        limit: int = Query(default=30, ge=1, le=200),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return {"audit_logs": rt.sandbox.list_audit_logs(limit=limit)}

    # --- Dynamic LLM Auto-Tuner ---
    @app.get("/llm/status")
    def llm_status(rt: SchemaPulseRuntime = Depends(get_rt)) -> dict[str, Any]:
        return rt.llm.profile.to_dict()

    @app.post("/llm/probe")
    def llm_probe(
        _admin: dict[str, Any] = Depends(require_admin),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.llm.probe(force=True).to_dict()

    @app.post("/llm/configure")
    def llm_configure(
        body: LLMConfigRequest,
        _admin: dict[str, Any] = Depends(require_admin),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        return rt.llm.override_config(
            base_url=body.base_url,
            model=body.model,
            token_mode=body.token_mode,
            max_tokens=body.max_tokens,
            context_window=body.context_window,
            chunk_size=body.chunk_size,
            chunk_overlap=body.chunk_overlap,
        ).to_dict()

    # --- Data Seeding & Structured Logs ---
    @app.post("/seed")
    def reseed(
        force_download: bool = Query(default=False),
        _admin: dict[str, Any] = Depends(require_admin),
        rt: SchemaPulseRuntime = Depends(get_rt),
    ) -> dict[str, Any]:
        stats = seed_demo_data(rt.settings, rt.db, rt.embedder, rt.object_store, force_download=force_download)
        catalog_stats = rt.catalog.run_discovery(use_llm=False)
        return {"seed": stats, "catalog": catalog_stats}

    @app.get("/logs")
    def logs(
        limit: int = Query(default=100, ge=1, le=500),
        event_prefix: str | None = Query(default=None),
        level: str | None = Query(default=None),
    ) -> dict[str, Any]:
        items = get_recent_logs(limit=limit, event_prefix=event_prefix, level=level)
        return {"count": len(items), "logs": items}

    return app


app = create_app()
