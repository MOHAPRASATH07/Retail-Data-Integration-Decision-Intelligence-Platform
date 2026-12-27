"""Phase 6 E2E test: HMAC bearer auth, RBAC, tenant isolation & 5-min demo flow."""

from pathlib import Path
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.api.auth import clear_revoked_tokens, issue_token, revoke_token_jti, verify_token


def test_full_5min_demo_workflow_with_auth_and_isolation(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "e2e.duckdb")
    client = TestClient(app)

    # 1. Missing or tampered bearer token must fail with 401
    assert client.get("/analytics/kpis").status_code == 401
    assert client.get("/analytics/kpis", headers={"Authorization": "Bearer forged.token"}).status_code == 401

    analyst_tok = issue_token("tenant_demo", user_id="owner_1", role="analyst")
    viewer_tok = issue_token("tenant_demo", user_id="viewer_1", role="viewer")
    other_tok = issue_token("other_tenant", user_id="other_1", role="analyst")

    headers = {"Authorization": f"Bearer {analyst_tok}"}
    viewer_headers = {"Authorization": f"Bearer {viewer_tok}"}
    other_headers = {"Authorization": f"Bearer {other_tok}"}

    # Viewer role cannot mutate sources or upload
    assert (
        client.post(
            "/sources/register",
            headers=viewer_headers,
            json={
                "retailer_id": "ret_local",
                "retailer_name": "Local Supermarket",
                "source_id": "pos_feed",
                "source_name": "POS Export",
            },
        ).status_code
        == 403
    )

    # Register source as analyst
    assert (
        client.post(
            "/sources/register",
            headers=headers,
            json={
                "retailer_id": "ret_local",
                "retailer_name": "Local Supermarket",
                "source_id": "pos_feed",
                "source_name": "POS Export",
                "grain_type": "transaction",
            },
        ).status_code
        == 200
    )

    # Upload unfamiliar v1 CSV with 1 invalid date row
    csv_v1 = (
        "receipt_no,product_ref,item_description,bill_dt,units,amount\n"
        "R101,SKU1,Milk 1L,2026-09-01,2,120.0\n"
        "R102,SKU2,Bread,2026-09-01,1,45.0\n"
        "R103,SKU2,Bread,BAD_DT,3,135.0\n"
    ).encode("utf-8")

    prof_res = client.post(
        "/ingest/profile-and-propose",
        headers=headers,
        data={"source_id": "pos_feed"},
        files={"file": ("sales_v1.csv", csv_v1, "text/csv")},
    )
    assert prof_res.status_code == 200
    body = prof_res.json()
    props = {p["source_column"]: p for p in body["proposals"]}
    assert props["amount"]["status"] == "blocked"

    approved_map = {
        "receipt_no": "source_txn_id",
        "product_ref": "product_id",
        "item_description": "product_name",
        "bill_dt": "business_date",
        "units": "units_sold",
        "amount": "net_sales_amt",
    }

    # Cross-tenant staged file access must be denied with 403!
    assert (
        client.post(
            "/ingest/approve-and-load",
            headers=other_headers,
            json={
                "staging_id": body["staging_id"],
                "retailer_id": "ret_local",
                "source_id": "pos_feed",
                "mappings": approved_map,
                "tax_mode": "exclusive",
            },
        ).status_code
        == 403
    )

    load_res = client.post(
        "/ingest/approve-and-load",
        headers=headers,
        json={
            "staging_id": body["staging_id"],
            "retailer_id": "ret_local",
            "source_id": "pos_feed",
            "mappings": approved_map,
            "tax_mode": "exclusive",
            "unit_of_measure": "pcs",
            "grain_type": "transaction",
        },
    )
    assert load_res.status_code == 200
    load_json = load_res.json()
    assert load_json["silver_valid_rows"] == 2
    assert load_json["quarantined_rows"] == 1
    assert load_json["reconciliation_passed"] is True

    # Viewer CAN read KPIs for their own tenant
    kpi_res = client.get("/analytics/kpis", headers=viewer_headers)
    assert kpi_res.status_code == 200
    assert kpi_res.json()["summary"]["net_sales_amt"] == 165.0
    assert kpi_res.json()["summary"]["status"] == "VERIFIED"

    # Upload v2 with renamed column & overlapping R101
    csv_v2 = (
        "receipt_no,product_ref,item_description,bill_dt,units,net_revenue\n"
        "R101,SKU1,Milk 1L,2026-09-01,2,120.0\n"
        "R104,SKU3,Butter,2026-09-02,2,200.0\n"
    ).encode("utf-8")
    prof_v2 = client.post(
        "/ingest/profile-and-propose",
        headers=headers,
        data={"source_id": "pos_feed"},
        files={"file": ("sales_v2.csv", csv_v2, "text/csv")},
    ).json()
    assert prof_v2["drift"]["has_drift"] is True

    approved_v2 = dict(approved_map)
    approved_v2.pop("amount")
    approved_v2["net_revenue"] = "net_sales_amt"
    load_v2 = client.post(
        "/ingest/approve-and-load",
        headers=headers,
        json={
            "staging_id": prof_v2["staging_id"],
            "retailer_id": "ret_local",
            "source_id": "pos_feed",
            "mappings": approved_v2,
            "tax_mode": "exclusive",
            "unit_of_measure": "pcs",
            "grain_type": "transaction",
            "allow_drift_override": True,
        },
    ).json()
    assert load_v2["silver_valid_rows"] == 1
    assert load_v2["quarantined_rows"] == 1

    assert client.get("/analytics/kpis", headers=headers).json()["summary"]["net_sales_amt"] == 365.0

    # Q&A supported vs refusal
    assert client.post("/analytics/qa", headers=headers, json={"question": "What are total sales?"}).json()["answered"] is True
    assert client.post("/analytics/qa", headers=headers, json={"question": "What is my stockout rate?"}).json()["answered"] is False

    # Other tenant sees EMPTY
    assert client.get("/analytics/kpis", headers=other_headers).json()["summary"]["status"] == "EMPTY"
    app.state.warehouse.close()


def test_meridian_web_app_serves_cleanly(tmp_path: Path) -> None:
    """Verify the Meridian web frontend is served with no-store cache headers and valid static assets."""
    app = create_app(db_path=tmp_path / "web_smoke.duckdb")
    client = TestClient(app)

    idx = client.get("/")
    assert idx.status_code == 200
    assert "no-store" in idx.headers.get("cache-control", "")
    assert "Meridian" in idx.text
    assert "Inventory Snapshot" in idx.text
    assert "System Checks (Developer Diagnostics)" in idx.text

    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200
    app.state.warehouse.close()


def test_api_token_expiry_revocation_rotation_and_endpoint_rbac(tmp_path: Path, monkeypatch) -> None:
    """Challenge C: verify token expiry, jti revocation, key rotation, and viewer RBAC across endpoints."""
    clear_revoked_tokens()
    app = create_app(db_path=tmp_path / "sec.duckdb")
    client = TestClient(app)

    # Expired token -> 401
    expired = issue_token("t1", "u1", "analyst", ttl_seconds=-10)
    assert client.get("/analytics/kpis", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    # Revoked token -> 401
    tok = issue_token("t1", "u1", "analyst")
    ctx = verify_token(tok)
    revoke_token_jti(ctx.jti)
    assert client.get("/analytics/kpis", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    clear_revoked_tokens()

    # Key rotation: token issued under old secret still accepted when in RETAIL_AUTH_PREVIOUS_SECRETS
    monkeypatch.setenv("RETAIL_AUTH_SECRET", "old-secret-v1")
    old_tok = issue_token("t1", "u1", "analyst")
    monkeypatch.setenv("RETAIL_AUTH_SECRET", "new-secret-v2")
    monkeypatch.setenv("RETAIL_AUTH_PREVIOUS_SECRETS", "old-secret-v1")
    assert client.get("/analytics/kpis", headers={"Authorization": f"Bearer {old_tok}"}).status_code == 200

    # Unknown secret rejected -> 401
    monkeypatch.setenv("RETAIL_AUTH_PREVIOUS_SECRETS", "unrelated-secret")
    assert client.get("/analytics/kpis", headers={"Authorization": f"Bearer {old_tok}"}).status_code == 401

    # Viewer blocked on ALL mutating ingestion endpoints (403)
    viewer_tok = issue_token("t1", "v1", "viewer")
    vh = {"Authorization": f"Bearer {viewer_tok}"}
    assert client.post("/ingest/profile-and-propose", headers=vh, data={"source_id": "s1"}, files={"file": ("a.csv", b"a,b\n1,2\n", "text/csv")}).status_code == 403
    assert client.post("/ingest/approve-and-load", headers=vh, json={"staging_id": "stg_x", "retailer_id": "r1", "source_id": "s1", "mappings": {}, "tax_mode": "exclusive"}).status_code == 403
    app.state.warehouse.close()


def test_web_app_static_assets_and_benchmark_endpoints(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "web.duckdb")
    client = TestClient(app)

    index = client.get("/")
    assert index.status_code == 200
    assert "Meridian" in index.text
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert len(client.get("/canonical-fields").json()["fields"]) >= 15

    tok_res = client.post("/auth/token", json={"tenant_id": "web_t", "user_id": "owner", "role": "analyst"})
    assert tok_res.status_code == 200
    tok = tok_res.json()["access_token"]
    bench = client.get("/benchmarks/summary", headers={"Authorization": f"Bearer {tok}"})
    assert bench.status_code == 200
    assert bench.json()["schema_matching"] is not None
    app.state.warehouse.close()
