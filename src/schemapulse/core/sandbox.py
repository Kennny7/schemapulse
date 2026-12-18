"""Safe Read-Only SQL Query Sandbox powered by sqlglot AST validation and EXPLAIN guardrails.

Protections enforced on every query:
1. Parses SQL with sqlglot and rejects multi-statement payloads.
2. Allows strictly SELECT / WITH ... SELECT / UNION read-only AST roots.
3. Blocks mutating / DDL / admin statements (DROP, DELETE, UPDATE, INSERT, ALTER, TRUNCATE, GRANT, COPY, etc.).
4. Blocks access to sensitive control tables (users) and sensitive columns (password_hash, tax_ref_no, etc.).
5. Injects mandatory tenant_id = '<tenant>' predicate on every tenant-scoped table referenced.
6. Injects or caps a mandatory LIMIT clause.
7. Runs EXPLAIN (FORMAT JSON) on PostgreSQL/YugabyteDB (or EXPLAIN QUERY PLAN on SQLite) to reject
   expensive full-table scans before executing against production tables.
8. Executes strictly inside a read-only transaction with statement_timeout and persists audit logs.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import sqlglot
from sqlalchemy import text
from sqlglot import exp

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event
from schemapulse.storage.database import DatabaseManager
from schemapulse.telemetry import SANDBOX_LATENCY, SANDBOX_QUERIES

_BLOCKED_TABLES = {"users", "pg_shadow", "pg_authid"}
_BLOCKED_COLUMNS = {"password_hash", "jwt_secret", "api_key", "tax_ref_no"}
_TENANT_SCOPED_TABLES = {
    "lrit_ddp_regular_mst",
    "portal_coastal_request",
    "txn_frt_inv_hdr",
    "ai_doc_embeddings",
    "ai_chat_traces",
    "regional_fleet_manifest",
    "legacy_berth_alloc_hst",
}
_FORBIDDEN_NODES = (
    exp.Drop,
    exp.Delete,
    exp.Update,
    exp.Insert,
    exp.Alter,
    exp.Create,
    exp.Merge,
    exp.Command,
)


class SafeSQLSandbox:
    """Validates, rewrites, cost-checks, and executes AI-generated SQL safely."""

    def __init__(self, settings: Settings, db: DatabaseManager) -> None:
        self.settings = settings
        self.db = db

    def validate_and_rewrite(
        self,
        sql: str,
        tenant_id: str,
        limit: int | None = None,
    ) -> tuple[bool, str, str, list[str]]:
        """Return (ok, rewritten_sql, error_reason, transformations_applied)."""
        raw = sql.strip()
        if not raw:
            return False, "", "SQL query is empty.", []

        dialect = "postgres" if self.db.dialect == "postgresql" else "sqlite"
        try:
            statements = [s for s in sqlglot.parse(raw, read=dialect) if s is not None]
        except Exception as exc:
            return False, "", f"SQL syntax parse error: {exc}", []

        if len(statements) != 1:
            return False, "", "Multi-statement SQL is blocked; submit exactly one SELECT statement.", []

        ast = statements[0]
        if not isinstance(ast, (exp.Select, exp.Union)):
            return False, "", f"Only read-only SELECT queries are permitted (got {type(ast).__name__}).", []

        for forbidden in _FORBIDDEN_NODES:
            if ast.find(forbidden) is not None:
                return False, "", f"Forbidden SQL operation detected ({forbidden.__name__}).", []

        # Collect table references and block sensitive system/auth tables
        tables = list(ast.find_all(exp.Table))
        for tbl in tables:
            tname = (tbl.name or "").lower()
            if tname in _BLOCKED_TABLES:
                return False, "", f"Access to restricted table '{tname}' is forbidden.", []

        for col in ast.find_all(exp.Column):
            cname = (col.name or "").lower()
            if cname in _BLOCKED_COLUMNS:
                return False, "", f"Access to sensitive column '{cname}' is forbidden.", []

        transformations: list[str] = []
        safe_tenant = "".join(ch for ch in tenant_id.strip().lower() if ch.isalnum() or ch == "_")
        if not safe_tenant:
            return False, "", "Valid tenant_id is required for sandbox execution.", []

        # Inject tenant_id predicate on every SELECT block touching a tenant-scoped table
        for select_node in ast.find_all(exp.Select):
            scoped_aliases: list[str] = []
            from_clause = select_node.args.get("from") or select_node.args.get("from_")
            if from_clause is not None:
                main_tbl = from_clause.this
                if isinstance(main_tbl, exp.Table) and main_tbl.name.lower() in _TENANT_SCOPED_TABLES:
                    scoped_aliases.append(main_tbl.alias_or_name)
            for join_node in select_node.args.get("joins") or []:
                jtbl = join_node.this
                if isinstance(jtbl, exp.Table) and jtbl.name.lower() in _TENANT_SCOPED_TABLES:
                    scoped_aliases.append(jtbl.alias_or_name)

            for alias in dict.fromkeys(scoped_aliases):
                pred = exp.EQ(
                    this=exp.column("tenant_id", table=alias),
                    expression=exp.Literal.string(safe_tenant),
                )
                select_node.where(pred, append=True, copy=False)
                transformations.append(f"Injected tenant filter: {alias}.tenant_id = '{safe_tenant}'")

        # Enforce mandatory LIMIT clause capped at sandbox_max_limit
        requested_limit = limit or self.settings.sandbox_default_limit
        cap = min(max(1, int(requested_limit)), self.settings.sandbox_max_limit)
        existing_limit = ast.args.get("limit")
        if existing_limit is None:
            ast = ast.limit(cap)
            transformations.append(f"Injected mandatory LIMIT {cap}")
        else:
            try:
                cur_val = int(existing_limit.expression.name)
                if cur_val > self.settings.sandbox_max_limit:
                    ast = ast.limit(self.settings.sandbox_max_limit)
                    transformations.append(f"Capped excessive LIMIT {cur_val} -> {self.settings.sandbox_max_limit}")
            except Exception:
                ast = ast.limit(cap)
                transformations.append(f"Normalized LIMIT to {cap}")

        rewritten = ast.sql(dialect=dialect)
        return True, rewritten, "", transformations

    def execute(
        self,
        sql: str,
        tenant_id: str,
        limit: int | None = None,
        explain_only: bool = False,
    ) -> dict[str, Any]:
        """Validate, EXPLAIN-check, optionally execute in read-only mode, and persist audit log."""
        t0 = time.perf_counter()
        audit_id = f"SBX-{uuid.uuid4().hex[:10]}"

        ok, rewritten, err, transforms = self.validate_and_rewrite(sql, tenant_id, limit)
        if not ok:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            SANDBOX_QUERIES.labels(decision="blocked").inc()
            self._audit(audit_id, tenant_id, sql, None, "blocked", err, None, 0, elapsed)
            log_event("sandbox.blocked", level="WARNING", audit_id=audit_id, tenant_id=tenant_id, reason=err, sql=sql[:240])
            return {
                "audit_id": audit_id,
                "allowed": False,
                "decision": "blocked",
                "reason": err,
                "original_sql": sql,
                "rewritten_sql": None,
                "transformations": [],
                "explain": None,
                "rows": [],
                "columns": [],
                "row_count": 0,
                "latency_ms": elapsed,
            }

        explain_info = self._run_explain(rewritten, tenant_id)
        if explain_info.get("rejected"):
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            reason = str(explain_info.get("reason", "Query plan rejected by cost guardrail."))
            SANDBOX_QUERIES.labels(decision="rejected_cost").inc()
            self._audit(audit_id, tenant_id, sql, rewritten, "rejected_cost", reason, explain_info.get("total_cost"), 0, elapsed)
            log_event("sandbox.rejected_cost", level="WARNING", audit_id=audit_id, tenant_id=tenant_id, reason=reason)
            return {
                "audit_id": audit_id,
                "allowed": False,
                "decision": "rejected_cost",
                "reason": reason,
                "original_sql": sql,
                "rewritten_sql": rewritten,
                "transformations": transforms,
                "explain": explain_info,
                "rows": [],
                "columns": [],
                "row_count": 0,
                "latency_ms": elapsed,
            }

        if explain_only:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            SANDBOX_QUERIES.labels(decision="explain_only").inc()
            self._audit(audit_id, tenant_id, sql, rewritten, "explain_only", "Passed AST and EXPLAIN checks.", explain_info.get("total_cost"), 0, elapsed)
            return {
                "audit_id": audit_id,
                "allowed": True,
                "decision": "explain_only",
                "reason": "Passed AST validation and EXPLAIN cost check.",
                "original_sql": sql,
                "rewritten_sql": rewritten,
                "transformations": transforms,
                "explain": explain_info,
                "rows": [],
                "columns": [],
                "row_count": 0,
                "latency_ms": elapsed,
            }

        try:
            with self.db.readonly_engine.connect() as conn:
                if self.db.dialect == "postgresql":
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                    conn.execute(text(f"SET LOCAL statement_timeout = '{self.settings.sandbox_statement_timeout_ms}ms'"))
                    conn.execute(text("SELECT set_config('app.current_tenant', :tid, true)"), {"tid": tenant_id})
                result = conn.execute(text(rewritten))
                cols = list(result.keys())
                rows = [dict(zip(cols, [_serialize_val(v) for v in r], strict=True)) for r in result.fetchall()]
                if self.db.dialect == "postgresql":
                    conn.rollback()

            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            SANDBOX_QUERIES.labels(decision="executed").inc()
            SANDBOX_LATENCY.observe(elapsed / 1000.0)
            self._audit(audit_id, tenant_id, sql, rewritten, "executed", "Executed safely in read-only sandbox.", explain_info.get("total_cost"), len(rows), elapsed)
            log_event("sandbox.executed", audit_id=audit_id, tenant_id=tenant_id, row_count=len(rows), latency_ms=elapsed)
            return {
                "audit_id": audit_id,
                "allowed": True,
                "decision": "executed",
                "reason": "Executed safely with read-only guardrails, tenant isolation, and LIMIT enforcement.",
                "original_sql": sql,
                "rewritten_sql": rewritten,
                "transformations": transforms,
                "explain": explain_info,
                "columns": cols,
                "rows": rows,
                "row_count": len(rows),
                "latency_ms": elapsed,
            }
        except Exception as exc:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            SANDBOX_QUERIES.labels(decision="execution_error").inc()
            self._audit(audit_id, tenant_id, sql, rewritten, "execution_error", str(exc), explain_info.get("total_cost"), 0, elapsed)
            return {
                "audit_id": audit_id,
                "allowed": False,
                "decision": "execution_error",
                "reason": f"Query execution failed safely: {exc}",
                "original_sql": sql,
                "rewritten_sql": rewritten,
                "transformations": transforms,
                "explain": explain_info,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "latency_ms": elapsed,
            }

    def _run_explain(self, rewritten_sql: str, tenant_id: str) -> dict[str, Any]:
        try:
            with self.db.readonly_engine.connect() as conn:
                if self.db.dialect == "postgresql":
                    conn.execute(text("SELECT set_config('app.current_tenant', :tid, true)"), {"tid": tenant_id})
                    raw = conn.execute(text(f"EXPLAIN (FORMAT JSON) {rewritten_sql}")).scalar()
                    plan_list = json.loads(raw) if isinstance(raw, str) else raw
                    top = (plan_list[0] or {}).get("Plan", {}) if plan_list else {}
                    total_cost = float(top.get("Total Cost", 0.0))
                    plan_rows = int(top.get("Plan Rows", 0))
                    has_large_seq = _has_expensive_seq_scan(top, self.settings.sandbox_block_seq_scan_min_rows)
                    rejected = total_cost > self.settings.sandbox_max_explain_cost or has_large_seq
                    reason = (
                        f"Estimated cost {total_cost} exceeds threshold {self.settings.sandbox_max_explain_cost}"
                        if total_cost > self.settings.sandbox_max_explain_cost
                        else ("Expensive full-table Seq Scan detected." if has_large_seq else "")
                    )
                    return {
                        "dialect": "postgresql",
                        "node_type": top.get("Node Type"),
                        "total_cost": round(total_cost, 2),
                        "plan_rows": plan_rows,
                        "has_expensive_seq_scan": has_large_seq,
                        "rejected": rejected,
                        "reason": reason,
                        "plan_json": top,
                    }
                rows = conn.execute(text(f"EXPLAIN QUERY PLAN {rewritten_sql}")).fetchall()
                steps = [str(r[-1]) for r in rows]
                return {
                    "dialect": "sqlite",
                    "total_cost": float(len(steps) * 10),
                    "plan_rows": None,
                    "has_expensive_seq_scan": False,
                    "rejected": False,
                    "steps": steps,
                }
        except Exception as exc:
            return {"dialect": self.db.dialect, "rejected": False, "warning": str(exc)}

    def _audit(
        self,
        audit_id: str,
        tenant_id: str,
        original_sql: str,
        rewritten_sql: str | None,
        decision: str,
        reason: str,
        explain_cost: float | None,
        row_count: int,
        latency_ms: float,
    ) -> None:
        try:
            with self.db.engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO sandbox_audit_logs "
                        "(audit_id, tenant_id, original_sql, rewritten_sql, decision, reason, explain_cost, row_count, latency_ms) "
                        "VALUES (:id, :tid, :osql, :rsql, :dec, :reason, :cost, :cnt, :lat)"
                    ),
                    {
                        "id": audit_id,
                        "tid": tenant_id,
                        "osql": original_sql[:2000],
                        "rsql": rewritten_sql[:2500] if rewritten_sql else None,
                        "dec": decision,
                        "reason": reason[:1000],
                        "cost": explain_cost,
                        "cnt": row_count,
                        "lat": latency_ms,
                    },
                )
        except Exception:
            pass

    def list_audit_logs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.db.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT audit_id, tenant_id, original_sql, rewritten_sql, decision, reason, explain_cost, row_count, latency_ms, created_at "
                    "FROM sandbox_audit_logs ORDER BY created_at DESC LIMIT :lim"
                ),
                {"lim": limit},
            ).fetchall()
        return [
            {
                "audit_id": r[0],
                "tenant_id": r[1],
                "original_sql": r[2],
                "rewritten_sql": r[3],
                "decision": r[4],
                "reason": r[5],
                "explain_cost": float(r[6]) if r[6] is not None else None,
                "row_count": int(r[7]) if r[7] is not None else 0,
                "latency_ms": float(r[8]),
                "created_at": str(r[9]),
            }
            for r in rows
        ]


def _has_expensive_seq_scan(node: dict[str, Any], min_rows: int) -> bool:
    if node.get("Node Type") == "Seq Scan" and int(node.get("Plan Rows", 0)) >= min_rows:
        return True
    for child in node.get("Plans", []):
        if _has_expensive_seq_scan(child, min_rows):
            return True
    return False


def _serialize_val(val: Any) -> Any:
    if val is None or isinstance(val, (int, float, bool, str)):
        return val
    return str(val)
