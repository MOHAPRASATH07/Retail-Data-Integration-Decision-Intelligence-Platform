"""Phase 4 tests: Semantic KPI accuracy, net-units ratio-of-sums ASP, unit guards, and Q&A refusals."""

from pathlib import Path

import pandas as pd

from src.analytics.kpis import compute_kpi_summary
from src.analytics.qa_engine import answer_business_question
from src.warehouse.engine import RetailWarehouse


def test_kpi_net_units_asp_and_inventory_na_guard(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "kpi.duckdb")
    wh.register_retailer_and_source("t1", "r1", "Shop", "s1", "POS", "transaction")
    # Sold 10 units @ 10 = 100, returned 2 units @ 10 = -20 => Net Sales = 80, Net Units = 8 => ASP = 10.00!
    df = pd.DataFrame(
        {
            "bill": ["I1", "I2"],
            "store": ["S1", "S1"],
            "sku": ["P1", "P1"],
            "dt": ["2026-06-01", "2026-06-02"],
            "qty": [10, -2],
            "net_sales": [100.0, -20.0],
        }
    )
    mapping = {
        "bill": "source_txn_id",
        "store": "store_id",
        "sku": "product_id",
        "dt": "business_date",
        "qty": "units_sold",
        "net_sales": "net_sales_amt",
    }
    drift = wh.detect_schema_drift("t1", "s1", {c: str(df[c].dtype) for c in df.columns})
    mv = wh.save_approved_mapping("t1", "s1", drift.schema_version_id, "owner", mapping, "exclusive", "pcs")
    wh.ingest_sales("t1", "r1", "s1", "txn.csv", "h1", df, mapping, mv, "exclusive", "pcs", grain_type="transaction")

    summary = compute_kpi_summary(wh, "t1")
    assert summary.status == "VERIFIED"
    assert summary.net_sales_amt == 80.0
    assert summary.gross_units_sold == 10.0
    assert summary.units_returned == 2.0
    assert summary.net_units == 8.0
    assert summary.avg_selling_price == 10.0  # Net Sales / Net Units (80 / 8 = 10.0)
    assert summary.stockout_rate_pct is None
    assert "N/A" in summary.inventory_status_note

    qa_sales = answer_business_question(wh, "t1", "What are my total sales?")
    assert qa_sales.answered is True
    qa_margin = answer_business_question(wh, "t1", "What is my profit margin?")
    assert qa_margin.answered is False
    qa_inv = answer_business_question(wh, "t1", "What is our stockout rate?")
    assert qa_inv.answered is False
    wh.close()


def test_mixed_units_blocked(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "units.duckdb")
    wh.register_retailer_and_source("t1", "r1", "Shop", "s_pcs", "POS1", "daily")
    wh.register_retailer_and_source("t1", "r1", "Shop", "s_kg", "POS2", "daily")
    df1 = pd.DataFrame({"sku": ["A"], "dt": ["2026-06-01"], "qty": [5], "net": [50.0]})
    df2 = pd.DataFrame({"sku": ["B"], "dt": ["2026-06-01"], "qty": [2.5], "net": [250.0]})
    m = {"sku": "product_id", "dt": "business_date", "qty": "units_sold", "net": "net_sales_amt"}
    d1 = wh.detect_schema_drift("t1", "s_pcs", {c: str(df1[c].dtype) for c in df1.columns})
    d2 = wh.detect_schema_drift("t1", "s_kg", {c: str(df2[c].dtype) for c in df2.columns})
    mv1 = wh.save_approved_mapping("t1", "s_pcs", d1.schema_version_id, "u", m, "exclusive", "pcs")
    mv2 = wh.save_approved_mapping("t1", "s_kg", d2.schema_version_id, "u", m, "exclusive", "kg")
    wh.ingest_sales("t1", "r1", "s_pcs", "f1.csv", "h1", df1, m, mv1, "exclusive", "pcs", grain_type="daily")
    wh.ingest_sales("t1", "r1", "s_kg", "f2.csv", "h2", df2, m, mv2, "exclusive", "kg", grain_type="daily")

    summary = compute_kpi_summary(wh, "t1")
    assert summary.status == "BLOCKED"
    assert summary.unit_of_measure == "MIXED"
    wh.close()
