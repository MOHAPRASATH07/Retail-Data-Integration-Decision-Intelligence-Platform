"""Session 1-3 tests: validated inventory snapshot ingestion, semantic ratio/count guards & test-evidence API."""

from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from src.analytics.kpis import compute_kpi_summary
from src.api.app import create_app
from src.api.auth import issue_token
from src.matching.matchers import HybridMatcher
from src.profiler.profile import profile_dataframe
from src.warehouse.engine import RetailWarehouse


def test_inventory_snapshot_validation_dedup_and_kpi_link(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "inv.duckdb")
    wh.register_retailer_and_source("t_inv", "r1", "Shop", "sales_s", "POS", "transaction")
    wh.register_retailer_and_source("t_inv", "r1", "Shop", "inv_s", "Stock Feed", "snapshot", feed_type="inventory")

    # Seed minimal valid sales so KPI summary evaluates stock availability
    sdf = pd.DataFrame({"bill": ["B1"], "store": ["S1"], "sku": ["P1"], "dt": ["2026-11-01"], "qty": [5], "net": [250.0]})
    sm = {"bill": "source_txn_id", "store": "store_id", "sku": "product_id", "dt": "business_date", "qty": "units_sold", "net": "net_sales_amt"}
    sd = wh.detect_schema_drift("t_inv", "sales_s", {c: str(sdf[c].dtype) for c in sdf.columns})
    smv = wh.save_approved_mapping("t_inv", "sales_s", sd.schema_version_id, "owner", sm, "exclusive", "pcs")
    wh.ingest_sales("t_inv", "r1", "sales_s", "s.csv", "hs1", sdf, sm, smv, "exclusive", "pcs")

    # Inventory upload: 2 valid (1 in-stock, 1 zero-stock OOS), 1 missing stock (MUST NOT coerce to 0!), 1 negative stock
    idf = pd.DataFrame(
        {
            "store_code": ["S1", "S1", "S1", "S1"],
            "sku": ["P1", "P2", "P3", "P4"],
            "snapshot_ts": ["2026-11-01 22:00:00", "2026-11-01 22:00:00", "2026-11-01 22:00:00", "2026-11-01 22:00:00"],
            "stock_on_hand": [20.0, 0.0, None, -5.0],
        }
    )
    im = {"store_code": "store_id", "sku": "product_id", "snapshot_ts": "business_date", "stock_on_hand": "stock_on_hand"}
    idrift = wh.detect_schema_drift("t_inv", "inv_s", {c: str(idf[c].dtype) for c in idf.columns})
    imv = wh.save_approved_mapping("t_inv", "inv_s", idrift.schema_version_id, "owner", im, "not_applicable", "pcs")

    r1 = wh.ingest_inventory_validated(
        "t_inv", "r1", "inv_s", "inv_close.csv", "hi1", idf, im, imv, "closing", "store", "daily"
    )
    assert r1.status == "loaded"
    assert r1.silver_valid_rows == 2
    assert r1.quarantined_rows == 2
    assert r1.reconciliation_passed is True

    q_rules = set(wh.get_quarantine_df("t_inv", r1.upload_id)["rule_id"].tolist())
    assert q_rules == {"DQ_MISSING_STOCK", "DQ_NEGATIVE_STOCK"}

    # Re-upload exact same file -> skipped cleanly
    r_dup_file = wh.ingest_inventory_validated(
        "t_inv", "r1", "inv_s", "inv_close.csv", "hi1", idf, im, imv, "closing", "store", "daily"
    )
    assert r_dup_file.status == "duplicate_file_skipped"

    # Re-upload overlapping timestamp + new timestamp -> 1 duplicate quarantined, 1 new stored!
    idf2 = pd.DataFrame(
        {
            "store_code": ["S1", "S1"],
            "sku": ["P1", "P1"],
            "snapshot_ts": ["2026-11-01 22:00:00", "2026-11-02 22:00:00"],
            "stock_on_hand": [20.0, 15.0],
        }
    )
    r2 = wh.ingest_inventory_validated(
        "t_inv", "r1", "inv_s", "inv_day2.csv", "hi2", idf2, im, imv, "closing", "store", "daily"
    )
    assert r2.silver_valid_rows == 1
    assert r2.quarantined_rows == 1
    assert r2.reconciliation_passed is True

    # KPI summary lights up verified stockout rate: 1 OOS (P2=0) / 3 valid observations = 33.33%
    summary = compute_kpi_summary(wh, "t_inv")
    assert summary.stockout_rate_pct == 33.33
    assert summary.stock_availability_pct == 66.67
    wh.close()


def test_ratio_and_stockout_hour_count_semantic_guards() -> None:
    df = pd.DataFrame(
        {
            "store_id": ["S1", "S2", "S3"],
            "product_id": ["P1", "P2", "P3"],
            "dt": ["2026-11-01", "2026-11-01", "2026-11-01"],
            "discount": [1.0, 0.85, 0.9],
            "stock_hour6_22_cnt": [0, 3, 1],
        }
    )
    prof = profile_dataframe(df, "frn_sample.csv")
    props = {p.source_column: p for p in HybridMatcher(allow_auto_approve=False).propose(prof)}
    assert "scale_ambiguity_ratio_vs_amount" in props["discount"].semantic_flags
    assert "stockout_count_not_on_hand" in props["stock_hour6_22_cnt"].semantic_flags
    assert props["stock_hour6_22_cnt"].status == "blocked"


def test_inventory_upload_and_test_evidence_endpoints(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "api_inv.duckdb")
    client = TestClient(app)
    tok = issue_token("t_api", "owner", "analyst")
    headers = {"Authorization": f"Bearer {tok}"}

    client.post(
        "/sources/register",
        headers=headers,
        json={"retailer_id": "r1", "retailer_name": "Shop", "source_id": "inv_api", "source_name": "Inv", "grain_type": "inventory"},
    )
    inv_csv = b"store_id,product_id,date,stock_on_hand\nS1,P1,2026-11-01,10\nS1,P2,2026-11-01,0\n"
    prof = client.post(
        "/ingest/profile-and-propose",
        headers=headers,
        data={"source_id": "inv_api"},
        files={"file": ("inv.csv", inv_csv, "text/csv")},
    ).json()
    res = client.post(
        "/ingest/approve-and-load",
        headers=headers,
        json={
            "staging_id": prof["staging_id"],
            "retailer_id": "r1",
            "source_id": "inv_api",
            "mappings": {"store_id": "store_id", "product_id": "product_id", "date": "business_date", "stock_on_hand": "stock_on_hand"},
            "grain_type": "inventory",
            "snapshot_timing": "closing",
            "location_level": "store",
            "time_granularity": "daily",
        },
    ).json()
    assert res["status"] == "loaded"
    assert res["silver_valid_rows"] == 2
    assert res["reconciliation_passed"] is True

    ev = client.get("/benchmarks/test-evidence", headers=headers).json()
    assert "checks" in ev and len(ev["checks"]) == 4
    assert all("freshness" in c and "verified_current" in c for c in ev["checks"])
    app.state.warehouse.close()
