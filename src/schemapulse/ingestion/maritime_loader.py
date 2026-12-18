"""Loads real World Bank country data and World Port Index (NGA Pub 150) maritime ports
into realistic cryptic legacy tables and multi-tenant AI workload tables.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event
from schemapulse.storage.database import DatabaseManager
from schemapulse.storage.embeddings import EmbeddingService
from schemapulse.storage.object_store import ObjectStore

WORLD_BANK_URL = "https://api.worldbank.org/v2/country?format=json&per_page=320"
PORTS_URL = "https://raw.githubusercontent.com/tayljordan/ports/main/ports.json"
TENANTS = ("acme_maritime", "globex_logistics", "nimbus_ports")

# Minimal offline fallback snapshot used only when internet download fails (e.g. air-gapped CI)
_FALLBACK_COUNTRIES = [
    {"iso2_cd": "IN", "iso3_cd": "IND", "ctry_nm": "India", "rgn_nm": "South Asia", "inc_lvl_cd": "Lower middle income", "cap_city_nm": "New Delhi", "lat_num": 28.6353, "lon_num": 77.225},
    {"iso2_cd": "SG", "iso3_cd": "SGP", "ctry_nm": "Singapore", "rgn_nm": "East Asia & Pacific", "inc_lvl_cd": "High income", "cap_city_nm": "Singapore", "lat_num": 1.2894, "lon_num": 103.85},
    {"iso2_cd": "NL", "iso3_cd": "NLD", "ctry_nm": "Netherlands", "rgn_nm": "Europe & Central Asia", "inc_lvl_cd": "High income", "cap_city_nm": "Amsterdam", "lat_num": 52.3738, "lon_num": 4.8909},
    {"iso2_cd": "US", "iso3_cd": "USA", "ctry_nm": "United States", "rgn_nm": "North America", "inc_lvl_cd": "High income", "cap_city_nm": "Washington D.C.", "lat_num": 38.8895, "lon_num": -77.032},
    {"iso2_cd": "JP", "iso3_cd": "JPN", "ctry_nm": "Japan", "rgn_nm": "East Asia & Pacific", "inc_lvl_cd": "High income", "cap_city_nm": "Tokyo", "lat_num": 35.67, "lon_num": 139.77},
    {"iso2_cd": "GB", "iso3_cd": "GBR", "ctry_nm": "United Kingdom", "rgn_nm": "Europe & Central Asia", "inc_lvl_cd": "High income", "cap_city_nm": "London", "lat_num": 51.5002, "lon_num": -0.1262},
    {"iso2_cd": "AE", "iso3_cd": "ARE", "ctry_nm": "United Arab Emirates", "rgn_nm": "Middle East & North Africa", "inc_lvl_cd": "High income", "cap_city_nm": "Abu Dhabi", "lat_num": 24.4764, "lon_num": 54.3705},
    {"iso2_cd": "BR", "iso3_cd": "BRA", "ctry_nm": "Brazil", "rgn_nm": "Latin America & Caribbean", "inc_lvl_cd": "Upper middle income", "cap_city_nm": "Brasilia", "lat_num": -15.7801, "lon_num": -47.9292},
]

_FALLBACK_PORTS = [
    {"wpi_port_id": 48610, "wpi_port_name": "MUMBAI", "state": "Maharashtra", "country": "India", "latitude": 18.93, "longitude": 72.83, "channel_depth_min_m": 12.2, "port_size": "Major"},
    {"wpi_port_id": 50000, "wpi_port_name": "SINGAPORE", "state": "Singapore", "country": "Singapore", "latitude": 1.26, "longitude": 103.82, "channel_depth_min_m": 16.0, "port_size": "Major"},
    {"wpi_port_id": 31140, "wpi_port_name": "ROTTERDAM", "state": "South Holland", "country": "Netherlands", "latitude": 51.92, "longitude": 4.48, "channel_depth_min_m": 22.0, "port_size": "Major"},
    {"wpi_port_id": 16080, "wpi_port_name": "LOS ANGELES", "state": "California", "country": "United States", "latitude": 33.73, "longitude": -118.27, "channel_depth_min_m": 16.2, "port_size": "Major"},
    {"wpi_port_id": 61567, "wpi_port_name": "HIMEJI", "state": "Hyogo", "country": "Japan", "latitude": 34.75, "longitude": 134.63, "channel_depth_min_m": 20.1, "port_size": "Minor"},
    {"wpi_port_id": 32220, "wpi_port_name": "ABERDEEN", "state": "Scotland", "country": "United Kingdom", "latitude": 57.15, "longitude": -2.08, "channel_depth_min_m": 14.2, "port_size": "Minor"},
    {"wpi_port_id": 48270, "wpi_port_name": "DUBAI", "state": "Dubai", "country": "United Arab Emirates", "latitude": 25.27, "longitude": 55.28, "channel_depth_min_m": 15.0, "port_size": "Major"},
    {"wpi_port_id": 12925, "wpi_port_name": "SANTOS", "state": "Sao Paulo", "country": "Brazil", "latitude": -23.95, "longitude": -46.33, "channel_depth_min_m": 15.0, "port_size": "Major"},
]

_VESSEL_NAMES = [
    "MV Oceanic Horizon", "SS Meridian Star", "MV Coastal Vanguard",
    "MV Pacific Pioneer", "MT Coral Crest", "MV Nordic Trade",
    "MV Atlas Carrier", "SS Harbor Dawn", "MV Emerald Wave",
    "MV Horizon Express", "MT Amber Current", "MV Maritime Pulse",
]

_COUNTRY_ALIASES = {
    "u.s.a.": "US",
    "united states": "US",
    "u.k.": "GB",
    "united kingdom": "GB",
    "u.a.e.": "AE",
    "united arab emirates": "AE",
    "korea, south": "KR",
    "korea, republic of": "KR",
    "russia": "RU",
    "iran": "IR",
    "vietnam": "VN",
    "venezuela": "VE",
    "egypt": "EG",
    "turkey": "TR",
    "turkiye": "TR",
}


def seed_demo_data(
    settings: Settings,
    db: DatabaseManager,
    embedder: EmbeddingService,
    object_store: ObjectStore,
    force_download: bool = False,
) -> dict[str, Any]:
    """Ensure real datasets are cached, persisted to object store, and loaded into SQL tables."""
    seed_dir = Path(settings.seed_data_dir)
    seed_dir.mkdir(parents=True, exist_ok=True)
    countries = _load_or_download_countries(seed_dir / "world_bank_countries.json", force_download)
    ports = _load_or_download_ports(seed_dir / "world_ports.json", force_download)

    object_store.put_json("seed/world_bank_countries.json", {"count": len(countries), "sample": countries[:10]})
    object_store.put_json("seed/world_ports.json", {"count": len(ports), "sample": ports[:10]})

    # Build country lookup map
    ctry_by_name: dict[str, str] = {}
    for c in countries:
        iso2 = str(c["iso2_cd"]).upper()
        name = str(c["ctry_nm"]).strip().lower()
        ctry_by_name[name] = iso2
        if "," in name:
            ctry_by_name[name.split(",")[0].strip()] = iso2

    rng = random.Random(42)
    base_time = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)

    with db.engine.begin() as conn:
        existing_ctry = conn.execute(text("SELECT COUNT(*) FROM ref_ctry_iso_lkup")).scalar() or 0
        if existing_ctry == 0 or force_download:
            for c in countries:
                _upsert_country(conn, db.dialect, c)

        existing_ports = conn.execute(text("SELECT COUNT(*) FROM lrit_ddp_regular_mst")).scalar() or 0
        port_codes: list[tuple[str, str, str]] = []
        if existing_ports == 0 or force_download:
            for idx, p in enumerate(ports[:240]):
                code = f"LRIT-{p.get('wpi_port_id') or (90000 + idx)}"
                pname = str(p.get("wpi_port_name") or p.get("point_of_interest") or f"PORT_{idx}").strip()
                cname = str(p.get("country") or "").strip()
                iso2 = _resolve_iso2(cname, ctry_by_name)
                size_raw = str(p.get("port_size") or "").lower()
                hbr_cd = {"major": "LRG", "medium": "MED", "minor": "SML", "very small": "VSM"}.get(size_raw, "UNK")
                depth = p.get("channel_depth_min_m") or p.get("cargo_pier_depth_min_m")
                tenant = TENANTS[idx % len(TENANTS)]
                stat = "ACT" if idx % 11 != 0 else "INA"
                crtd = (base_time + timedelta(days=idx % 120)).isoformat()
                rec = {
                    "mst_cd": code,
                    "prt_nm": pname,
                    "iso_ctry_id": iso2,
                    "rgn_txt": str(p.get("state") or cname or "Unknown")[:160],
                    "lat_dec": _to_float(p.get("latitude")),
                    "lon_dec": _to_float(p.get("longitude")),
                    "hbr_sz_cd": hbr_cd,
                    "ch_dpth_m": _to_float(depth),
                    "stat_flg": stat,
                    "tenant_id": tenant,
                    "crtd_dt": crtd,
                }
                _upsert_port(conn, db.dialect, rec)
                port_codes.append((code, tenant, pname))
        else:
            rows = conn.execute(text("SELECT mst_cd, tenant_id, prt_nm FROM lrit_ddp_regular_mst")).fetchall()
            port_codes = [(r[0], r[1], r[2]) for r in rows]

        existing_reqs = conn.execute(text("SELECT COUNT(*) FROM portal_coastal_request")).scalar() or 0
        if (existing_reqs == 0 or force_download) and port_codes:
            statuses = ["PENDING", "APPROVED", "IN_TRANSIT", "CLEARED", "HOLD"]
            priorities = ["STD", "EXP", "CRT"]
            pay_states = ["PAID", "OPEN", "OVERDUE", "PARTIAL"]
            for i in range(180):
                mst_cd, tenant, pname = port_codes[i % len(port_codes)]
                req_id = f"CRQ-{2026000 + i}"
                status = rng.choices(statuses, weights=[28, 22, 18, 24, 8])[0]
                prio = rng.choices(priorities, weights=[62, 28, 10])[0]
                sub_dt = base_time + timedelta(days=rng.randint(0, 180), hours=rng.randint(0, 23))
                clr_dt = (sub_dt + timedelta(hours=rng.randint(6, 96))).isoformat() if status in ("APPROVED", "CLEARED") else None
                notes = f"Coastal berth clearance bound for {pname}" if i % 4 != 0 else None
                req_rec = {
                    "req_id": req_id,
                    "tenant_id": tenant,
                    "vessel_imo": f"IMO{9100000 + i * 37}",
                    "vessel_nm": _VESSEL_NAMES[i % len(_VESSEL_NAMES)],
                    "dest_mst_cd": mst_cd,
                    "req_status_cd": status,
                    "cargo_mt": round(rng.uniform(450.0, 48000.0), 1),
                    "priority_lvl": prio,
                    "clearance_notes": notes,
                    "submitted_at": sub_dt.isoformat(),
                    "clearance_dt": clr_dt,
                }
                _upsert_request(conn, db.dialect, req_rec)

                inv_rec = {
                    "inv_id": f"INV-{77000 + i}",
                    "tenant_id": tenant,
                    "req_id": req_id,
                    "inv_amt_usd": round(rng.uniform(3200.0, 145000.0), 2),
                    "pay_stat_cd": pay_states[i % len(pay_states)],
                    "due_dt": (sub_dt + timedelta(days=30)).date().isoformat(),
                    "settled_dt": (sub_dt + timedelta(days=18)).date().isoformat() if pay_states[i % len(pay_states)] == "PAID" else None,
                    "tax_ref_no": f"TAX-{tenant[:4].upper()}-{1000 + i}" if i % 5 != 0 else None,
                }
                _upsert_invoice(conn, db.dialect, inv_rec)

            # Seed sample AI traces (RLS-protected)
            sample_traces = [
                ("TRC-001", "acme_maritime", "Count pending coastal requests", "SELECT COUNT(*) FROM portal_coastal_request WHERE tenant_id = 'acme_maritime' AND req_status_cd = 'PENDING'", "Resolved cryptic column req_status_cd via SchemaPulse contract.", "grounded", 42.5),
                ("TRC-002", "globex_logistics", "Top overdue freight invoices", "SELECT inv_id, inv_amt_usd FROM txn_frt_inv_hdr WHERE tenant_id = 'globex_logistics' AND pay_stat_cd = 'OVERDUE' ORDER BY inv_amt_usd DESC LIMIT 10", "Mapped 'freight invoices' to legacy txn_frt_inv_hdr using semantic dictionary.", "grounded", 55.1),
                ("TRC-003", "nimbus_ports", "Active deep water port stations", "SELECT mst_cd, prt_nm, ch_dpth_m FROM lrit_ddp_regular_mst WHERE tenant_id = 'nimbus_ports' AND stat_flg = 'ACT' AND ch_dpth_m > 12 LIMIT 25", "Mapped 'port stations' to lrit_ddp_regular_mst via /schema/context.", "grounded", 38.9),
            ]
            for tr in sample_traces:
                exists = conn.execute(text("SELECT trace_id FROM ai_chat_traces WHERE trace_id = :id"), {"id": tr[0]}).fetchone()
                if not exists:
                    conn.execute(
                        text(
                            "INSERT INTO ai_chat_traces (trace_id, tenant_id, user_query, generated_sql, thinking_trace, grounding_status, latency_ms) "
                            "VALUES (:id, :tid, :q, :sql, :tt, :st, :lat)"
                        ),
                        {"id": tr[0], "tid": tr[1], "q": tr[2], "sql": tr[3], "tt": tr[4], "st": tr[5], "lat": tr[6]},
                    )

        # Seed sample AI embeddings in pgvector / SQLite
        existing_emb = conn.execute(text("SELECT COUNT(*) FROM ai_doc_embeddings")).scalar() or 0
        if existing_emb == 0 or force_download:
            snippets = [
                ("DOC-001", "acme_maritime", "lrit_ddp_regular_mst", "LRIT DDP regular master port registry maps legacy vessel station codes to physical maritime ports and channel depths."),
                ("DOC-002", "globex_logistics", "portal_coastal_request", "Coastal clearance requests track vessel IMO numbers, destination port codes, cargo weight in metric tons, and approval statuses."),
                ("DOC-003", "nimbus_ports", "txn_frt_inv_hdr", "Freight invoice headers store USD charges, payment settlement status codes, due dates, and optional tax reference numbers."),
            ]
            vecs = embedder.embed([s[3] for s in snippets])
            for (did, tid, tbl, content), vec in zip(snippets, vecs, strict=True):
                exists = conn.execute(text("SELECT doc_id FROM ai_doc_embeddings WHERE doc_id = :id"), {"id": did}).fetchone()
                if exists:
                    continue
                if db.dialect == "postgresql" and db.pgvector_available:
                    vec_lit = "[" + ",".join(f"{x:.6f}" for x in vec) + "]"
                    conn.execute(
                        text(
                            "INSERT INTO ai_doc_embeddings (doc_id, tenant_id, source_table, content, metadata_json, embedding) "
                            "VALUES (:id, :tid, :tbl, :content, CAST(:meta AS jsonb), CAST(:vec AS vector))"
                        ),
                        {"id": did, "tid": tid, "tbl": tbl, "content": content, "meta": json.dumps({"seeded": True}), "vec": vec_lit},
                    )
                else:
                    conn.execute(
                        text(
                            "INSERT INTO ai_doc_embeddings (doc_id, tenant_id, source_table, content, metadata_json, embedding_json) "
                            "VALUES (:id, :tid, :tbl, :content, :meta, :vec)"
                        ),
                        {"id": did, "tid": tid, "tbl": tbl, "content": content, "meta": json.dumps({"seeded": True}), "vec": json.dumps(vec[:16])},
                    )

        # Optionally seed YugabyteDB target tables when available
        if db.yugabyte_engine is not None:
            _seed_yugabyte(db, port_codes)

        summary = {
            "countries": conn.execute(text("SELECT COUNT(*) FROM ref_ctry_iso_lkup")).scalar() or 0,
            "ports": conn.execute(text("SELECT COUNT(*) FROM lrit_ddp_regular_mst")).scalar() or 0,
            "coastal_requests": conn.execute(text("SELECT COUNT(*) FROM portal_coastal_request")).scalar() or 0,
            "invoices": conn.execute(text("SELECT COUNT(*) FROM txn_frt_inv_hdr")).scalar() or 0,
            "ai_traces": conn.execute(text("SELECT COUNT(*) FROM ai_chat_traces")).scalar() or 0,
            "ai_embeddings": conn.execute(text("SELECT COUNT(*) FROM ai_doc_embeddings")).scalar() or 0,
            "object_store_mode": object_store.mode,
        }

    log_event("seed.completed", **summary)
    return summary


def _seed_yugabyte(db: DatabaseManager, port_codes: list[tuple[str, str, str]]) -> None:
    if db.yugabyte_engine is None or not port_codes:
        return
    try:
        ddl_path = Path(__file__).resolve().parents[3] / "infra" / "yugabyte" / "init-yugabyte.sql"
        with db.yugabyte_engine.begin() as conn:
            if ddl_path.exists():
                conn.execute(text(ddl_path.read_text(encoding="utf-8")))
            cnt = conn.execute(text("SELECT COUNT(*) FROM regional_fleet_manifest")).scalar() or 0
            if cnt == 0:
                for i in range(15):
                    orig, tid, _ = port_codes[i % len(port_codes)]
                    dest = port_codes[(i + 3) % len(port_codes)][0]
                    conn.execute(
                        text(
                            "INSERT INTO regional_fleet_manifest (manifest_id, tenant_id, imo_code, origin_prt_cd, dest_prt_cd, voyage_stat_cd) "
                            "VALUES (:mid, :tid, :imo, :orig, :dest, :st) ON CONFLICT (manifest_id) DO NOTHING"
                        ),
                        {"mid": f"MAN-{100 + i}", "tid": tid, "imo": f"IMO94{10000 + i}", "orig": orig, "dest": dest, "st": "ENROUTE" if i % 2 == 0 else "DOCKED"},
                    )
                    conn.execute(
                        text(
                            "INSERT INTO legacy_berth_alloc_hst (alloc_seq_id, tenant_id, prt_cd, berth_no, util_pct) "
                            "VALUES (:aid, :tid, :prt, :berth, :util) ON CONFLICT (alloc_seq_id) DO NOTHING"
                        ),
                        {"aid": f"BAL-{500 + i}", "tid": tid, "prt": dest, "berth": f"B{(i % 6) + 1}", "util": round(48.0 + (i * 3.1) % 45.0, 1)},
                    )
    except Exception as exc:
        log_event("seed.yugabyte_skipped", level="WARNING", error=str(exc))


def _load_or_download_countries(path: Path, force: bool) -> list[dict[str, Any]]:
    if not force and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data:
                return data
        except Exception:
            pass
    try:
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            resp = client.get(WORLD_BANK_URL)
            resp.raise_for_status()
            payload = resp.json()
            rows = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
            cleaned = [
                {
                    "iso2_cd": str(r.get("iso2Code", "")).upper(),
                    "iso3_cd": str(r.get("id", "")).upper(),
                    "ctry_nm": str(r.get("name", "")).strip(),
                    "rgn_nm": (r.get("region") or {}).get("value", ""),
                    "inc_lvl_cd": (r.get("incomeLevel") or {}).get("value", ""),
                    "cap_city_nm": r.get("capitalCity", ""),
                    "lat_num": _to_float(r.get("latitude")),
                    "lon_num": _to_float(r.get("longitude")),
                }
                for r in rows
                if r.get("iso2Code") and (r.get("region") or {}).get("id") != "NA"
            ]
            if cleaned:
                path.write_text(json.dumps(cleaned, indent=2), encoding="utf-8")
                log_event("seed.downloaded_world_bank", count=len(cleaned))
                return cleaned
    except Exception as exc:
        log_event("seed.world_bank_fallback", level="WARNING", error=str(exc))
    return list(_FALLBACK_COUNTRIES)


def _load_or_download_ports(path: Path, force: bool) -> list[dict[str, Any]]:
    if not force and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data:
                return data
        except Exception:
            pass
    try:
        with httpx.Client(timeout=25.0, follow_redirects=True) as client:
            resp = client.get(PORTS_URL)
            resp.raise_for_status()
            raw = resp.json()
            items = raw.get("ports", raw) if isinstance(raw, dict) else raw
            # Prioritize WPI-enriched ports with real depths and sizes
            enriched = [p for p in items if p.get("wpi_port_name") and p.get("country")] if isinstance(items, list) else []
            subset = enriched[:500]
            if subset:
                path.write_text(json.dumps(subset, indent=2), encoding="utf-8")
                log_event("seed.downloaded_world_ports", count=len(subset))
                return subset
    except Exception as exc:
        log_event("seed.world_ports_fallback", level="WARNING", error=str(exc))
    return list(_FALLBACK_PORTS)


def _resolve_iso2(country_name: str, ctry_by_name: dict[str, str]) -> str | None:
    low = country_name.strip().lower()
    if low in _COUNTRY_ALIASES:
        cand = _COUNTRY_ALIASES[low]
        if cand in ctry_by_name.values():
            return cand
    if low in ctry_by_name:
        return ctry_by_name[low]
    for name, iso2 in ctry_by_name.items():
        if low and (low in name or name in low):
            return iso2
    return None


def _to_float(val: object) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _upsert_country(conn: Any, dialect: str, rec: dict[str, Any]) -> None:
    if dialect == "postgresql":
        conn.execute(
            text(
                "INSERT INTO ref_ctry_iso_lkup (iso2_cd, iso3_cd, ctry_nm, rgn_nm, inc_lvl_cd, cap_city_nm, lat_num, lon_num) "
                "VALUES (:iso2_cd, :iso3_cd, :ctry_nm, :rgn_nm, :inc_lvl_cd, :cap_city_nm, :lat_num, :lon_num) "
                "ON CONFLICT (iso2_cd) DO NOTHING"
            ),
            rec,
        )
    else:
        conn.execute(
            text(
                "INSERT OR IGNORE INTO ref_ctry_iso_lkup (iso2_cd, iso3_cd, ctry_nm, rgn_nm, inc_lvl_cd, cap_city_nm, lat_num, lon_num) "
                "VALUES (:iso2_cd, :iso3_cd, :ctry_nm, :rgn_nm, :inc_lvl_cd, :cap_city_nm, :lat_num, :lon_num)"
            ),
            rec,
        )


def _upsert_port(conn: Any, dialect: str, rec: dict[str, Any]) -> None:
    if dialect == "postgresql":
        conn.execute(
            text(
                "INSERT INTO lrit_ddp_regular_mst (mst_cd, prt_nm, iso_ctry_id, rgn_txt, lat_dec, lon_dec, hbr_sz_cd, ch_dpth_m, stat_flg, tenant_id, crtd_dt) "
                "VALUES (:mst_cd, :prt_nm, :iso_ctry_id, :rgn_txt, :lat_dec, :lon_dec, :hbr_sz_cd, :ch_dpth_m, :stat_flg, :tenant_id, :crtd_dt) "
                "ON CONFLICT (mst_cd) DO NOTHING"
            ),
            rec,
        )
    else:
        conn.execute(
            text(
                "INSERT OR IGNORE INTO lrit_ddp_regular_mst (mst_cd, prt_nm, iso_ctry_id, rgn_txt, lat_dec, lon_dec, hbr_sz_cd, ch_dpth_m, stat_flg, tenant_id, crtd_dt) "
                "VALUES (:mst_cd, :prt_nm, :iso_ctry_id, :rgn_txt, :lat_dec, :lon_dec, :hbr_sz_cd, :ch_dpth_m, :stat_flg, :tenant_id, :crtd_dt)"
            ),
            rec,
        )


def _upsert_request(conn: Any, dialect: str, rec: dict[str, Any]) -> None:
    if dialect == "postgresql":
        conn.execute(
            text(
                "INSERT INTO portal_coastal_request (req_id, tenant_id, vessel_imo, vessel_nm, dest_mst_cd, req_status_cd, cargo_mt, priority_lvl, clearance_notes, submitted_at, clearance_dt) "
                "VALUES (:req_id, :tenant_id, :vessel_imo, :vessel_nm, :dest_mst_cd, :req_status_cd, :cargo_mt, :priority_lvl, :clearance_notes, :submitted_at, :clearance_dt) "
                "ON CONFLICT (req_id) DO NOTHING"
            ),
            rec,
        )
    else:
        conn.execute(
            text(
                "INSERT OR IGNORE INTO portal_coastal_request (req_id, tenant_id, vessel_imo, vessel_nm, dest_mst_cd, req_status_cd, cargo_mt, priority_lvl, clearance_notes, submitted_at, clearance_dt) "
                "VALUES (:req_id, :tenant_id, :vessel_imo, :vessel_nm, :dest_mst_cd, :req_status_cd, :cargo_mt, :priority_lvl, :clearance_notes, :submitted_at, :clearance_dt)"
            ),
            rec,
        )


def _upsert_invoice(conn: Any, dialect: str, rec: dict[str, Any]) -> None:
    if dialect == "postgresql":
        conn.execute(
            text(
                "INSERT INTO txn_frt_inv_hdr (inv_id, tenant_id, req_id, inv_amt_usd, pay_stat_cd, due_dt, settled_dt, tax_ref_no) "
                "VALUES (:inv_id, :tenant_id, :req_id, :inv_amt_usd, :pay_stat_cd, :due_dt, :settled_dt, :tax_ref_no) "
                "ON CONFLICT (inv_id) DO NOTHING"
            ),
            rec,
        )
    else:
        conn.execute(
            text(
                "INSERT OR IGNORE INTO txn_frt_inv_hdr (inv_id, tenant_id, req_id, inv_amt_usd, pay_stat_cd, due_dt, settled_dt, tax_ref_no) "
                "VALUES (:inv_id, :tenant_id, :req_id, :inv_amt_usd, :pay_stat_cd, :due_dt, :settled_dt, :tax_ref_no)"
            ),
            rec,
        )
