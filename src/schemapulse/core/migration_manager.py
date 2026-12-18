"""Zero-downtime schema evolution planner and lock-safe migration executor."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from sqlalchemy import text

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event
from schemapulse.storage.database import DatabaseManager
from schemapulse.storage.object_store import ObjectStore
from schemapulse.telemetry import MIGRATIONS_TOTAL

_ALLOWED_AI_STATE_TABLES = {"ai_chat_traces", "ai_doc_embeddings"}


class MigrationManager:
    """Evaluates DDL lock risk and executes safe zero-downtime evolutions on AI state tables."""

    def __init__(self, settings: Settings, db: DatabaseManager, object_store: ObjectStore) -> None:
        self.settings = settings
        self.db = db
        self.object_store = object_store

    def assess_ddl(self, ddl_sql: str, target_table: str = "") -> dict[str, Any]:
        """Classify locking hazard and generate a safe expand/contract plan."""
        cleaned = ddl_sql.strip().rstrip(";")
        low = cleaned.lower()
        hazards: list[str] = []
        safe_steps: list[str] = []
        risk_level = "LOW"

        # Detect table name if omitted
        table = target_table.strip().lower()
        if not table:
            m = re.search(r"alter\s+table\s+([a-z0-9_\.]+)", low) or re.search(r"\bon\s+([a-z0-9_\.]+)", low)
            if m:
                table = m.group(1).split(".")[-1]

        if re.search(r"\bdrop\s+table\b|\btruncate\b", low):
            risk_level = "CRITICAL"
            hazards.append("Destructive DROP TABLE or TRUNCATE causes irreversible data loss and exclusive table locks.")
            safe_steps.append("Blocked by policy. Deprecate table via rename after read/write drain window.")
        elif re.search(r"\balter\s+column\b.*\btype\b", low):
            risk_level = "HIGH"
            hazards.append("ALTER COLUMN ... TYPE rewrites the entire table under ACCESS EXCLUSIVE lock.")
            safe_steps.extend(
                [
                    "Phase 1 (Expand): Add a new nullable column with the target data type.",
                    "Phase 2 (Dual-Write): Update writers to populate both old and new columns.",
                    "Phase 3 (Backfill): Batch-backfill historical rows in small chunks.",
                    "Phase 4 (Contract): Swap readers to new column, then drop old column in a later release.",
                ]
            )
        elif re.search(r"\badd\s+column\b.*\bnot\s+null\b", low) and "default" not in low:
            risk_level = "HIGH"
            hazards.append("Adding a NOT NULL column without a default fails on existing rows or triggers table locks.")
            safe_steps.extend(
                [
                    "Add the column as nullable first.",
                    "Backfill existing rows in throttled batches.",
                    "Add CHECK (col IS NOT NULL) NOT VALID, then run VALIDATE CONSTRAINT separately.",
                ]
            )
        elif "create index" in low and "concurrently" not in low:
            risk_level = "MEDIUM"
            hazards.append("CREATE INDEX without CONCURRENTLY blocks writes on live production tables.")
            safe_steps.append(re.sub(r"create\s+index\s+", "CREATE INDEX CONCURRENTLY ", cleaned, flags=re.I) + ";")
        elif re.search(r"\bdrop\s+column\b", low):
            risk_level = "MEDIUM"
            hazards.append("DROP COLUMN can break running application queries still referencing the column.")
            safe_steps.append("Stop reading/writing the column in application code before dropping in a subsequent deploy.")
        else:
            safe_steps.extend(
                [
                    f"SET lock_timeout = '{self.settings.migration_lock_timeout_ms}ms';",
                    f"SET statement_timeout = '{self.settings.migration_statement_timeout_ms}ms';",
                    cleaned + ";",
                ]
            )

        return {
            "target_table": table,
            "ddl_sql": cleaned,
            "risk_level": risk_level,
            "auto_executable": risk_level in {"LOW", "MEDIUM"} and "drop table" not in low and "truncate" not in low and "drop column" not in low,
            "hazards": hazards,
            "recommended_plan": safe_steps,
            "lock_timeout_ms": self.settings.migration_lock_timeout_ms,
            "statement_timeout_ms": self.settings.migration_statement_timeout_ms,
        }

    def execute_safe_migration(
        self,
        title: str,
        ddl_sql: str,
        target_table: str,
        executed_by: str,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        plan = self.assess_ddl(ddl_sql, target_table)
        mid = f"MIG-{uuid.uuid4().hex[:10]}"
        t0 = time.perf_counter()

        if not plan["auto_executable"] or plan["risk_level"] in {"HIGH", "CRITICAL"}:
            status = "blocked_unsafe"
            MIGRATIONS_TOTAL.labels(status=status).inc()
            self._persist(mid, title, plan["target_table"], ddl_sql, plan["risk_level"], plan, status, executed_by, 0.0)
            log_event("migration.blocked", level="WARNING", migration_id=mid, risk_level=plan["risk_level"], hazards=plan["hazards"])
            return {"migration_id": mid, "status": status, "assessment": plan}

        if plan["target_table"] and plan["target_table"] not in _ALLOWED_AI_STATE_TABLES:
            status = "blocked_scope"
            plan["hazards"].append(
                f"Automated execution is scoped to AI state tables {sorted(_ALLOWED_AI_STATE_TABLES)} for production safety."
            )
            MIGRATIONS_TOTAL.labels(status=status).inc()
            self._persist(mid, title, plan["target_table"], ddl_sql, plan["risk_level"], plan, status, executed_by, 0.0)
            return {"migration_id": mid, "status": status, "assessment": plan}

        if dry_run:
            status = "dry_run_passed"
            MIGRATIONS_TOTAL.labels(status=status).inc()
            self._persist(mid, title, plan["target_table"], ddl_sql, plan["risk_level"], plan, status, executed_by, 0.0)
            return {"migration_id": mid, "status": status, "assessment": plan}

        # Rewrite CREATE INDEX to CONCURRENTLY on PostgreSQL only when executing live
        exec_sql = ddl_sql.strip().rstrip(";")
        if self.db.dialect == "postgresql":
            if "create index" in exec_sql.lower() and "concurrently" not in exec_sql.lower():
                exec_sql = re.sub(r"create\s+index\s+", "CREATE INDEX CONCURRENTLY ", exec_sql, flags=re.I)

        try:
            with self.db.engine.connect() as conn:
                if self.db.dialect == "postgresql":
                    conn = conn.execution_options(isolation_level="AUTOCOMMIT")
                    conn.execute(text(f"SET lock_timeout = '{self.settings.migration_lock_timeout_ms}ms'"))
                    conn.execute(text(f"SET statement_timeout = '{self.settings.migration_statement_timeout_ms}ms'"))
                    conn.execute(text(exec_sql))
                else:
                    conn.execute(text(exec_sql))
                    conn.commit()
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            status = "applied"
            MIGRATIONS_TOTAL.labels(status=status).inc()
            self._persist(mid, title, plan["target_table"], exec_sql, plan["risk_level"], plan, status, executed_by, elapsed)
            self.object_store.put_json(f"migrations/{mid}.json", {"title": title, "sql": exec_sql, "plan": plan, "status": status})
            log_event("migration.applied", migration_id=mid, target_table=plan["target_table"], duration_ms=elapsed, executed_by=executed_by)
            return {"migration_id": mid, "status": status, "duration_ms": elapsed, "executed_sql": exec_sql, "assessment": plan}
        except Exception as exc:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            status = "failed"
            plan["hazards"].append(str(exc))
            MIGRATIONS_TOTAL.labels(status=status).inc()
            self._persist(mid, title, plan["target_table"], exec_sql, plan["risk_level"], plan, status, executed_by, elapsed)
            log_event("migration.failed", level="ERROR", migration_id=mid, error=str(exc))
            return {"migration_id": mid, "status": status, "duration_ms": elapsed, "error": str(exc), "assessment": plan}

    def _persist(
        self,
        mid: str,
        title: str,
        target_table: str,
        ddl_sql: str,
        risk_level: str,
        plan: dict[str, Any],
        status: str,
        executed_by: str,
        duration_ms: float,
    ) -> None:
        with self.db.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO migration_history "
                    "(migration_id, title, target_table, ddl_sql, risk_level, plan_json, status, executed_by, duration_ms) "
                    "VALUES (:id, :title, :tbl, :sql, :risk, :plan, :status, :by, :dur)"
                ),
                {
                    "id": mid,
                    "title": title,
                    "tbl": target_table,
                    "sql": ddl_sql,
                    "risk": risk_level,
                    "plan": json.dumps(plan),
                    "status": status,
                    "by": executed_by,
                    "dur": duration_ms,
                },
            )

    def list_history(self, limit: int = 25) -> list[dict[str, Any]]:
        with self.db.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT migration_id, title, target_table, ddl_sql, risk_level, plan_json, status, executed_by, duration_ms, created_at "
                    "FROM migration_history ORDER BY created_at DESC LIMIT :lim"
                ),
                {"lim": limit},
            ).fetchall()
        return [
            {
                "migration_id": r[0],
                "title": r[1],
                "target_table": r[2],
                "ddl_sql": r[3],
                "risk_level": r[4],
                "plan": json.loads(r[5] or "{}"),
                "status": r[6],
                "executed_by": r[7],
                "duration_ms": float(r[8]),
                "created_at": str(r[9]),
            }
            for r in rows
        ]
