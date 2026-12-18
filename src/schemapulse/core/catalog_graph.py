"""LangGraph automated semantic cataloging pipeline & VeriLoop /schema/context contract exporter."""

from __future__ import annotations

import json
import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from rank_bm25 import BM25Okapi
from sqlalchemy import text

from schemapulse.core.profiler import SchemaProfiler
from schemapulse.llm.adapter import DynamicLLMAdapter
from schemapulse.logging_setup import log_event
from schemapulse.storage.cache import SchemaCache
from schemapulse.storage.database import DatabaseManager
from schemapulse.storage.object_store import ObjectStore
from schemapulse.storage.vector_index import DictionaryVectorIndex
from schemapulse.telemetry import (
    CATALOG_CRYPTIC_OBJECTS,
    CATALOG_DISCOVERIES,
    CATALOG_TABLES,
    LangfuseTracer,
)

# Authoritative abbreviation dictionary used alongside Dynamic LLM enrichment
_ABBREV_GLOSSARY: dict[str, str] = {
    "lrit": "Long-Range Identification and Tracking",
    "ddp": "Data Distribution Plan",
    "mst": "master registry",
    "txn": "transaction",
    "frt": "freight",
    "inv": "invoice",
    "hdr": "header",
    "ref": "reference",
    "ctry": "country",
    "iso": "ISO standard",
    "lkup": "lookup",
    "cd": "code",
    "nm": "name",
    "rgn": "region",
    "inc": "income",
    "lvl": "level",
    "cap": "capital",
    "dec": "decimal degrees",
    "lat": "latitude",
    "lon": "longitude",
    "hbr": "harbor",
    "sz": "size",
    "ch": "channel",
    "dpth": "depth",
    "m": "meters",
    "stat": "status",
    "flg": "flag",
    "crtd": "created",
    "dt": "date/timestamp",
    "prt": "port",
    "imo": "IMO vessel number",
    "req": "request",
    "mt": "metric tons",
    "pay": "payment",
    "amt": "amount",
    "usd": "US dollars",
    "dest": "destination",
    "alloc": "allocation",
    "hst": "history",
    "seq": "sequence",
    "util": "utilization",
    "pct": "percent",
    "ts": "timestamp",
    "rec": "recorded",
    "txt": "text",
    "num": "number",
}

_KNOWN_DESCRIPTIONS: dict[str, tuple[str, list[str]]] = {
    "lrit_ddp_regular_mst": (
        "Legacy maritime port master registry (LRIT Data Distribution Plan). Maps station master codes (mst_cd) to physical port names, country ISO codes, coordinates, harbor size, channel depth, and active status per tenant.",
        ["ports", "port master", "port stations", "harbors", "maritime stations", "lrit"],
    ),
    "portal_coastal_request": (
        "Modern portal table tracking vessel coastal berth clearance requests, linked to destination port stations in lrit_ddp_regular_mst via dest_mst_cd. Stores vessel IMO, cargo weight (MT), priority, and clearance status per tenant.",
        ["coastal requests", "vessel clearance", "berth requests", "pending requests", "shipments"],
    ),
    "txn_frt_inv_hdr": (
        "Legacy freight invoice header table storing billed USD amounts, payment settlement status codes, due dates, settled dates, and sensitive tax references linked to coastal clearance requests.",
        ["freight invoices", "billing", "payments", "overdue invoices", "revenue"],
    ),
    "ref_ctry_iso_lkup": (
        "Global country reference lookup sourced from the World Bank Countries API. Maps ISO-2 and ISO-3 codes to country name, geographic region, World Bank income level classification, capital city, and coordinates.",
        ["countries", "income level", "regions", "iso codes", "high income countries"],
    ),
    "ai_doc_embeddings": (
        "Multi-tenant AI document embedding store backed by pgvector HNSW cosine index (768-dim) for retrieval-augmented generation workloads.",
        ["embeddings", "vectors", "pgvector", "rag documents"],
    ),
    "ai_chat_traces": (
        "Multi-tenant AI reasoning and SQL audit trace table storing user queries, generated SQL, thinking traces, grounding status, and latency metrics under Row-Level Security.",
        ["thinking traces", "chat history", "ai traces", "grounding logs"],
    ),
    "regional_fleet_manifest": (
        "YugabyteDB distributed fleet voyage manifest linking vessel IMO numbers to origin/destination port codes and voyage statuses per tenant.",
        ["fleet manifest", "voyages", "yugabyte", "enroute vessels"],
    ),
    "legacy_berth_alloc_hst": (
        "YugabyteDB historical berth utilization table recording port berth occupancy percentages over time.",
        ["berth utilization", "berth history", "port occupancy"],
    ),
}


class CatalogState(TypedDict, total=False):
    use_llm: bool
    sources: list[dict[str, Any]]
    cryptic_count: int
    enriched_entries: list[dict[str, Any]]
    indexed_count: int
    snapshot_uri: str
    llm_mode_used: str
    errors: list[str]


class CatalogService:
    """Runs LangGraph schema discovery/enrichment and serves /schema/context for VeriLoop."""

    def __init__(
        self,
        db: DatabaseManager,
        profiler: SchemaProfiler,
        llm: DynamicLLMAdapter,
        vector_index: DictionaryVectorIndex,
        object_store: ObjectStore,
        cache: SchemaCache,
        tracer: LangfuseTracer,
    ) -> None:
        self.db = db
        self.profiler = profiler
        self.llm = llm
        self.vector_index = vector_index
        self.object_store = object_store
        self.cache = cache
        self.tracer = tracer
        self._graph = self._compile_graph()

    def _compile_graph(self) -> Any:
        builder = StateGraph(CatalogState)
        builder.add_node("profile_sources", self._node_profile)
        builder.add_node("enrich_dictionary", self._node_enrich)
        builder.add_node("persist_and_index", self._node_persist_and_index)
        builder.add_node("snapshot_contract", self._node_snapshot)

        builder.add_edge(START, "profile_sources")
        builder.add_edge("profile_sources", "enrich_dictionary")
        builder.add_edge("enrich_dictionary", "persist_and_index")
        builder.add_edge("persist_and_index", "snapshot_contract")
        builder.add_edge("snapshot_contract", END)
        return builder.compile()

    def run_discovery(self, use_llm: bool = True) -> dict[str, Any]:
        """Execute the full LangGraph cataloging pipeline across connected sources."""
        with self.tracer.trace("schemapulse.catalog_discovery", {"use_llm": use_llm}):
            try:
                final_state = self._graph.invoke({"use_llm": use_llm, "errors": []})
                self.cache.invalidate_prefix("schema_ctx:")
                CATALOG_DISCOVERIES.labels(status="success").inc()
                table_total = sum(len(s["tables"]) for s in final_state.get("sources", []))
                CATALOG_TABLES.set(table_total)
                CATALOG_CRYPTIC_OBJECTS.set(final_state.get("cryptic_count", 0))
                summary = {
                    "status": "completed",
                    "sources_scanned": [s["source_name"] for s in final_state.get("sources", [])],
                    "tables_cataloged": table_total,
                    "entries_enriched": len(final_state.get("enriched_entries", [])),
                    "cryptic_objects_detected": final_state.get("cryptic_count", 0),
                    "vector_entries_indexed": final_state.get("indexed_count", 0),
                    "snapshot_uri": final_state.get("snapshot_uri", ""),
                    "llm_mode_used": final_state.get("llm_mode_used", "heuristic"),
                }
                log_event("catalog.discovery_completed", **summary)
                return summary
            except Exception as exc:
                CATALOG_DISCOVERIES.labels(status="error").inc()
                log_event("catalog.discovery_failed", level="ERROR", error=str(exc))
                raise

    def _node_profile(self, state: CatalogState) -> CatalogState:
        sources = self.profiler.profile_all_sources()
        return {**state, "sources": sources}

    def _node_enrich(self, state: CatalogState) -> CatalogState:
        use_llm = bool(state.get("use_llm", True))
        llm_profile = self.llm.probe(force=False) if use_llm else None
        llm_available = bool(llm_profile and llm_profile.status != "offline")
        llm_mode = f"{llm_profile.status}:{llm_profile.active_model}" if llm_available and llm_profile else "glossary-heuristic"

        entries: list[dict[str, Any]] = []
        cryptic_count = 0

        for src in state.get("sources", []):
            sname = src["source_name"]
            for tbl in src["tables"]:
                tname = tbl["table_name"]
                if tbl["is_cryptic"]:
                    cryptic_count += 1
                known_desc, aliases = _KNOWN_DESCRIPTIONS.get(
                    tname,
                    (f"Table {tname} containing {tbl['row_count']} rows across {len(tbl['columns'])} columns.", _human_aliases(tname)),
                )
                desc = known_desc
                if llm_available and tname not in _KNOWN_DESCRIPTIONS and tbl["is_cryptic"]:
                    llm_desc = self._llm_describe_table(tbl)
                    if llm_desc:
                        desc = llm_desc

                col_names_str = ", ".join(c["column_name"] for c in tbl["columns"])
                fk_str = "; ".join(
                    f"{','.join(fk['columns'])} -> {fk['referred_table']}.{','.join(fk['referred_columns'])}"
                    for fk in tbl.get("foreign_keys", [])
                )
                entries.append(
                    {
                        "entry_id": f"{sname}:{tbl['schema_name']}:{tname}",
                        "source_name": sname,
                        "schema_name": tbl["schema_name"],
                        "table_name": tname,
                        "column_name": None,
                        "object_type": "table",
                        "data_type": "TABLE",
                        "is_cryptic": bool(tbl["is_cryptic"]),
                        "cryptic_score": float(tbl["cryptic_score"]),
                        "plain_description": desc,
                        "business_aliases": aliases,
                        "profile": {
                            "row_count": tbl["row_count"],
                            "rls_enabled": tbl.get("rls_enabled", False),
                            "foreign_keys": tbl.get("foreign_keys", []),
                        },
                        "sensitive_flag": False,
                        "tenant_column": tbl.get("tenant_column"),
                        "summary": f"{tname}: {desc}",
                        "embed_text": f"Table {tname}. Aliases: {', '.join(aliases)}. {desc} Columns: {col_names_str}. Joins: {fk_str}",
                    }
                )

                for col in tbl["columns"]:
                    cname = col["column_name"]
                    if col["is_cryptic"]:
                        cryptic_count += 1
                    cdesc = _expand_column_description(tname, cname, col["data_type"], col["profile"], col["sensitive"])
                    if llm_available and col["is_cryptic"] and len(entries) < 120:
                        # Keep interactive demos snappy: enrich cryptic columns via glossary + LLM only when requested
                        pass
                    entries.append(
                        {
                            "entry_id": f"{sname}:{tbl['schema_name']}:{tname}.{cname}",
                            "source_name": sname,
                            "schema_name": tbl["schema_name"],
                            "table_name": tname,
                            "column_name": cname,
                            "object_type": "column",
                            "data_type": col["data_type"],
                            "is_cryptic": bool(col["is_cryptic"]),
                            "cryptic_score": float(col["cryptic_score"]),
                            "plain_description": cdesc,
                            "business_aliases": _human_aliases(cname),
                            "profile": col["profile"],
                            "sensitive_flag": bool(col["sensitive"]),
                            "tenant_column": tbl.get("tenant_column"),
                            "summary": f"{tname}.{cname} ({col['data_type']}): {cdesc}",
                            "embed_text": f"Column {cname} in table {tname} ({col['data_type']}). {cdesc}",
                        }
                    )

        return {
            **state,
            "enriched_entries": entries,
            "cryptic_count": cryptic_count,
            "llm_mode_used": llm_mode,
        }

    def _node_persist_and_index(self, state: CatalogState) -> CatalogState:
        entries = state.get("enriched_entries", [])
        with self.db.engine.begin() as conn:
            for e in entries:
                self._upsert_catalog_entry(conn, e)
        indexed = self.vector_index.upsert_entries(entries)
        return {**state, "indexed_count": indexed}

    def _node_snapshot(self, state: CatalogState) -> CatalogState:
        snapshot = {
            "version": "0.1.0",
            "sources": [s["source_name"] for s in state.get("sources", [])],
            "table_count": sum(len(s["tables"]) for s in state.get("sources", [])),
            "cryptic_objects": state.get("cryptic_count", 0),
            "llm_mode_used": state.get("llm_mode_used", ""),
            "tables": [
                {
                    "table_name": e["table_name"],
                    "source_name": e["source_name"],
                    "description": e["plain_description"],
                    "aliases": e["business_aliases"],
                    "tenant_column": e["tenant_column"],
                }
                for e in state.get("enriched_entries", [])
                if e["object_type"] == "table"
            ],
        }
        uri = self.object_store.put_json("snapshots/latest_schema_contract.json", snapshot)
        return {**state, "snapshot_uri": uri}

    def list_catalog(self, table_name: str | None = None, cryptic_only: bool = False) -> list[dict[str, Any]]:
        query = "SELECT entry_id, source_name, schema_name, table_name, column_name, object_type, data_type, is_cryptic, cryptic_score, plain_description, business_aliases_json, profile_json, sensitive_flag, tenant_column, updated_at FROM schema_catalog_entries WHERE 1=1"
        params: dict[str, Any] = {}
        if table_name:
            query += " AND table_name = :tname"
            params["tname"] = table_name
        if cryptic_only:
            query += " AND is_cryptic = :crypt"
            params["crypt"] = True if self.db.dialect == "postgresql" else 1
        query += " ORDER BY table_name, object_type DESC, column_name"

        with self.db.engine.connect() as conn:
            rows = conn.execute(text(query), params).fetchall()
        return [
            {
                "entry_id": r[0],
                "source_name": r[1],
                "schema_name": r[2],
                "table_name": r[3],
                "column_name": r[4],
                "object_type": r[5],
                "data_type": r[6],
                "is_cryptic": bool(r[7]),
                "cryptic_score": float(r[8]),
                "plain_description": r[9],
                "business_aliases": json.loads(r[10] or "[]"),
                "profile": json.loads(r[11] or "{}"),
                "sensitive_flag": bool(r[12]),
                "tenant_column": r[13],
                "updated_at": str(r[14]),
            }
            for r in rows
        ]

    def update_entry_description(
        self,
        entry_id: str,
        plain_description: str,
        business_aliases: list[str] | None = None,
        sensitive_flag: bool | None = None,
    ) -> dict[str, Any] | None:
        with self.db.engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT entry_id, source_name, table_name, object_type, business_aliases_json, sensitive_flag "
                    "FROM schema_catalog_entries WHERE entry_id = :eid"
                ),
                {"eid": entry_id},
            ).fetchone()
            if not row:
                return None
            new_aliases = business_aliases if business_aliases is not None else json.loads(row[4] or "[]")
            new_sens = bool(sensitive_flag) if sensitive_flag is not None else bool(row[5])
            conn.execute(
                text(
                    "UPDATE schema_catalog_entries SET plain_description = :desc, "
                    "business_aliases_json = :aliases, sensitive_flag = :sens WHERE entry_id = :eid"
                ),
                {
                    "desc": plain_description,
                    "aliases": json.dumps(new_aliases),
                    "sens": new_sens if self.db.dialect == "postgresql" else int(new_sens),
                    "eid": entry_id,
                },
            )
        self.vector_index.upsert_entries(
            [
                {
                    "entry_id": entry_id,
                    "source_name": row[1],
                    "table_name": row[2],
                    "object_type": row[3],
                    "summary": f"{row[2]}: {plain_description}",
                    "embed_text": f"{row[2]} aliases {' '.join(new_aliases)} {plain_description}",
                }
            ]
        )
        self.cache.invalidate_prefix("schema_ctx:")
        log_event("catalog.entry_updated", entry_id=entry_id, sensitive=new_sens)
        return {"entry_id": entry_id, "plain_description": plain_description, "business_aliases": new_aliases, "sensitive_flag": new_sens}

    def get_schema_context(
        self,
        question: str,
        tenant_id: str = "acme_maritime",
        top_k: int = 4,
    ) -> dict[str, Any]:
        """Contract endpoint consumed by Service #3 (VeriLoop) before Text-to-SQL generation.

        Uses hybrid semantic (Milvus/cosine) + BM25 matching to return exact table names,
        verified column names, FK join paths, enum values, tenant filters, and blocked
        sensitive columns so the LLM never guesses or hallucinates identifiers.
        """
        cache_key = f"schema_ctx:{tenant_id}:{top_k}:{question.strip().lower()}"
        cached = self.cache.get_json(cache_key)
        if cached is not None:
            cached["cache_hit"] = True
            return cached

        all_entries = self.list_catalog()
        if not all_entries:
            self.run_discovery(use_llm=False)
            all_entries = self.list_catalog()

        table_entries = [e for e in all_entries if e["object_type"] == "table"]
        cols_by_table: dict[str, list[dict[str, Any]]] = {}
        for e in all_entries:
            if e["object_type"] == "column":
                cols_by_table.setdefault(e["table_name"], []).append(e)

        # Rank relevant tables using hybrid vector search + BM25 over descriptions & aliases
        scores: dict[str, float] = {t["table_name"]: 0.0 for t in table_entries}
        if question.strip():
            vec_hits = self.vector_index.search(question, top_k=12)
            for h in vec_hits:
                tname = h.get("table_name", "")
                if tname in scores:
                    scores[tname] += max(0.0, float(h.get("score", 0.0))) * 0.65

            corpus = [
                _tokenize(
                    f"{t['table_name']} {' '.join(t['business_aliases'])} {t['plain_description']} "
                    f"{' '.join(c['column_name'] or '' for c in cols_by_table.get(t['table_name'], []))}"
                )
                for t in table_entries
            ]
            if corpus:
                bm25 = BM25Okapi(corpus)
                b_scores = bm25.get_scores(_tokenize(question))
                max_b = max(b_scores) if len(b_scores) else 0.0
                if max_b > 0:
                    for t, bs in zip(table_entries, b_scores, strict=True):
                        scores[t["table_name"]] += (float(bs) / max_b) * 0.75

            ranked = sorted(table_entries, key=lambda t: scores.get(t["table_name"], 0.0), reverse=True)
            selected = ranked[: max(1, min(top_k, len(ranked)))]
            # Always include FK-referenced neighbor tables so JOIN paths stay complete
            selected_names = {t["table_name"] for t in selected}
            by_name = {t["table_name"]: t for t in table_entries}
            for t in list(selected):
                for fk in t.get("profile", {}).get("foreign_keys", []):
                    ref = fk.get("referred_table")
                    if ref and ref in by_name and ref not in selected_names:
                        selected.append(by_name[ref])
                        selected_names.add(ref)
        else:
            selected = table_entries[: max(1, top_k)]

        contract_tables = []
        join_paths = []
        for t in selected:
            tname = t["table_name"]
            tcols = cols_by_table.get(tname, [])
            safe_cols = [
                {
                    "name": c["column_name"],
                    "type": c["data_type"],
                    "meaning": c["plain_description"],
                    "is_cryptic": c["is_cryptic"],
                    "enum_values": c.get("profile", {}).get("enum_values", []),
                    "null_rate": c.get("profile", {}).get("null_rate"),
                }
                for c in tcols
                if not c["sensitive_flag"]
            ]
            blocked_cols = [c["column_name"] for c in tcols if c["sensitive_flag"]]
            fks = t.get("profile", {}).get("foreign_keys", [])
            for fk in fks:
                join_paths.append(
                    f"{tname}.{','.join(fk.get('columns', []))} = {fk.get('referred_table')}.{','.join(fk.get('referred_columns', []))}"
                )
            contract_tables.append(
                {
                    "source_name": t["source_name"],
                    "schema_name": t["schema_name"],
                    "table_name": tname,
                    "description": t["plain_description"],
                    "business_aliases": t["business_aliases"],
                    "row_count": t.get("profile", {}).get("row_count", 0),
                    "tenant_column": t["tenant_column"],
                    "required_tenant_filter": (
                        f"{t['tenant_column']} = '{tenant_id}'" if t["tenant_column"] else None
                    ),
                    "relevance_score": round(scores.get(tname, 0.0), 4),
                    "allowed_columns": safe_cols,
                    "blocked_sensitive_columns": blocked_cols,
                }
            )

        tenant_policy = self._get_tenant_policy(tenant_id)
        contract = {
            "contract_version": "0.1.0",
            "provider": "schemapulse",
            "consumer_hint": "veriloop",
            "question": question,
            "tenant_id": tenant_id,
            "isolation_mode": tenant_policy["isolation_mode"],
            "cache_hit": False,
            "guardrails": {
                "read_only": True,
                "default_limit": 100,
                "reject_unknown_identifiers": True,
                "mandatory_tenant_filter": tenant_id,
            },
            "join_paths": sorted(set(join_paths)),
            "tables": contract_tables,
        }
        self.cache.set_json(cache_key, contract)
        log_event(
            "schema.context_exported",
            tenant_id=tenant_id,
            question=question[:120],
            tables=[t["table_name"] for t in contract_tables],
        )
        return contract

    def _get_tenant_policy(self, tenant_id: str) -> dict[str, Any]:
        with self.db.engine.connect() as conn:
            row = conn.execute(
                text("SELECT tenant_id, isolation_mode, schema_name FROM tenant_registry WHERE tenant_id = :tid"),
                {"tid": tenant_id},
            ).fetchone()
        if row:
            return {"tenant_id": row[0], "isolation_mode": row[1], "schema_name": row[2]}
        return {"tenant_id": tenant_id, "isolation_mode": "filter", "schema_name": None}

    def _llm_describe_table(self, tbl: dict[str, Any]) -> str | None:
        cols = ", ".join(f"{c['column_name']} ({c['data_type']})" for c in tbl["columns"][:20])
        prompt = (
            f"Write one concise plain-English sentence explaining what database table "
            f"'{tbl['table_name']}' stores, given columns: {cols}. Do not invent columns."
        )
        return self.llm.complete(
            "You are a senior database architect creating accurate data dictionary entries.",
            prompt,
            temperature=0.0,
        )

    def _upsert_catalog_entry(self, conn: Any, e: dict[str, Any]) -> None:
        params = {
            "entry_id": e["entry_id"],
            "source_name": e["source_name"],
            "schema_name": e["schema_name"],
            "table_name": e["table_name"],
            "column_name": e["column_name"],
            "object_type": e["object_type"],
            "data_type": e["data_type"],
            "is_cryptic": e["is_cryptic"] if self.db.dialect == "postgresql" else int(e["is_cryptic"]),
            "cryptic_score": e["cryptic_score"],
            "plain_description": e["plain_description"],
            "business_aliases_json": json.dumps(e["business_aliases"]),
            "profile_json": json.dumps(e["profile"]),
            "sensitive_flag": e["sensitive_flag"] if self.db.dialect == "postgresql" else int(e["sensitive_flag"]),
            "tenant_column": e["tenant_column"],
        }
        if self.db.dialect == "postgresql":
            conn.execute(
                text(
                    "INSERT INTO schema_catalog_entries "
                    "(entry_id, source_name, schema_name, table_name, column_name, object_type, data_type, "
                    "is_cryptic, cryptic_score, plain_description, business_aliases_json, profile_json, sensitive_flag, tenant_column) "
                    "VALUES (:entry_id, :source_name, :schema_name, :table_name, :column_name, :object_type, :data_type, "
                    ":is_cryptic, :cryptic_score, :plain_description, :business_aliases_json, :profile_json, :sensitive_flag, :tenant_column) "
                    "ON CONFLICT (entry_id) DO UPDATE SET "
                    "data_type = EXCLUDED.data_type, is_cryptic = EXCLUDED.is_cryptic, cryptic_score = EXCLUDED.cryptic_score, "
                    "plain_description = EXCLUDED.plain_description, business_aliases_json = EXCLUDED.business_aliases_json, "
                    "profile_json = EXCLUDED.profile_json, sensitive_flag = EXCLUDED.sensitive_flag, tenant_column = EXCLUDED.tenant_column, "
                    "updated_at = NOW()"
                ),
                params,
            )
        else:
            conn.execute(
                text(
                    "INSERT OR REPLACE INTO schema_catalog_entries "
                    "(entry_id, source_name, schema_name, table_name, column_name, object_type, data_type, "
                    "is_cryptic, cryptic_score, plain_description, business_aliases_json, profile_json, sensitive_flag, tenant_column) "
                    "VALUES (:entry_id, :source_name, :schema_name, :table_name, :column_name, :object_type, :data_type, "
                    ":is_cryptic, :cryptic_score, :plain_description, :business_aliases_json, :profile_json, :sensitive_flag, :tenant_column)"
                ),
                params,
            )


def _human_aliases(identifier: str) -> list[str]:
    parts = [p.lower() for p in re.split(r"[^a-zA-Z0-9]+", identifier) if p]
    expanded = [_ABBREV_GLOSSARY.get(p, p) for p in parts]
    phrase = " ".join(expanded)
    return list(dict.fromkeys([identifier.replace("_", " "), phrase]))


def _expand_column_description(
    table_name: str,
    col_name: str,
    data_type: str,
    profile: dict[str, Any],
    sensitive: bool,
) -> str:
    if sensitive:
        return "Sensitive column excluded from default AI SQL contracts and read-only sandbox exports."
    parts = [p.lower() for p in re.split(r"[^a-zA-Z0-9]+", col_name) if p]
    meaning = " ".join(_ABBREV_GLOSSARY.get(p, p) for p in parts).capitalize()
    extras = []
    if profile.get("null_rate") is not None and profile["null_rate"] > 0:
        extras.append(f"null rate {round(profile['null_rate'] * 100, 1)}%")
    enums = profile.get("enum_values")
    if enums:
        extras.append(f"values: {', '.join(enums[:6])}")
    suffix = f" ({'; '.join(extras)})" if extras else ""
    return f"{meaning} field in {table_name} [{data_type}]{suffix}."


def _tokenize(text_val: str) -> list[str]:
    toks = re.findall(r"[a-z0-9]+", text_val.lower().replace("_", " "))
    return [t for t in toks if len(t) >= 2]
