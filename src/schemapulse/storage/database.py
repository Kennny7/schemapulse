"""Database connection pool manager supporting PostgreSQL+pgvector, YugabyteDB, and SQLite."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.pool import StaticPool

from schemapulse.auth import hash_password
from schemapulse.config import Settings
from schemapulse.logging_setup import log_event


class DatabaseManager:
    """Manages primary, read-only, and optional YugabyteDB target pools."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.dialect = "sqlite"
        self.engine: Engine
        self.readonly_engine: Engine
        self.yugabyte_engine: Engine | None = None
        self.pgvector_available = False
        self.mode = "sqlite-local"

        if not settings.is_local_mode and self._try_postgres():
            self.mode = "postgres"
        else:
            self._init_sqlite()

        if not settings.is_local_mode:
            self._try_yugabyte()

        self.bootstrap_schema()
        self.seed_default_accounts_and_tenants()

    def _try_postgres(self) -> bool:
        try:
            eng = create_engine(
                self.settings.database_url,
                pool_pre_ping=True,
                pool_size=10,
                max_overflow=10,
                connect_args={"connect_timeout": 4},
            )
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
                has_vec = conn.execute(
                    text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
                ).fetchone()
                self.pgvector_available = has_vec is not None

            ro_url = self.settings.readonly_database_url or self.settings.database_url
            ro_eng = create_engine(
                ro_url,
                pool_pre_ping=True,
                pool_size=6,
                max_overflow=6,
                connect_args={"connect_timeout": 4},
            )
            try:
                with ro_eng.connect() as conn:
                    conn.execute(text("SELECT 1"))
            except Exception:
                ro_eng = eng

            self.engine = eng
            self.readonly_engine = ro_eng
            self.dialect = "postgresql"
            log_event(
                "storage.postgres_connected",
                pgvector=self.pgvector_available,
                readonly_role_active=(ro_eng is not eng),
            )
            return True
        except Exception as exc:
            log_event(
                "storage.postgres_fallback",
                level="WARNING",
                error=str(exc),
                fallback="sqlite-local",
            )
            return False

    def _init_sqlite(self) -> None:
        db_path = Path(self.settings.sqlite_fallback_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{db_path.resolve().as_posix()}"
        is_mem = self.settings.sqlite_fallback_path == ":memory:"
        kwargs: dict[str, Any] = {"connect_args": {"check_same_thread": False}}
        if is_mem:
            kwargs["poolclass"] = StaticPool
        self.engine = create_engine(url, **kwargs)
        self.readonly_engine = self.engine
        self.dialect = "sqlite"
        self.mode = "sqlite-local"

        @event.listens_for(self.engine, "connect")
        def _set_sqlite_pragma(dbapi_conn: Any, _record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL") if not is_mem else None
            cursor.close()

        log_event("storage.sqlite_initialized", path=str(db_path))

    def _try_yugabyte(self) -> None:
        try:
            eng = create_engine(
                self.settings.yugabyte_database_url,
                pool_pre_ping=True,
                pool_size=4,
                max_overflow=4,
                connect_args={"connect_timeout": 3},
            )
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
            self.yugabyte_engine = eng
            log_event("storage.yugabyte_connected", url_host=self.settings.yugabyte_database_url.split("@")[-1])
        except Exception as exc:
            self.yugabyte_engine = None
            log_event("storage.yugabyte_unavailable", level="INFO", reason=str(exc))

    def bootstrap_schema(self) -> None:
        """Create control-plane and demo maritime tables idempotently."""
        if self.dialect == "postgresql":
            self._bootstrap_postgres()
        else:
            self._bootstrap_sqlite()

    def _bootstrap_postgres(self) -> None:
        ddl_path = Path(__file__).resolve().parents[3] / "infra" / "postgres" / "init-schemapulse.sql"
        if ddl_path.exists():
            sql = ddl_path.read_text(encoding="utf-8")
            with self.engine.begin() as conn:
                conn.execute(text(sql))

    def _bootstrap_sqlite(self) -> None:
        statements = [
            """CREATE TABLE IF NOT EXISTS tenant_registry (
                tenant_id TEXT PRIMARY KEY,
                tenant_name TEXT NOT NULL,
                isolation_mode TEXT NOT NULL DEFAULT 'rls',
                schema_name TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'viewer',
                tenant_id TEXT NOT NULL DEFAULT 'acme_maritime',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS schema_catalog_entries (
                entry_id TEXT PRIMARY KEY,
                source_name TEXT NOT NULL,
                schema_name TEXT NOT NULL,
                table_name TEXT NOT NULL,
                column_name TEXT,
                object_type TEXT NOT NULL,
                data_type TEXT,
                is_cryptic INTEGER NOT NULL DEFAULT 0,
                cryptic_score REAL NOT NULL DEFAULT 0.0,
                plain_description TEXT NOT NULL DEFAULT '',
                business_aliases_json TEXT NOT NULL DEFAULT '[]',
                profile_json TEXT NOT NULL DEFAULT '{}',
                sensitive_flag INTEGER NOT NULL DEFAULT 0,
                tenant_column TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS migration_history (
                migration_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                target_table TEXT NOT NULL,
                ddl_sql TEXT NOT NULL,
                risk_level TEXT NOT NULL,
                plan_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL,
                executed_by TEXT NOT NULL DEFAULT 'system',
                duration_ms REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS sandbox_audit_logs (
                audit_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                original_sql TEXT NOT NULL,
                rewritten_sql TEXT,
                decision TEXT NOT NULL,
                reason TEXT NOT NULL,
                explain_cost REAL,
                row_count INTEGER,
                latency_ms REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS tuning_events (
                event_id TEXT PRIMARY KEY,
                component TEXT NOT NULL,
                parameter_name TEXT NOT NULL,
                previous_value TEXT,
                new_value TEXT NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS ref_ctry_iso_lkup (
                iso2_cd TEXT PRIMARY KEY,
                iso3_cd TEXT NOT NULL,
                ctry_nm TEXT NOT NULL,
                rgn_nm TEXT,
                inc_lvl_cd TEXT,
                cap_city_nm TEXT,
                lat_num REAL,
                lon_num REAL
            )""",
            """CREATE TABLE IF NOT EXISTS lrit_ddp_regular_mst (
                mst_cd TEXT PRIMARY KEY,
                prt_nm TEXT NOT NULL,
                iso_ctry_id TEXT REFERENCES ref_ctry_iso_lkup(iso2_cd),
                rgn_txt TEXT,
                lat_dec REAL,
                lon_dec REAL,
                hbr_sz_cd TEXT,
                ch_dpth_m REAL,
                stat_flg TEXT NOT NULL DEFAULT 'ACT',
                tenant_id TEXT NOT NULL,
                crtd_dt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS portal_coastal_request (
                req_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                vessel_imo TEXT NOT NULL,
                vessel_nm TEXT NOT NULL,
                dest_mst_cd TEXT NOT NULL REFERENCES lrit_ddp_regular_mst(mst_cd),
                req_status_cd TEXT NOT NULL,
                cargo_mt REAL NOT NULL,
                priority_lvl TEXT NOT NULL DEFAULT 'STD',
                clearance_notes TEXT,
                submitted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                clearance_dt TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS txn_frt_inv_hdr (
                inv_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                req_id TEXT NOT NULL REFERENCES portal_coastal_request(req_id),
                inv_amt_usd REAL NOT NULL,
                pay_stat_cd TEXT NOT NULL,
                due_dt TEXT,
                settled_dt TEXT,
                tax_ref_no TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS ai_doc_embeddings (
                doc_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                source_table TEXT NOT NULL,
                content TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                embedding_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS ai_chat_traces (
                trace_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                user_query TEXT NOT NULL,
                generated_sql TEXT,
                thinking_trace TEXT,
                grounding_status TEXT NOT NULL DEFAULT 'grounded',
                latency_ms REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""",
            "CREATE INDEX IF NOT EXISTS idx_lrit_tenant_ctry ON lrit_ddp_regular_mst (tenant_id, iso_ctry_id)",
            "CREATE INDEX IF NOT EXISTS idx_coastal_tenant_status ON portal_coastal_request (tenant_id, req_status_cd)",
            "CREATE INDEX IF NOT EXISTS idx_coastal_dest ON portal_coastal_request (dest_mst_cd)",
            "CREATE INDEX IF NOT EXISTS idx_inv_tenant_status ON txn_frt_inv_hdr (tenant_id, pay_stat_cd)",
            "CREATE INDEX IF NOT EXISTS idx_ai_traces_tenant ON ai_chat_traces (tenant_id, created_at)",
        ]
        with self.engine.begin() as conn:
            for stmt in statements:
                conn.execute(text(stmt))

    def seed_default_accounts_and_tenants(self) -> None:
        tenants = [
            ("acme_maritime", "Acme Maritime Lines", "rls", None, "active"),
            ("globex_logistics", "Globex Coastal Logistics", "filter", None, "active"),
            ("nimbus_ports", "Nimbus Port Authority", "schema", "tenant_nimbus_ports", "active"),
        ]
        with self.engine.begin() as conn:
            for tid, name, mode, sname, status in tenants:
                existing = conn.execute(
                    text("SELECT tenant_id FROM tenant_registry WHERE tenant_id = :tid"),
                    {"tid": tid},
                ).fetchone()
                if not existing:
                    conn.execute(
                        text(
                            "INSERT INTO tenant_registry (tenant_id, tenant_name, isolation_mode, schema_name, status) "
                            "VALUES (:tid, :name, :mode, :sname, :status)"
                        ),
                        {"tid": tid, "name": name, "mode": mode, "sname": sname, "status": status},
                    )

            accounts = [
                (
                    "usr-admin-001",
                    self.settings.admin_email,
                    "SchemaPulse Administrator",
                    hash_password(self.settings.admin_password),
                    "admin",
                    "acme_maritime",
                ),
                (
                    "usr-demo-001",
                    self.settings.viewer_email,
                    "SchemaPulse Demo Viewer",
                    hash_password(self.settings.viewer_password),
                    "viewer",
                    "acme_maritime",
                ),
            ]
            for uid, email, fname, phash, role, tid in accounts:
                exists = conn.execute(
                    text("SELECT user_id FROM users WHERE email = :email"),
                    {"email": email},
                ).fetchone()
                if not exists:
                    conn.execute(
                        text(
                            "INSERT INTO users (user_id, email, full_name, password_hash, role, tenant_id) "
                            "VALUES (:uid, :email, :fname, :phash, :role, :tid)"
                        ),
                        {
                            "uid": uid,
                            "email": email,
                            "fname": fname,
                            "phash": phash,
                            "role": role,
                            "tid": tid,
                        },
                    )

    def health(self) -> dict[str, Any]:
        primary_ok = False
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            primary_ok = True
        except Exception:
            pass
        yb_ok = False
        if self.yugabyte_engine is not None:
            try:
                with self.yugabyte_engine.connect() as conn:
                    conn.execute(text("SELECT 1"))
                yb_ok = True
            except Exception:
                yb_ok = False
        return {
            "primary_mode": self.mode,
            "dialect": self.dialect,
            "primary_healthy": primary_ok,
            "pgvector_enabled": self.pgvector_available,
            "yugabyte_connected": yb_ok,
        }
