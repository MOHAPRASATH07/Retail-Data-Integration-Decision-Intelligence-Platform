"""Backend-agnostic repository contract isolating DuckDB vs PostgreSQL warehouse implementations.

Kept intentionally concrete: every method maps directly to real warehouse queries
and preserves explicit tenant scoping without hiding transaction semantics.
"""

from __future__ import annotations

from typing import Any, Protocol

import pandas as pd


class WarehouseRepository(Protocol):
    def close(self) -> None: ...

    def _require_tenant(self, tenant_id: str) -> str: ...

    # Metadata, schema drift & mapping
    def register_retailer_and_source(
        self,
        tenant_id: str,
        retailer_id: str,
        retailer_name: str,
        source_id: str,
        source_name: str,
        grain_type: str = "transaction",
        default_tax_mode: str = "unknown",
        currency: str = "INR",
        feed_type: str = "sales",
    ) -> None: ...

    def detect_schema_drift(
        self, tenant_id: str, source_id: str, columns_and_dtypes: dict[str, str]
    ) -> Any: ...

    def save_approved_mapping(
        self,
        tenant_id: str,
        source_id: str,
        schema_version_id: str,
        approved_by: str,
        mappings: dict[str, str],
        tax_mode: str,
        unit_of_measure: str,
    ) -> str: ...

    # Transactional ingestion
    def ingest_sales(
        self,
        tenant_id: str,
        retailer_id: str,
        source_id: str,
        file_name: str,
        file_sha256: str,
        df: pd.DataFrame,
        col_to_canonical: dict[str, str],
        mapping_version_id: str,
        tax_mode: str,
        unit_of_measure: str = "pcs",
        grain_type: str = "transaction",
        allow_drift_override: bool = False,
    ) -> Any: ...

    def ingest_inventory_validated(
        self,
        tenant_id: str,
        retailer_id: str,
        source_id: str,
        file_name: str,
        file_sha256: str,
        df: pd.DataFrame,
        col_to_canonical: dict[str, str],
        mapping_version_id: str,
        snapshot_timing: str,
        location_level: str,
        time_granularity: str,
        inbound_status: str = "none",
        unit_of_measure: str = "pcs",
        allow_drift_override: bool = False,
    ) -> Any: ...

    # Data Health & lineage
    def record_quarantine_action(
        self,
        tenant_id: str,
        quarantine_id: str,
        decision: str,
        reason: str,
        decided_by: str,
    ) -> dict[str, Any]: ...

    def get_quarantine_df(self, tenant_id: str, upload_id: str | None = None) -> pd.DataFrame: ...

    def get_quarantine_actions_df(
        self, tenant_id: str, quarantine_id: str | None = None
    ) -> pd.DataFrame: ...

    def get_lineage_df(self, tenant_id: str) -> pd.DataFrame: ...

    # Governed KPI & analytics reads (no .conn / .df() leaks outside src/warehouse/)
    def get_retailer_currency(self, tenant_id: str, retailer_id: str | None = None) -> str: ...

    def get_sales_meta(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> list[tuple[str, str]]: ...

    def get_reconciliation_stats(self, tenant_id: str) -> tuple[int, int]: ...

    def get_grain_overlap_count(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> int: ...

    def get_sales_totals(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> tuple[float, float, float, float]: ...

    def get_inventory_meta(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> list[tuple[str, str]]: ...

    def get_inventory_stockout_stats(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> tuple[int, int]: ...

    def get_product_performance_df(
        self, tenant_id: str, retailer_id: str | None = None, limit: int = 15
    ) -> pd.DataFrame: ...

    def get_daily_sales_trend_df(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> pd.DataFrame: ...
