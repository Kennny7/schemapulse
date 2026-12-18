"""pgvector, index health, VACUUM, slow-query (pg_stat_statements), and PgBouncer monitor + auto-tuner."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import create_engine, text

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event
from schemapulse.storage.database import DatabaseManager
from schemapulse.telemetry import INDEX_TUNING_EVENTS


class HealthMonitor:
    """Monitors database/vector health and tunes HNSW ef_search / IVFFlat probes safely."""

    def __init__(self, settings: Settings, db: DatabaseManager) -> None:
        self.settings = settings
        self.db = db
        self.current_ef_search = 64
        self.current_ivfflat_probes = 10

    def snapshot(self) -> dict[str, Any]:
        if self.db.dialect == "postgresql":
            return self._postgres_snapshot()
        return self._sqlite_snapshot()

    def _postgres_snapshot(self) -> dict[str, Any]:
        tables_health: list[dict[str, Any]] = []
        vector_indexes: list[dict[str, Any]] = []
        slow_queries: list[dict[str, Any]] = []
        connections = {"active": 0, "idle": 0, "total": 0}
        recommendations: list[str] = []

        with self.db.engine.connect() as conn:
            t_rows = conn.execute(
                text(
                    "SELECT relname, n_live_tup, n_dead_tup, seq_scan, idx_scan, "
                    "last_autovacuum, last_autoanalyze "
                    "FROM pg_stat_user_tables ORDER BY n_dead_tup DESC, n_live_tup DESC LIMIT 20"
                )
            ).fetchall()
            for r in t_rows:
                live = int(r[1] or 0)
                dead = int(r[2] or 0)
                bloat_pct = round((dead / max(1, live + dead)) * 100.0, 2)
                if bloat_pct > 20.0 and dead > 100:
                    recommendations.append(f"Schedule VACUUM ANALYZE on {r[0]} (dead tuple ratio {bloat_pct}%).")
                tables_health.append(
                    {
                        "table_name": r[0],
                        "live_tuples": live,
                        "dead_tuples": dead,
                        "bloat_pct": bloat_pct,
                        "seq_scans": int(r[3] or 0),
                        "idx_scans": int(r[4] or 0),
                        "last_autovacuum": str(r[5]) if r[5] else None,
                        "last_autoanalyze": str(r[6]) if r[6] else None,
                    }
                )

            i_rows = conn.execute(
                text(
                    "SELECT tablename, indexname, indexdef FROM pg_indexes "
                    "WHERE schemaname = 'public' AND (indexdef ILIKE '%hnsw%' OR indexdef ILIKE '%ivfflat%')"
                )
            ).fetchall()
            for r in i_rows:
                idx_type = "hnsw" if "hnsw" in str(r[2]).lower() else "ivfflat"
                vector_indexes.append(
                    {"table_name": r[0], "index_name": r[1], "index_type": idx_type, "definition": r[2]}
                )

            try:
                s_rows = conn.execute(
                    text(
                        "SELECT LEFT(query, 180), calls, ROUND(mean_exec_time::numeric, 2), ROUND(total_exec_time::numeric, 2) "
                        "FROM pg_stat_statements ORDER BY mean_exec_time DESC LIMIT 8"
                    )
                ).fetchall()
                slow_queries = [
                    {"query": r[0], "calls": int(r[1]), "mean_ms": float(r[2]), "total_ms": float(r[3])}
                    for r in s_rows
                ]
            except Exception:
                slow_queries = []

            c_rows = conn.execute(
                text("SELECT state, COUNT(*) FROM pg_stat_activity WHERE datname = current_database() GROUP BY state")
            ).fetchall()
            for st, cnt in c_rows:
                key = str(st or "other")
                if key == "active":
                    connections["active"] += int(cnt)
                elif key == "idle":
                    connections["idle"] += int(cnt)
                connections["total"] += int(cnt)

        pgbouncer = self._probe_pgbouncer()
        if pgbouncer.get("saturation_pct", 0) > 80:
            recommendations.append("PgBouncer pool saturation exceeds 80%; increase DEFAULT_POOL_SIZE.")
        if not recommendations:
            recommendations.append("All monitored tables, indexes, and pools are operating within healthy thresholds.")

        return {
            "backend": "postgresql",
            "pgvector_enabled": self.db.pgvector_available,
            "current_tuning": {
                "hnsw_ef_search": self.current_ef_search,
                "ivfflat_probes": self.current_ivfflat_probes,
            },
            "connections": connections,
            "pgbouncer": pgbouncer,
            "tables": tables_health,
            "vector_indexes": vector_indexes,
            "slow_queries": slow_queries,
            "recommendations": recommendations,
            "tuning_history": self.list_tuning_events(limit=15),
        }

    def _sqlite_snapshot(self) -> dict[str, Any]:
        tables_health: list[dict[str, Any]] = []
        with self.db.engine.connect() as conn:
            t_rows = conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
            ).fetchall()
            for (tname,) in t_rows:
                cnt = conn.execute(text(f'SELECT COUNT(*) FROM "{tname}"')).scalar() or 0
                idx_rows = conn.execute(
                    text("SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND tbl_name=:t"),
                    {"t": tname},
                ).scalar() or 0
                tables_health.append(
                    {
                        "table_name": tname,
                        "live_tuples": int(cnt),
                        "dead_tuples": 0,
                        "bloat_pct": 0.0,
                        "seq_scans": 0,
                        "idx_scans": int(idx_rows),
                        "last_autovacuum": None,
                        "last_autoanalyze": None,
                    }
                )
        return {
            "backend": "sqlite-local",
            "pgvector_enabled": False,
            "note": "Start the Docker stack (start-core.ps1) for live pgvector HNSW, pg_stat_statements, and PgBouncer telemetry.",
            "current_tuning": {
                "hnsw_ef_search": self.current_ef_search,
                "ivfflat_probes": self.current_ivfflat_probes,
            },
            "connections": {"active": 1, "idle": 0, "total": 1},
            "pgbouncer": {"reachable": False, "mode": "simulated-local", "saturation_pct": 5.0, "pools": []},
            "tables": tables_health,
            "vector_indexes": [
                {
                    "table_name": "ai_doc_embeddings",
                    "index_name": "idx_ai_doc_embeddings_hnsw",
                    "index_type": "hnsw",
                    "definition": "Managed in Docker PostgreSQL+pgvector (m=16, ef_construction=64)",
                }
            ],
            "slow_queries": [],
            "recommendations": [
                "Local SQLite demo mode active; vector HNSW/IVFFlat tuning parameters are persisted and ready for PostgreSQL cutover.",
            ],
            "tuning_history": self.list_tuning_events(limit=15),
        }

    def _probe_pgbouncer(self) -> dict[str, Any]:
        if self.settings.is_local_mode:
            return {"reachable": False, "mode": "disabled-local", "saturation_pct": 0.0, "pools": []}
        try:
            url = (
                f"postgresql+psycopg://{self.settings.pgbouncer_admin_user}:"
                f"{self.settings.pgbouncer_admin_password}@"
                f"{self.settings.pgbouncer_host}:{self.settings.pgbouncer_port}/"
                f"{self.settings.pgbouncer_database}"
            )
            eng = create_engine(url, connect_args={"connect_timeout": 2, "autocommit": True})
            with eng.connect() as conn:
                rows = conn.execute(text("SHOW POOLS")).mappings().all()
            pools = [dict(r) for r in rows]
            active = sum(int(p.get("cl_active", 0) or 0) for p in pools)
            max_conn = 200
            return {
                "reachable": True,
                "mode": "pgbouncer-admin",
                "cl_active": active,
                "saturation_pct": round((active / max_conn) * 100.0, 2),
                "pools": pools,
            }
        except Exception as exc:
            return {"reachable": False, "mode": "unavailable", "error": str(exc), "saturation_pct": 0.0, "pools": []}

    def auto_tune(
        self,
        ef_search: int | None = None,
        ivfflat_probes: int | None = None,
        target_latency_ms: float | None = None,
    ) -> dict[str, Any]:
        """Tune HNSW ef_search and IVFFlat probes safely and record every change."""
        applied: list[dict[str, Any]] = []
        if target_latency_ms is not None and ef_search is None:
            # Simple adaptive heuristic: tighten ef_search for stricter latency budgets, raise for recall.
            if target_latency_ms <= 25:
                ef_search = 40
            elif target_latency_ms <= 60:
                ef_search = 80
            else:
                ef_search = 128

        if ef_search is not None:
            clamped = max(16, min(400, int(ef_search)))
            if clamped != self.current_ef_search:
                prev = self.current_ef_search
                self.current_ef_search = clamped
                if self.db.dialect == "postgresql" and self.db.pgvector_available:
                    try:
                        with self.db.engine.begin() as conn:
                            conn.execute(text(f"SET hnsw.ef_search = {clamped}"))
                    except Exception:
                        pass
                rec = self._record_tuning(
                    "pgvector_hnsw",
                    "hnsw.ef_search",
                    str(prev),
                    str(clamped),
                    f"Tuned for target_latency_ms={target_latency_ms}" if target_latency_ms else "Manual admin tuning",
                )
                applied.append(rec)

        if ivfflat_probes is not None:
            clamped_p = max(1, min(100, int(ivfflat_probes)))
            if clamped_p != self.current_ivfflat_probes:
                prev_p = self.current_ivfflat_probes
                self.current_ivfflat_probes = clamped_p
                if self.db.dialect == "postgresql" and self.db.pgvector_available:
                    try:
                        with self.db.engine.begin() as conn:
                            conn.execute(text(f"SET ivfflat.probes = {clamped_p}"))
                    except Exception:
                        pass
                rec = self._record_tuning(
                    "pgvector_ivfflat",
                    "ivfflat.probes",
                    str(prev_p),
                    str(clamped_p),
                    "Updated recall/speed trade-off for IVFFlat probes",
                )
                applied.append(rec)

        return {
            "current_tuning": {
                "hnsw_ef_search": self.current_ef_search,
                "ivfflat_probes": self.current_ivfflat_probes,
            },
            "changes_applied": applied,
        }

    def _record_tuning(self, component: str, param: str, prev_val: str, new_val: str, reason: str) -> dict[str, Any]:
        eid = f"TUN-{uuid.uuid4().hex[:10]}"
        with self.db.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tuning_events (event_id, component, parameter_name, previous_value, new_value, reason) "
                    "VALUES (:id, :comp, :param, :prev, :new, :reason)"
                ),
                {"id": eid, "comp": component, "param": param, "prev": prev_val, "new": new_val, "reason": reason},
            )
        INDEX_TUNING_EVENTS.labels(parameter=param).inc()
        log_event("tuning.applied", component=component, parameter=param, previous_value=prev_val, new_value=new_val, reason=reason)
        return {"event_id": eid, "component": component, "parameter_name": param, "previous_value": prev_val, "new_value": new_val, "reason": reason}

    def list_tuning_events(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.db.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT event_id, component, parameter_name, previous_value, new_value, reason, created_at "
                    "FROM tuning_events ORDER BY created_at DESC LIMIT :lim"
                ),
                {"lim": limit},
            ).fetchall()
        return [
            {
                "event_id": r[0],
                "component": r[1],
                "parameter_name": r[2],
                "previous_value": r[3],
                "new_value": r[4],
                "reason": r[5],
                "created_at": str(r[6]),
            }
            for r in rows
        ]
