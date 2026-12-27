"""Phase 3 tests: row-order-independent identity, daily dedup, DB reconciliation & tenant isolation."""

from pathlib import Path

import pandas as pd

from src.warehouse.engine import RetailWarehouse


def test_order_independent_idempotency_and_independent_reconciliation(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "test.duckdb")
    wh.register_retailer_and_source("tenant_a", "ret_1", "Alpha Mart", "pos_1", "POS CSV", "transaction")
    df = pd.DataFrame(
        {
            "bill_no": ["B1", "B1", "B2", "B3"],
            "sku": ["SKU1", "SKU2", "SKU2", "SKU1"],
            "bill_date": ["2026-05-01", "2026-05-01", "2026-05-01", "BAD_DATE"],
            "qty": [2, 3, -1, 4],
            "net_amt": [200.0, 150.0, -50.0, 400.0],
        }
    )
    drift = wh.detect_schema_drift("tenant_a", "pos_1", {c: str(df[c].dtype) for c in df.columns})
    mapping = {
        "bill_no": "source_txn_id",
        "sku": "product_id",
        "bill_date": "business_date",
        "qty": "units_sold",
        "net_amt": "net_sales_amt",
    }
    mv = wh.save_approved_mapping("tenant_a", "pos_1", drift.schema_version_id, "qa_user", mapping, "exclusive", "pcs")

    # Blocked when tax_mode is unknown
    blocked = wh.ingest_sales("tenant_a", "ret_1", "pos_1", "f1.csv", "hash1", df, mapping, mv, "unknown", "pcs")
    assert blocked.status == "blocked_tax_unknown"

    # Initial valid load: 3 valid rows + 1 BAD_DATE quarantined
    res1 = wh.ingest_sales("tenant_a", "ret_1", "pos_1", "f1.csv", "hash1", df, mapping, mv, "exclusive", "pcs")
    assert res1.status == "loaded"
    assert res1.silver_valid_rows == 3
    assert res1.quarantined_rows == 1
    assert res1.warehouse_net_total == 300.0
    assert res1.quarantine_net_total == 400.0
    assert res1.reconciliation_passed is True

    # Level 1 Idempotency: exact file hash skipped
    res_dup_file = wh.ingest_sales("tenant_a", "ret_1", "pos_1", "f1.csv", "hash1", df, mapping, mv, "exclusive", "pcs")
    assert res_dup_file.status == "duplicate_file_skipped"

    # Adversarial Level 2: Re-export invoice B1 in REVERSED row order + new invoice B4
    df_shuffled = pd.DataFrame(
        {
            "bill_no": ["B1", "B1", "B4"],
            "sku": ["SKU2", "SKU1", "SKU3"],  # Reversed order within B1!
            "bill_date": ["2026-05-01", "2026-05-01", "2026-05-02"],
            "qty": [3, 2, 1],
            "net_amt": [150.0, 200.0, 120.0],
        }
    )
    res2 = wh.ingest_sales("tenant_a", "ret_1", "pos_1", "f2.csv", "hash2", df_shuffled, mapping, mv, "exclusive", "pcs")
    assert res2.silver_valid_rows == 1  # Only B4 loaded!
    assert res2.quarantined_rows == 2  # Both B1 lines caught despite shuffled order!
    assert res2.warehouse_net_total == 120.0
    assert res2.reconciliation_passed is True

    # Schema drift detection: renamed 'net_amt' -> 'net_revenue'
    df_v3 = df_shuffled.rename(columns={"net_amt": "net_revenue"})
    res_drift = wh.ingest_sales("tenant_a", "ret_1", "pos_1", "f3.csv", "hash3", df_v3, mapping, mv, "exclusive", "pcs")
    assert res_drift.status == "blocked_drift"
    assert res_drift.drift_report is not None
    assert res_drift.drift_report.suspected_renames == [{"from": "net_amt", "to": "net_revenue"}]

    # Cross-tenant isolation check
    assert wh.get_quarantine_df("tenant_b").empty
    assert wh.get_lineage_df("tenant_b").empty
    assert not wh.get_lineage_df("tenant_a").empty
    wh.close()


def test_identical_repeated_lines_vs_duplicate_reexport(tmp_path: Path) -> None:
    """Challenge B: Two genuinely identical lines in one invoice must BOTH load; re-exporting must dedup."""
    wh = RetailWarehouse(tmp_path / "repeat_lines.duckdb")
    wh.register_retailer_and_source("t1", "r1", "Mart", "pos_r", "POS", "transaction")
    m = {"bill": "source_txn_id", "sku": "product_id", "dt": "business_date", "qty": "units_sold", "net": "net_sales_amt"}

    # Upload 1: invoice INV_9 has TWO genuinely identical lines (same SKU, qty=1, net=50.0)
    df1 = pd.DataFrame(
        {
            "bill": ["INV_9", "INV_9"],
            "sku": ["MILK", "MILK"],
            "dt": ["2026-08-01", "2026-08-01"],
            "qty": [1, 1],
            "net": [50.0, 50.0],
        }
    )
    d1 = wh.detect_schema_drift("t1", "pos_r", {c: str(df1[c].dtype) for c in df1.columns})
    mv1 = wh.save_approved_mapping("t1", "pos_r", d1.schema_version_id, "qa", m, "exclusive", "pcs")
    r1 = wh.ingest_sales("t1", "r1", "pos_r", "u1.csv", "hr1", df1, m, mv1, "exclusive", "pcs")
    assert r1.silver_valid_rows == 2
    assert r1.quarantined_rows == 0
    assert r1.warehouse_net_total == 100.0
    assert r1.reconciliation_passed is True

    # Upload 2: re-export with 3 identical lines (the 2 existing lines must quarantine; 3rd new line loads)
    df2 = pd.DataFrame(
        {
            "bill": ["INV_9", "INV_9", "INV_9"],
            "sku": ["MILK", "MILK", "MILK"],
            "dt": ["2026-08-01", "2026-08-01", "2026-08-01"],
            "qty": [1, 1, 1],
            "net": [50.0, 50.0, 50.0],
        }
    )
    r2 = wh.ingest_sales("t1", "r1", "pos_r", "u2.csv", "hr2", df2, m, mv1, "exclusive", "pcs")
    assert r2.silver_valid_rows == 1
    assert r2.quarantined_rows == 2
    assert r2.warehouse_net_total == 50.0
    assert r2.reconciliation_passed is True
    wh.close()


def test_daily_grain_duplicate_quarantine(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "daily.duckdb")
    wh.register_retailer_and_source("t1", "r1", "Mart", "d1", "Daily CSV", "daily")
    df = pd.DataFrame(
        {
            "store": ["S1", "S1"],
            "sku": ["P1", "P1"],
            "dt": ["2026-06-01", "2026-06-01"],
            "qty": [5, 5],
            "net_sales": [50.0, 50.0],
        }
    )
    m = {"store": "store_id", "sku": "product_id", "dt": "business_date", "qty": "units_sold", "net_sales": "net_sales_amt"}
    drift = wh.detect_schema_drift("t1", "d1", {c: str(df[c].dtype) for c in df.columns})
    mv = wh.save_approved_mapping("t1", "d1", drift.schema_version_id, "u", m, "exclusive", "pcs")
    res = wh.ingest_sales("t1", "r1", "d1", "d.csv", "hd1", df, m, mv, "exclusive", "pcs", grain_type="daily")
    assert res.silver_valid_rows == 1
    assert res.quarantined_rows == 1
    assert res.reconciliation_passed is True
    wh.close()
