"""Verify dbt SQL definitions match Python KPI engine & mixed-grain guard blocks double counting."""

import re
from pathlib import Path

import pandas as pd

from src.analytics.kpis import compute_kpi_summary
from src.warehouse.engine import RetailWarehouse


def _render_dbt_sql(sql_text: str) -> str:
    return re.sub(r"\{\{\s*source\('retail_gold',\s*'([^']+)'\)\s*\}\}", r"\1", sql_text)


def test_dbt_kpi_sql_and_reconciliation_parity(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "dbt_parity.duckdb")
    wh.register_retailer_and_source("t_dbt", "r1", "Shop", "s_txn", "POS", "transaction")
    df = pd.DataFrame(
        {
            "bill": ["B1", "B2", "B3"],
            "store": ["ST1", "ST1", "ST1"],
            "sku": ["SKU1", "SKU1", "SKU2"],
            "dt": ["2026-07-01", "2026-07-01", "2026-07-02"],
            "qty": [5, -1, 4],
            "net": [50.0, -10.0, 80.0],
        }
    )
    m = {
        "bill": "source_txn_id",
        "store": "store_id",
        "sku": "product_id",
        "dt": "business_date",
        "qty": "units_sold",
        "net": "net_sales_amt",
    }
    drift = wh.detect_schema_drift("t_dbt", "s_txn", {c: str(df[c].dtype) for c in df.columns})
    mv = wh.save_approved_mapping("t_dbt", "s_txn", drift.schema_version_id, "qa", m, "exclusive", "pcs")
    wh.ingest_sales("t_dbt", "r1", "s_txn", "txn.csv", "h1", df, m, mv, "exclusive", "pcs", grain_type="transaction")

    # Execute actual dbt semantic SQL & reconciliation test SQL in DuckDB
    kpi_sql = _render_dbt_sql(Path("dbt/models/semantic/kpi_summary.sql").read_text(encoding="utf-8"))
    rec_sql = _render_dbt_sql(Path("dbt/tests/reconcile_sales_totals.sql").read_text(encoding="utf-8"))

    sql_res = wh.conn.execute(kpi_sql).df()
    assert len(sql_res) == 1
    py_res = compute_kpi_summary(wh, "t_dbt")

    assert float(sql_res.loc[0, "net_sales_amt"]) == py_res.net_sales_amt == 120.0
    assert float(sql_res.loc[0, "net_units"]) == py_res.net_units == 8.0
    assert float(sql_res.loc[0, "avg_selling_price"]) == py_res.avg_selling_price == 15.0

    # Custom dbt reconciliation test must return 0 failing rows
    failing_rec = wh.conn.execute(rec_sql).df()
    assert failing_rec.empty

    # Adversarial mixed-grain check: adding daily_summary for same retailer + date must BLOCK KPIs
    wh.register_retailer_and_source("t_dbt", "r1", "Shop", "s_daily", "Summary", "daily")
    df_daily = pd.DataFrame({"store": ["ST1"], "sku": ["SKU1"], "dt": ["2026-07-01"], "qty": [4], "net": [40.0]})
    m2 = {"store": "store_id", "sku": "product_id", "dt": "business_date", "qty": "units_sold", "net": "net_sales_amt"}
    d2 = wh.detect_schema_drift("t_dbt", "s_daily", {c: str(df_daily[c].dtype) for c in df_daily.columns})
    mv2 = wh.save_approved_mapping("t_dbt", "s_daily", d2.schema_version_id, "qa", m2, "exclusive", "pcs")
    wh.ingest_sales("t_dbt", "r1", "s_daily", "daily.csv", "h2", df_daily, m2, mv2, "exclusive", "pcs", grain_type="daily")

    blocked = compute_kpi_summary(wh, "t_dbt")
    assert blocked.status == "BLOCKED"
    assert any("Mixed-grain" in w or "overlapping" in w for w in blocked.warnings)
    wh.close()
