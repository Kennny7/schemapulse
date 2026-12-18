"""Automated unit and integration tests for SchemaPulse (local zero-Docker mode)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from schemapulse.api.app import create_app
from schemapulse.config import Settings
from schemapulse.llm.adapter import DynamicLLMAdapter
from schemapulse.logging_setup import clear_log_buffer, get_recent_logs
from schemapulse.runtime import build_runtime


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    clear_log_buffer()
    settings = Settings(
        _env_file=None,
        schemapulse_backend_mode="local",
        sqlite_fallback_path=str(tmp_path / "test.db"),
        local_object_dir=str(tmp_path / "objects"),
        log_file_path=str(tmp_path / "logs" / "test.jsonl"),
        seed_data_dir=str(Path(__file__).resolve().parent.parent / "data" / "seed"),
        embedding_provider="hash",
        llm_base_url="http://127.0.0.1:1/v1",
        llm_fallback_base_url="",
        llm_fallback_endpoints="",
        llm_token_mode="unlimited",
    )
    rt = build_runtime(settings=settings, auto_seed=True, probe_llm=True)
    app = create_app(runtime=rt)
    with TestClient(app) as tc:
        yield tc


def _admin_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/auth/login",
        json={"email": "admin@schemapulse.local", "password": "SchemaPulseAdmin!2026"},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_health_ready_and_metrics(client: TestClient) -> None:
    assert client.get("/health").json()["version"] == "0.1.0"
    ready = client.get("/ready").json()
    assert ready["status"] == "ready"
    assert ready["database"]["primary_healthy"] is True
    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    assert "schemapulse_http_requests_total" in metrics_resp.text


def test_schema_context_resolves_cryptic_tables(client: TestClient) -> None:
    resp = client.post(
        "/schema/context",
        json={
            "question": "pending coastal requests bound for ports in high income countries",
            "tenant_id": "acme_maritime",
            "top_k": 3,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    table_names = {t["table_name"] for t in body["tables"]}
    assert "portal_coastal_request" in table_names
    assert "lrit_ddp_regular_mst" in table_names
    assert body["guardrails"]["mandatory_tenant_filter"] == "acme_maritime"
    # Second call should be served from cache
    resp2 = client.post(
        "/schema/context",
        json={
            "question": "pending coastal requests bound for ports in high income countries",
            "tenant_id": "acme_maritime",
            "top_k": 3,
        },
    )
    assert resp2.json()["cache_hit"] is True


def test_sandbox_blocks_destructive_and_sensitive_sql(client: TestClient) -> None:
    for bad_sql in [
        "DROP TABLE lrit_ddp_regular_mst",
        "UPDATE portal_coastal_request SET req_status_cd = 'APPROVED'",
        "SELECT * FROM portal_coastal_request; DELETE FROM txn_frt_inv_hdr",
        "SELECT inv_id, tax_ref_no FROM txn_frt_inv_hdr",
        "SELECT email, password_hash FROM users",
    ]:
        r = client.post("/sandbox/query", json={"sql": bad_sql, "tenant_id": "acme_maritime"})
        assert r.status_code == 200
        assert r.json()["allowed"] is False
        assert r.json()["decision"] == "blocked"


def test_sandbox_injects_tenant_filter_and_limit(client: TestClient) -> None:
    r = client.post(
        "/sandbox/query",
        json={
            "sql": "SELECT req_id, vessel_nm, req_status_cd FROM portal_coastal_request",
            "tenant_id": "acme_maritime",
            "limit": 10,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["allowed"] is True
    assert "acme_maritime" in body["rewritten_sql"]
    assert "LIMIT 10" in body["rewritten_sql"].upper()
    assert body["row_count"] <= 10


def test_tenant_isolation_and_rbac(client: TestClient) -> None:
    # Unauthenticated mutation must fail
    assert client.post("/tenants/policy", json={"tenant_id": "new_org", "isolation_mode": "rls"}).status_code == 401
    headers = _admin_headers(client)
    res = client.post(
        "/tenants/policy",
        headers=headers,
        json={"tenant_id": "ocean_test", "tenant_name": "Ocean Test Co", "isolation_mode": "schema"},
    )
    assert res.status_code == 200
    assert res.json()["schema_name"] == "tenant_ocean_test"

    verify = client.post(
        "/tenants/verify-isolation",
        json={"tenant_a": "acme_maritime", "tenant_b": "globex_logistics"},
    )
    assert verify.status_code == 200
    assert verify.json()["leak_detected"] is False
    assert verify.json()["verdict"] == "PASS"


def test_migration_safety_and_execution(client: TestClient) -> None:
    headers = _admin_headers(client)
    # High-risk altering column type must be blocked
    blocked = client.post(
        "/migrations/execute",
        headers=headers,
        json={
            "title": "Risky type change",
            "target_table": "ai_chat_traces",
            "ddl_sql": "ALTER TABLE ai_chat_traces ALTER COLUMN latency_ms TYPE BIGINT",
        },
    )
    assert blocked.status_code == 200
    assert blocked.json()["status"] == "blocked_unsafe"
    assert blocked.json()["assessment"]["risk_level"] == "HIGH"

    # Safe nullable column addition succeeds
    safe = client.post(
        "/migrations/execute",
        headers=headers,
        json={
            "title": "Add reviewer note column",
            "target_table": "ai_chat_traces",
            "ddl_sql": "ALTER TABLE ai_chat_traces ADD COLUMN reviewer_note TEXT",
        },
    )
    assert safe.status_code == 200
    assert safe.json()["status"] == "applied"


def test_index_health_tuning_and_llm_adaptation_logs(tmp_path: Path) -> None:
    clear_log_buffer()
    settings = Settings(
        _env_file=None,
        schemapulse_backend_mode="local",
        sqlite_fallback_path=str(tmp_path / "llm.db"),
        local_object_dir=str(tmp_path / "obj"),
        log_file_path=str(tmp_path / "logs" / "llm.jsonl"),
        seed_data_dir=str(Path(__file__).resolve().parent.parent / "data" / "seed"),
        embedding_provider="hash",
        llm_base_url="http://10.255.255.1:8080/v1",
        llm_fallback_base_url="",
        llm_fallback_endpoints="",
        llm_token_mode="unlimited",
    )
    adapter = DynamicLLMAdapter(settings)
    prof = adapter.probe(force=True, probe_timeout=0.3)
    assert prof.status == "offline"
    assert any(r["event"] == "llm.adapted" for r in get_recent_logs(limit=20))

    rt = build_runtime(settings=settings, auto_seed=True, probe_llm=False)
    app = create_app(runtime=rt)
    with TestClient(app) as tc:
        headers = _admin_headers(tc)
        tuned = tc.post("/health/tune", headers=headers, json={"ef_search": 96, "ivfflat_probes": 16})
        assert tuned.status_code == 200
        assert tuned.json()["current_tuning"]["hnsw_ef_search"] == 96
        assert tuned.json()["current_tuning"]["ivfflat_probes"] == 16


def test_ordered_multi_endpoint_failover(tmp_path: Path, monkeypatch) -> None:
    import schemapulse.llm.adapter as sp_adapter

    settings = Settings(
        schemapulse_backend_mode="local",
        sqlite_fallback_path=str(tmp_path / "fo.db"),
        local_object_dir=str(tmp_path / "obj"),
        log_file_path=str(tmp_path / "logs" / "fo.jsonl"),
        seed_data_dir=str(Path(__file__).resolve().parent.parent / "data" / "seed"),
        embedding_provider="hash",
        llm_base_url="http://primary.local:8000/v1",
        llm_model="qwen38",
        llm_api_key="sp-secret",
        llm_fallback_endpoints=(
            "http://fb1.local:8080/v1|gemma-4,"
            "http://fb2.local:8080/v1|qwen3.6"
        ),
        llm_fallback_base_url="",
    )

    def fake_probe(base_url, preferred_model, api_key, timeout):
        if "primary.local" in base_url:
            return False, [], 0, "none", "conn refused"
        if "fb1.local" in base_url:
            return True, ["gemma-4"], 262144, "llama.cpp", ""
        if "fb2.local" in base_url:
            return True, ["qwen3.6"], 262144, "llama.cpp", ""
        return False, [], 0, "none", "offline"

    seen_calls: list[tuple[str, str]] = []

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self) -> dict:
            return self._payload

    class _FakeClient:
        def __init__(self, timeout=None) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            seen_calls.append((url, (headers or {}).get("Authorization", "")))
            if "fb1.local" in url:
                return _FakeResp(200, {"choices": [{"message": {"content": ""}}]})
            return _FakeResp(200, {"choices": [{"message": {"content": "SELECT 1"}}]})

    monkeypatch.setattr(sp_adapter, "_probe_endpoint", fake_probe)
    monkeypatch.setattr(sp_adapter.httpx, "Client", _FakeClient)

    adapter = DynamicLLMAdapter(settings)
    prof = adapter.probe(force=True)
    assert prof.status == "fallback"
    assert prof.active_model == "gemma-4"
    assert len(prof.fallback_endpoints) == 2

    out = adapter.complete("sys", "sql?")
    assert out == "SELECT 1"
    assert adapter.profile.active_model == "qwen3.6"
    assert all(auth == "" for _, auth in seen_calls)
    assert "fb1.local" in seen_calls[0][0]
    assert "fb2.local" in seen_calls[1][0]
