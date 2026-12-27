"""Tests for Data Health audit actions and cross-export record-level deduplication."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from src.analytics.kpis import compute_kpi_summary
from src.api.app import create_app
from src.api.auth import issue_token
from src.warehouse.engine import RetailWarehouse


def test_cross_export_reordered_and_changed_timestamp_deduplication(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "cross_exp.duckdb")
    wh.register_retailer_and_source("t_ce", "r1", "Mart", "pos", "POS", "transaction")
    base_map = {
        "bill": "source_txn_id",
        "store": "store_id",
        "sku": "product_id",
        "dt": "business_date",
        "qty": "units_sold",
        "net": "net_sales_amt",
    }

    # Upload A: original export
    df_a = pd.DataFrame(
        {
            "bill": ["INV-1001", "INV-1002"],
            "store": ["S1", "S1"],
            "sku": ["SKU-A", "SKU-B"],
            "dt": ["2026-12-01", "2026-12-01"],
            "qty": [2, 3],
            "net": [200.0, 150.0],
        }
    )
    da = wh.detect_schema_drift("t_ce", "pos", {c: str(df_a[c].dtype) for c in df_a.columns})
    mv = wh.save_approved_mapping("t_ce", "pos", da.schema_version_id, "owner", base_map, "exclusive", "pcs")
    ra = wh.ingest_sales("t_ce", "r1", "pos", "exp_a.csv", "sha_a", df_a, base_map, mv, "exclusive", "pcs")
    assert ra.status == "loaded"
    assert ra.silver_valid_rows == 2
    assert ra.warehouse_net_total == 350.0

    # Upload B: same invoices in REVERSED row order, new file SHA-256
    df_b = df_a.iloc[[1, 0]].reset_index(drop=True)
    rb = wh.ingest_sales("t_ce", "r1", "pos", "exp_b.csv", "sha_b", df_b, base_map, mv, "exclusive", "pcs")
    assert rb.status == "loaded"
    assert rb.silver_valid_rows == 0
    assert rb.quarantined_rows == 2
    assert rb.reconciliation_passed is True
    assert set(wh.get_quarantine_df("t_ce", rb.upload_id)["rule_id"].tolist()) == {"DQ_DUPLICATE_TXN"}

    # Upload C: same invoices with a CHANGED export_timestamp column, new file SHA-256
    df_c = df_a.copy()
    df_c["export_timestamp"] = ["2026-12-05T09:00:00Z", "2026-12-05T09:00:00Z"]
    map_c = dict(base_map, export_timestamp="unmapped_ignore")
    rc = wh.ingest_sales(
        "t_ce", "r1", "pos", "exp_c.csv", "sha_c", df_c, map_c, mv, "exclusive", "pcs", allow_drift_override=True
    )
    assert rc.status == "loaded"
    assert rc.silver_valid_rows == 0
    assert rc.quarantined_rows == 2
    assert rc.reconciliation_passed is True

    # KPI net sales MUST remain exactly 350.0 (zero inflation across exports A, B, C)
    summary = compute_kpi_summary(wh, "t_ce")
    assert summary.net_sales_amt == 350.0
    assert summary.net_units == 5.0
    wh.close()


def test_data_health_actions_audit_history_and_kpi_isolation(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "dh_act.duckdb")
    client = TestClient(app)
    tok_writer = issue_token("t_dh", "manager", "analyst")
    tok_viewer = issue_token("t_dh", "auditor", "viewer")
    hw = {"Authorization": f"Bearer {tok_writer}"}
    hv = {"Authorization": f"Bearer {tok_viewer}"}

    client.post(
        "/sources/register",
        headers=hw,
        json={"retailer_id": "r1", "retailer_name": "Shop", "source_id": "pos", "source_name": "POS", "grain_type": "transaction"},
    )
    csv_bytes = b"bill,store,sku,dt,qty,net\nI1,S1,P1,2026-12-01,2,200\nI2,S1,P2,BAD_DATE,5,500\n"
    prof = client.post(
        "/ingest/profile-and-propose",
        headers=hw,
        data={"source_id": "pos"},
        files={"file": ("bad.csv", csv_bytes, "text/csv")},
    ).json()
    client.post(
        "/ingest/approve-and-load",
        headers=hw,
        json={
            "staging_id": prof["staging_id"],
            "retailer_id": "r1",
            "source_id": "pos",
            "mappings": {
                "bill": "source_txn_id",
                "store": "store_id",
                "sku": "product_id",
                "dt": "business_date",
                "qty": "units_sold",
                "net": "net_sales_amt",
            },
            "tax_mode": "exclusive",
            "unit_of_measure": "pcs",
            "grain_type": "transaction",
        },
    )

    q_list = client.get("/data-health/quarantine", headers=hw).json()["rows"]
    assert len(q_list) == 1
    qid = q_list[0]["quarantine_id"]

    # Viewer role cannot mutate quarantine state
    r_403 = client.post(f"/data-health/quarantine/{qid}/action", headers=hv, json={"decision": "ignore", "reason": "nope"})
    assert r_403.status_code == 403

    # Missing reason on ignore/resolve -> 400
    r_400 = client.post(f"/data-health/quarantine/{qid}/action", headers=hw, json={"decision": "ignore", "reason": "   "})
    assert r_400.status_code == 400

    # Review -> Ignore -> Resolve transitions
    a1 = client.post(f"/data-health/quarantine/{qid}/action", headers=hw, json={"decision": "review", "reason": "Checking bill"}).json()
    assert a1["previous_status"] == "quarantined" and a1["resulting_status"] == "under_review"

    a2 = client.post(f"/data-health/quarantine/{qid}/action", headers=hw, json={"decision": "ignore", "reason": "Approved test row"}).json()
    assert a2["previous_status"] == "under_review" and a2["resulting_status"] == "ignored_exception"
    assert a2["eligible_for_kpis"] is False

    a3 = client.post(f"/data-health/quarantine/{qid}/action", headers=hw, json={"decision": "resolve", "reason": "Corrected in source"}).json()
    assert a3["previous_status"] == "ignored_exception" and a3["resulting_status"] == "resolved_pending_reupload"

    # Audit log keeps all 3 decisions, quarantine row is NEVER deleted, and KPI Net Sales stays 200.0 (500.0 excluded!)
    acts = client.get("/data-health/quarantine/actions", headers=hw, params={"quarantine_id": qid}).json()
    assert acts["count"] == 3
    q_after = client.get("/data-health/quarantine", headers=hw).json()["rows"]
    assert len(q_after) == 1
    assert q_after[0]["review_status"] == "resolved_pending_reupload"

    kpis = client.get("/analytics/kpis", headers=hw).json()["summary"]
    assert kpis["net_sales_amt"] == 200.0
    app.state.warehouse.close()
