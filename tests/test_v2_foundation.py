"""Tests for V2 Phase A foundation: explicit backend factory, fail-closed auth secret, and currency-aware Q&A."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from src.analytics.qa_engine import answer_business_question
from src.api.auth import _get_signing_secret
from src.warehouse.engine import RetailWarehouse
from src.warehouse.factory import create_warehouse_from_env


def test_factory_fails_closed_when_postgres_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RETAIL_WAREHOUSE_BACKEND", "postgres")
    for var in ("DATABASE_URL", "PGHOST", "PGDATABASE", "PGUSER", "PGPASSWORD"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(ValueError, match="Refusing to fall back silently to DuckDB"):
        create_warehouse_from_env()


def test_auth_secret_fails_closed_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RETAIL_ENV", "production")
    monkeypatch.delenv("RETAIL_AUTH_SECRET", raising=False)
    with pytest.raises(ValueError, match="RETAIL_AUTH_SECRET must be set"):
        _get_signing_secret()


def test_qa_uses_retailer_currency_instead_of_hardcoded_inr(tmp_path: Path) -> None:
    wh = RetailWarehouse(tmp_path / "usd.duckdb")
    wh.register_retailer_and_source("t_usd", "r_usd", "US Shop", "pos", "POS", "transaction", currency="USD")
    df = pd.DataFrame(
        {
            "bill": ["I1"],
            "store": ["S1"],
            "sku": ["COF"],
            "name": ["Coffee Beans"],
            "dt": ["2026-12-01"],
            "qty": [2],
            "net": [50.0],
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
    drift = wh.detect_schema_drift("t_usd", "pos", {c: str(df[c].dtype) for c in df.columns})
    mv = wh.save_approved_mapping("t_usd", "pos", drift.schema_version_id, "owner", m, "exclusive", "pcs")
    wh.ingest_sales("t_usd", "r_usd", "pos", "usd.csv", "husd", df, m, mv, "exclusive", "pcs")

    ans = answer_business_question(wh, "t_usd", "Which product sold the most?")
    assert "$50.00" in ans.answer_text
    assert "₹" not in ans.answer_text
    wh.close()
