"""Release validation gates: Data Health tenant isolation + cross-export dedup edge cases."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from src.analytics.kpis import compute_kpi_summary
from src.api.app import create_app
from src.api.auth import issue_token
from src.warehouse.engine import RetailWarehouse


def test_data_health_cross_tenant_isolation_all_endpoints(tmp_path: Path) -> None:
    """Tenant A must never read, review, ignore, resolve, or inspect action history for Tenant B."""
    app = create_app(db_path=tmp_path / "dh_rls.duckdb")
    client = TestClient(app)
    tok_a = issue_token("tenant_a", "user_a", "analyst")
    tok_b = issue_token("tenant_b", "user_b", "analyst")
    ha = {"Authorization": f"Bearer {tok_a}"}
    hb = {"Authorization": f"Bearer {tok_b}"}

    # Tenant B uploads a file containing a bad row
    client.post(
        "/sources/register",
        headers=hb,
        json={"retailer_id": "rb", "retailer_name": "B Mart", "source_id": "pos_b", "source_name": "POS B", "grain_type": "transaction"},
    )
    prof_b = client.post(
        "/ingest/profile-and-propose",
        headers=hb,
        data={"source_id": "pos_b"},
        files={"file": ("b.csv", b"bill,store,sku,dt,qty,net\nI1,S1,P1,BAD_DATE,2,200\n", "text/csv")},
    ).json()
    client.post(
        "/ingest/approve-and-load",
        headers=hb,
        json={
            "staging_id": prof_b["staging_id"],
            "retailer_id": "rb",
            "source_id": "pos_b",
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

    qb = client.get("/data-health/quarantine", headers=hb).json()
    assert qb["count"] == 1
    qid_b = qb["rows"][0]["quarantine_id"]

    # Tenant B records an action on its own issue
    act_b = client.post(f"/data-health/quarantine/{qid_b}/action", headers=hb, json={"decision": "review", "reason": "B checking"})
    assert act_b.status_code == 200

    # Tenant A CANNOT read Tenant B's quarantine records or action history
    assert client.get("/data-health/quarantine", headers=ha).json()["count"] == 0
    assert client.get("/data-health/quarantine/actions", headers=ha).json()["count"] == 0
    assert client.get("/data-health/quarantine/actions", headers=ha, params={"quarantine_id": qid_b}).json()["count"] == 0

    # Tenant A CANNOT review, ignore, or resolve Tenant B's quarantine record
    for decision in ("review", "ignore", "resolve"):
        r = client.post(
            f"/data-health/quarantine/{qid_b}/action",
            headers=ha,
            json={"decision": decision, "reason": "cross-tenant probe"},
        )
        assert r.status_code == 404, f"Tenant A should not be able to {decision} Tenant B record"

    # Tenant B's record and history remain intact (only 1 action by user_b)
    acts_b = client.get("/data-health/quarantine/actions", headers=hb, params={"quarantine_id": qid_b}).json()
    assert acts_b["count"] == 1
    assert acts_b["actions"][0]["decided_by"] == "user_b"
    app.state.warehouse.close()


def test_cross_export_legitimate_variations_preserved(tmp_path: Path) -> None:
    """Ensure dedup does NOT discard legitimate differences: qty, price, separate invoices, or same-day repeats."""
    wh = RetailWarehouse(tmp_path / "legit_var.duckdb")
    wh.register_retailer_and_source("t_lv", "r1", "Mart", "pos", "POS", "transaction")
    m = {
        "bill": "source_txn_id",
        "store": "store_id",
        "sku": "product_id",
        "dt": "business_date",
        "qty": "units_sold",
        "net": "net_sales_amt",
    }
    df = pd.DataFrame(
        {
            "bill": ["INV-1", "INV-1", "INV-1", "INV-2", "INV-3"],
            "store": ["S1", "S1", "S1", "S1", "S1"],
            "sku": ["SKU-A", "SKU-A", "SKU-A", "SKU-A", "SKU-A"],
            "dt": ["2026-12-01"] * 5,
            "qty": [2, 3, 2, 2, 2],          # row 2 diff qty, row 3 diff price, row 4 separate invoice, row 5 same-day repeat
            "net": [200.0, 300.0, 180.0, 200.0, 200.0],
        }
    )
    d = wh.detect_schema_drift("t_lv", "pos", {c: str(df[c].dtype) for c in df.columns})
    mv = wh.save_approved_mapping("t_lv", "pos", d.schema_version_id, "owner", m, "exclusive", "pcs")
    res = wh.ingest_sales("t_lv", "r1", "pos", "legit.csv", "h_legit", df, m, mv, "exclusive", "pcs")
    assert res.status_code if hasattr(res, "status_code") else True
    assert res.status == "loaded"
    assert res.silver_valid_rows == 5
    assert res.quarantined_rows == 0
    assert res.reconciliation_passed is True
    assert compute_kpi_summary(wh, "t_lv").net_sales_amt == 1080.0
    wh.close()


def test_missing_invoice_id_flags_suspected_duplicate(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "noid.duckdb")
    wh.register_retailer_and_source("t_ni", "r1", "Mart", "pos", "POS", "transaction")
    m = {"store": "store_id", "sku": "product_id", "dt": "business_date", "qty": "units_sold", "net": "net_sales_amt"}
    df = pd.DataFrame(
        {
            "store": ["S1", "S1"],
            "sku": ["SKU-A", "SKU-A"],
            "dt": ["2026-12-01", "2026-12-01"],
            "qty": [2, 2],
            "net": [200.0, 200.0],
        }
    )
    d = wh.detect_schema_drift("t_ni", "pos", {c: str(df[c].dtype) for c in df.columns})
    mv = wh.save_approved_mapping("t_ni", "pos", d.schema_version_id, "owner", m, "exclusive", "pcs")
    res = wh.ingest_sales("t_ni", "r1", "pos", "noid.csv", "h_noid", df, m, mv, "exclusive", "pcs")
    assert res.silver_valid_rows == 1
    assert res.quarantined_rows == 1
    assert res.reconciliation_passed is True
    assert set(wh.get_quarantine_df("t_ni", res.upload_id)["rule_id"].tolist()) == {"DQ_SUSPECTED_DUPLICATE"}
    wh.close()
