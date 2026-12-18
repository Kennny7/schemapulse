"""Download real public maritime port and World Bank country reference data for SchemaPulse."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

WORLD_BANK_URL = "https://api.worldbank.org/v2/country?format=json&per_page=320"
PORTS_URL = "https://raw.githubusercontent.com/tayljordan/ports/main/ports.json"


def download_datasets(target_dir: Path, force: bool = False) -> dict[str, int]:
    target_dir.mkdir(parents=True, exist_ok=True)
    countries_path = target_dir / "world_bank_countries.json"
    ports_path = target_dir / "world_ports.json"
    stats: dict[str, int] = {}

    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        if force or not countries_path.exists():
            print(f"Downloading World Bank countries from {WORLD_BANK_URL} ...")
            resp = client.get(WORLD_BANK_URL)
            resp.raise_for_status()
            payload = resp.json()
            rows = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
            cleaned = [
                {
                    "iso2_cd": r.get("iso2Code", ""),
                    "iso3_cd": r.get("id", ""),
                    "ctry_nm": r.get("name", ""),
                    "rgn_nm": (r.get("region") or {}).get("value", ""),
                    "inc_lvl_cd": (r.get("incomeLevel") or {}).get("value", ""),
                    "cap_city_nm": r.get("capitalCity", ""),
                    "lat_num": _to_float(r.get("latitude")),
                    "lon_num": _to_float(r.get("longitude")),
                }
                for r in rows
                if r.get("iso2Code") and r.get("region", {}).get("id") != "NA"
            ]
            countries_path.write_text(json.dumps(cleaned, indent=2), encoding="utf-8")
            stats["countries"] = len(cleaned)
        else:
            stats["countries"] = len(json.loads(countries_path.read_text(encoding="utf-8")))

        if force or not ports_path.exists():
            print(f"Downloading World Port Index dataset from {PORTS_URL} ...")
            resp = client.get(PORTS_URL)
            resp.raise_for_status()
            raw = resp.json()
            items = raw.get("ports", raw) if isinstance(raw, dict) else raw
            # Keep compact curated subset of 500 diverse global ports for fast demos and seeding
            subset = items[:500] if isinstance(items, list) else []
            ports_path.write_text(json.dumps(subset, indent=2), encoding="utf-8")
            stats["ports"] = len(subset)
        else:
            stats["ports"] = len(json.loads(ports_path.read_text(encoding="utf-8")))

    return stats


def _to_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    force_flag = "--force" in sys.argv
    out_dir = Path(__file__).resolve().parent.parent / "data" / "seed"
    result = download_datasets(out_dir, force=force_flag)
    print(f"Seed snapshot ready at {out_dir}: {result}")
