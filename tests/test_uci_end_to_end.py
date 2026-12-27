"""End-to-end integration check on a real slice of UCI Online Retail (if present in data/raw)."""

from pathlib import Path

import pandas as pd

from src.analytics.kpis import compute_kpi_summary
from src.analytics.qa_engine import answer_business_question
from src.matching.matchers import HybridMatcher
from src.profiler.profile import profile_dataframe
from src.warehouse.engine import RetailWarehouse


def test_uci_online_retail_slice_end_to_end(tmp_path: Path) -> None:
    uci_path = Path("data/raw/Online Retail.xlsx")
    if not uci_path.exists():
        return

    df_slice = pd.read_excel(uci_path, nrows=2000)
    prof = profile_dataframe(df_slice, file_name="Online Retail.xlsx")
    matcher = HybridMatcher(allow_auto_approve=False)
    proposals = {p.source_column: p for p in matcher.propose(prof)}

    assert proposals["InvoiceNo"].suggested_field == "source_txn_id"
    assert proposals["StockCode"].suggested_field == "product_id"
    assert proposals["Quantity"].suggested_field == "units_sold"
    assert proposals["InvoiceDate"].suggested_field == "business_date"
    assert proposals["UnitPrice"].suggested_field == "unit_price"

    wh = RetailWarehouse(tmp_path / "uci_e2e.duckdb")
    wh.register_retailer_and_source("t_uci", "ret_uci", "UCI Online Retail", "uci_xlsx", "UCI Excel", "transaction")
    drift = wh.detect_schema_drift("t_uci", "uci_xlsx", {c: str(df_slice[c].dtype) for c in df_slice.columns})
    mapping = {
        "InvoiceNo": "source_txn_id",
        "StockCode": "product_id",
        "Description": "product_name",
        "Quantity": "units_sold",
        "InvoiceDate": "business_date",
        "UnitPrice": "unit_price",
        "CustomerID": "customer_id",
        "Country": "country",
    }
    mv = wh.save_approved_mapping("t_uci", "uci_xlsx", drift.schema_version_id, "auditor", mapping, "exclusive", "pcs")
    res = wh.ingest_sales("t_uci", "ret_uci", "uci_xlsx", "uci_2k.xlsx", "uci_2k_hash", df_slice, mapping, mv, "exclusive", "pcs")

    assert res.status == "loaded"
    assert res.bronze_rows == 2000
    assert res.reconciliation_passed is True
    assert res.silver_valid_rows + res.quarantined_rows == 2000

    summary = compute_kpi_summary(wh, "t_uci")
    assert summary.status == "VERIFIED"
    assert summary.stockout_rate_pct is None  # UCI lacks inventory!
    assert "N/A" in summary.inventory_status_note

    qa_stock = answer_business_question(wh, "t_uci", "What is our stockout rate?")
    assert qa_stock.answered is False
    wh.close()
