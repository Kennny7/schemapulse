"""Live read-only schema and statistical distribution profiler.

Inspects PostgreSQL/pgvector, YugabyteDB (via pg_catalog / information_schema),
SQLite (via PRAGMA), and Milvus metadata stats without modifying production tables.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import Engine, inspect, text

from schemapulse.storage.database import DatabaseManager
from schemapulse.storage.vector_index import DictionaryVectorIndex

CONTROL_TABLES = {
    "users",
    "tenant_registry",
    "schema_catalog_entries",
    "migration_history",
    "sandbox_audit_logs",
    "tuning_events",
}
SENSITIVE_NAME_TOKENS = ("password", "secret", "token", "hash", "tax_ref", "ssn", "api_key")
CRYPTIC_ABBREVS = {
    "lrit", "ddp", "mst", "txn", "frt", "inv", "hdr", "ref", "ctry", "lkup",
    "cd", "nm", "rgn", "inc", "lvl", "cap", "dec", "hbr", "sz", "ch", "dpth",
    "stat", "flg", "crtd", "dt", "prt", "imo", "req", "mt", "pay",
    "alloc", "hst", "seq", "ts", "util", "pct",
}


def compute_cryptic_score(identifier: str) -> tuple[bool, float]:
    """Score how cryptic/abbreviated a legacy table or column name appears (0.0 to 1.0)."""
    parts = [p for p in re.split(r"[^a-zA-Z0-9]+", identifier.lower()) if p]
    if not parts:
        return False, 0.0
    hits = 0
    for p in parts:
        if p in CRYPTIC_ABBREVS:
            hits += 1
        elif len(p) <= 3 and p not in {"id", "to", "by", "at", "is", "no", "usd", "url"}:
            hits += 0.6
        elif len(p) >= 4 and not re.search(r"[aeiou]", p):
            hits += 0.9
    score = min(1.0, round(hits / max(1, len(parts)), 2))
    return score >= 0.45, score


class SchemaProfiler:
    """Extracts structural metadata, FK graph, and safe statistical distributions."""

    def __init__(self, db: DatabaseManager, vector_index: DictionaryVectorIndex) -> None:
        self.db = db
        self.vector_index = vector_index

    def profile_all_sources(self) -> list[dict[str, Any]]:
        sources: list[dict[str, Any]] = []
        primary = self._profile_engine(
            source_name=self.db.mode,
            engine=self.db.readonly_engine,
            dialect=self.db.dialect,
            include_control=False,
        )
        sources.append(primary)

        if self.db.yugabyte_engine is not None:
            try:
                yb = self._profile_engine(
                    source_name="yugabytedb",
                    engine=self.db.yugabyte_engine,
                    dialect="postgresql",
                    include_control=False,
                )
                sources.append(yb)
            except Exception:
                pass

        vec_health = self.vector_index.health()
        sources.append(
            {
                "source_name": f"vector:{vec_health['mode']}",
                "dialect": "milvus" if vec_health["mode"] == "milvus" else "local-cosine",
                "tables": [
                    {
                        "schema_name": "vector_store",
                        "table_name": vec_health["collection"],
                        "row_count": vec_health["indexed_entries"],
                        "tenant_column": None,
                        "is_cryptic": False,
                        "cryptic_score": 0.0,
                        "rls_enabled": False,
                        "foreign_keys": [],
                        "columns": [
                            {"column_name": "entry_id", "data_type": "VARCHAR", "nullable": False, "is_primary_key": True, "is_cryptic": False, "cryptic_score": 0.0, "sensitive": False, "profile": {}},
                            {"column_name": "summary", "data_type": "VARCHAR", "nullable": True, "is_primary_key": False, "is_cryptic": False, "cryptic_score": 0.0, "sensitive": False, "profile": {}},
                            {"column_name": "vector", "data_type": f"FLOAT_VECTOR({vec_health['dimension']})", "nullable": False, "is_primary_key": False, "is_cryptic": False, "cryptic_score": 0.0, "sensitive": False, "profile": {}},
                        ],
                    }
                ],
            }
        )
        return sources

    def _profile_engine(
        self,
        source_name: str,
        engine: Engine,
        dialect: str,
        include_control: bool = False,
    ) -> dict[str, Any]:
        insp = inspect(engine)
        schema_name = "public" if dialect == "postgresql" else "main"
        table_names = sorted(insp.get_table_names(schema=schema_name if dialect == "postgresql" else None))
        rls_map = self._pg_rls_map(engine) if dialect == "postgresql" else {}

        tables: list[dict[str, Any]] = []
        with engine.connect() as conn:
            for tname in table_names:
                if not include_control and tname in CONTROL_TABLES:
                    continue
                if tname.startswith("sqlite_"):
                    continue

                pk_cols = set(
                    insp.get_pk_constraint(tname, schema=schema_name if dialect == "postgresql" else None).get("constrained_columns", [])
                )
                fks_raw = insp.get_foreign_keys(tname, schema=schema_name if dialect == "postgresql" else None)
                foreign_keys = [
                    {
                        "columns": fk.get("constrained_columns", []),
                        "referred_table": fk.get("referred_table"),
                        "referred_columns": fk.get("referred_columns", []),
                    }
                    for fk in fks_raw
                ]
                cols_raw = insp.get_columns(tname, schema=schema_name if dialect == "postgresql" else None)
                qualified = f'"{schema_name}"."{tname}"' if dialect == "postgresql" else f'"{tname}"'
                row_count = int(conn.execute(text(f"SELECT COUNT(*) FROM {qualified}")).scalar() or 0)

                col_names = [c["name"] for c in cols_raw]
                tenant_col = "tenant_id" if "tenant_id" in col_names else ("org_tnt_id" if "org_tnt_id" in col_names else None)
                t_cryptic, t_score = compute_cryptic_score(tname)

                columns: list[dict[str, Any]] = []
                for c in cols_raw:
                    cname = str(c["name"])
                    ctype = str(c["type"])
                    sensitive = any(tok in cname.lower() for tok in SENSITIVE_NAME_TOKENS)
                    c_cryptic, c_score = compute_cryptic_score(cname)
                    profile = {} if sensitive else self._profile_column(conn, qualified, cname, ctype, row_count)
                    columns.append(
                        {
                            "column_name": cname,
                            "data_type": ctype,
                            "nullable": bool(c.get("nullable", True)),
                            "is_primary_key": cname in pk_cols,
                            "is_cryptic": c_cryptic,
                            "cryptic_score": c_score,
                            "sensitive": sensitive,
                            "profile": profile,
                        }
                    )

                tables.append(
                    {
                        "schema_name": schema_name,
                        "table_name": tname,
                        "row_count": row_count,
                        "tenant_column": tenant_col,
                        "is_cryptic": t_cryptic,
                        "cryptic_score": t_score,
                        "rls_enabled": bool(rls_map.get(tname, False)),
                        "foreign_keys": foreign_keys,
                        "columns": columns,
                    }
                )

        return {"source_name": source_name, "dialect": dialect, "tables": tables}

    def _profile_column(
        self,
        conn: Any,
        qualified_table: str,
        col_name: str,
        col_type: str,
        row_count: int,
    ) -> dict[str, Any]:
        qcol = f'"{col_name}"'
        if row_count == 0 or "VECTOR" in col_type.upper() or "JSON" in col_type.upper():
            return {"null_rate": 0.0, "distinct_count": 0}
        try:
            row = conn.execute(
                text(
                    f"SELECT SUM(CASE WHEN {qcol} IS NULL THEN 1 ELSE 0 END) AS nulls, "
                    f"COUNT(DISTINCT {qcol}) AS distinct_cnt "
                    f"FROM {qualified_table}"
                )
            ).fetchone()
            nulls = int(row[0] or 0) if row else 0
            distinct_cnt = int(row[1] or 0) if row else 0
            stats: dict[str, Any] = {
                "null_rate": round(nulls / row_count, 4) if row_count else 0.0,
                "distinct_count": distinct_cnt,
            }

            type_up = col_type.upper()
            if any(k in type_up for k in ("INT", "REAL", "FLOAT", "DOUBLE", "NUMERIC", "DATE", "TIME")):
                mm = conn.execute(text(f"SELECT MIN({qcol}), MAX({qcol}) FROM {qualified_table}")).fetchone()
                if mm:
                    stats["min_value"] = None if mm[0] is None else str(mm[0])
                    stats["max_value"] = None if mm[1] is None else str(mm[1])

            if 0 < distinct_cnt <= 12 and "TEXT" not in type_up or (
                col_name.endswith(("_cd", "_flg", "_lvl", "status")) and 0 < distinct_cnt <= 15
            ):
                enums = conn.execute(
                    text(
                        f"SELECT {qcol}, COUNT(*) AS cnt FROM {qualified_table} "
                        f"WHERE {qcol} IS NOT NULL GROUP BY {qcol} ORDER BY cnt DESC LIMIT 10"
                    )
                ).fetchall()
                stats["enum_values"] = [str(e[0]) for e in enums]
            return stats
        except Exception:
            return {"null_rate": None, "distinct_count": None}

    def _pg_rls_map(self, engine: Engine) -> dict[str, bool]:
        try:
            with engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT c.relname, c.relrowsecurity FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'public' AND c.relkind = 'r'"
                    )
                ).fetchall()
            return {str(r[0]): bool(r[1]) for r in rows}
        except Exception:
            return {}
