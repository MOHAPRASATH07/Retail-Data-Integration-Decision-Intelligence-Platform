"""Regression tests for the 5 priority release fixes (identical lines, dual top-product Q&A, Skip default, System Checks)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.analytics.qa_engine import answer_business_question
from src.warehouse.engine import RetailWarehouse


def test_identical_receipt_lines_preserved_and_flagged_for_review(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "dup_line.duckdb")
    wh.register_retailer_and_source("t_reg", "r1", "Mart", "pos", "POS", "transaction")
    df = pd.DataFrame(
        {
            "bill": ["INV-1001", "INV-1001", "INV-1002"],
            "store": ["S1", "S1", "S1"],
            "sku": ["SKU-A", "SKU-A", "SKU-B"],
            "dt": ["2026-12-01", "2026-12-01", "2026-12-01"],
            "qty": [2, 2, 1],
            "net": [200.0, 200.0, 50.0],
        }
    )
    m = {"bill": "source_txn_id", "store": "store_id", "sku": "product_id", "dt": "business_date", "qty": "units_sold", "net": "net_sales_amt"}
    drift = wh.detect_schema_drift("t_reg", "pos", {c: str(df[c].dtype) for c in df.columns})
    mv = wh.save_approved_mapping("t_reg", "pos", drift.schema_version_id, "owner", m, "exclusive", "pcs")

    res = wh.ingest_sales("t_reg", "r1", "pos", "sales.csv", "hs1", df, m, mv, "exclusive", "pcs", grain_type="transaction")
    assert res.status == "loaded"
    assert res.silver_valid_rows == 3  # both identical lines preserved
    assert res.reconciliation_passed is True
    assert len(res.identical_line_reviews) == 1
    assert res.identical_line_reviews[0]["source_txn_id"] == "INV-1001"
    assert res.identical_line_reviews[0]["product_id"] == "SKU-A"
    assert res.warnings and "preserved within this upload" in res.warnings[0]

    # Exact re-upload is still deduplicated cleanly
    res2 = wh.ingest_sales("t_reg", "r1", "pos", "sales.csv", "hs1", df, m, mv, "exclusive", "pcs", grain_type="transaction")
    assert res2.status == "duplicate_file_skipped"
    wh.close()


def test_ask_data_returns_both_revenue_and_unit_leaders(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "qa_dual.duckdb")
    wh.register_retailer_and_source("t_qa", "r1", "Mart", "pos", "POS", "transaction")
    df = pd.DataFrame(
        {
            "bill": ["I1", "I2"],
            "store": ["S1", "S1"],
            "sku": ["COFFEE", "MILK"],
            "name": ["Filter Coffee 500g", "Whole Milk 1L"],
            "dt": ["2026-12-01", "2026-12-01"],
            "qty": [2, 10],
            "net": [500.0, 300.0],
        }
    )
    m = {
        "bill": "source_txn_id",
        "store": "store_id",
        "sku": "product_id",
        "name": "product_name",
        "dt": "business_date",
        "qty": "units_sold",
        "net": "net_sales_amt",
    }
    drift = wh.detect_schema_drift("t_qa", "pos", {c: str(df[c].dtype) for c in df.columns})
    mv = wh.save_approved_mapping("t_qa", "pos", drift.schema_version_id, "owner", m, "exclusive", "pcs")
    wh.ingest_sales("t_qa", "r1", "pos", "qa.csv", "hqa", df, m, mv, "exclusive", "pcs", grain_type="transaction")

    ans = answer_business_question(wh, "t_qa", "Which product sold the most?")
    assert ans.answered is True
    assert "By revenue: Filter Coffee 500g" in ans.answer_text
    assert "By units sold: Whole Milk 1L" in ans.answer_text
    assert "exclusive tax mode" in ans.answer_text
    wh.close()


def test_ui_defaults_stockout_count_to_skip_and_hides_diagnostics() -> None:
    app_js = Path("src/web/app.js").read_text(encoding="utf-8")
    index_html = Path("src/web/index.html").read_text(encoding="utf-8")

    assert 'const defaultTarget = isStockoutCount ? "unmapped_ignore"' in app_js
    assert "Defaulted to Skip: appears to be a stockout count, not stock on hand." in app_js
    assert "function formatFlag(flag)" in app_js
    assert "<details class=\"card mt-4\"" in index_html
    assert "System Checks (Developer Diagnostics)" in index_html
