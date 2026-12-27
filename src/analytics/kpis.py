"""Governed Semantic KPI queries & guardrails backed by WarehouseRepository."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import pandas as pd

from src.warehouse.repository import WarehouseRepository


@dataclass
class KPISummary:
    tenant_id: str
    status: str  # 'VERIFIED' | 'UNRELIABLE' | 'BLOCKED' | 'EMPTY'
    gross_units_sold: float | None
    units_returned: float | None
    net_units: float | None
    net_sales_amt: float | None
    avg_selling_price: float | None
    unit_of_measure: str | None
    tax_mode: str | None
    stock_availability_pct: float | None
    stockout_rate_pct: float | None
    inventory_status_note: str
    reconciliation_passed: bool
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_kpi_summary(
    wh: WarehouseRepository,
    tenant_id: str,
    retailer_id: str | None = None,
) -> KPISummary:
    """Compute governed KPIs strictly scoped to tenant_id with unit, tax & inventory guards."""
    tid = wh._require_tenant(tenant_id)
    sales_meta = wh.get_sales_meta(tid, retailer_id=retailer_id)

    if not sales_meta:
        return KPISummary(
            tenant_id=tid,
            status="EMPTY",
            gross_units_sold=None,
            units_returned=None,
            net_units=None,
            net_sales_amt=None,
            avg_selling_price=None,
            unit_of_measure=None,
            tax_mode=None,
            stock_availability_pct=None,
            stockout_rate_pct=None,
            inventory_status_note="N/A — no sales or inventory data loaded",
            reconciliation_passed=True,
            warnings=["No validated sales records found for this tenant."],
        )

    tax_modes = sorted({r[0] for r in sales_meta})
    uoms = sorted({r[1] for r in sales_meta})
    warnings: list[str] = []

    rec_total, rec_failed = wh.get_reconciliation_stats(tid)
    rec_passed = rec_total > 0 and rec_failed == 0
    if not rec_passed:
        warnings.append("Reconciliation failed or missing — report marked UNRELIABLE.")

    # Guard: prevent silent double-counting across transaction-derived and daily-summary feeds
    if wh.get_grain_overlap_count(tid, retailer_id=retailer_id) > 0:
        warnings.append(
            "Blocked KPI aggregation: overlapping 'aggregated_from_txn' and 'daily_summary' rows exist for the same retailer and date."
        )
        return KPISummary(
            tenant_id=tid,
            status="BLOCKED",
            gross_units_sold=None,
            units_returned=None,
            net_units=None,
            net_sales_amt=None,
            avg_selling_price=None,
            unit_of_measure=",".join(uoms),
            tax_mode=",".join(tax_modes),
            stock_availability_pct=None,
            stockout_rate_pct=None,
            inventory_status_note="Blocked due to mixed-grain overlap",
            reconciliation_passed=rec_passed,
            warnings=warnings,
        )

    # Guard: unknown or mixed tax modes
    if "unknown" in tax_modes or len(tax_modes) > 1:
        warnings.append(f"Blocked net sales KPI: incompatible or unknown tax_mode ({tax_modes}).")
        return KPISummary(
            tenant_id=tid,
            status="BLOCKED",
            gross_units_sold=None,
            units_returned=None,
            net_units=None,
            net_sales_amt=None,
            avg_selling_price=None,
            unit_of_measure=",".join(uoms),
            tax_mode=",".join(tax_modes),
            stock_availability_pct=None,
            stockout_rate_pct=None,
            inventory_status_note="Blocked pending sales tax_mode resolution",
            reconciliation_passed=rec_passed,
            warnings=warnings,
        )

    # Guard: mixed incompatible units of measure
    if len(uoms) > 1:
        warnings.append(f"Blocked unit/ASP aggregation: mixed units of measure ({uoms}) without conversion.")
        return KPISummary(
            tenant_id=tid,
            status="BLOCKED",
            gross_units_sold=None,
            units_returned=None,
            net_units=None,
            net_sales_amt=None,
            avg_selling_price=None,
            unit_of_measure="MIXED",
            tax_mode=tax_modes[0],
            stock_availability_pct=None,
            stockout_rate_pct=None,
            inventory_status_note="Blocked due to mixed units of measure",
            reconciliation_passed=rec_passed,
            warnings=warnings,
        )

    gross_u, ret_u, net_u, net_sales = wh.get_sales_totals(tid, retailer_id=retailer_id)
    # Ratio of sums ONLY under deduct_returns policy: Net Sales / Net Eligible Units
    asp = round(net_sales / net_u, 4) if net_u > 0 else None

    inv_meta = wh.get_inventory_meta(tid, retailer_id=retailer_id)
    stock_avail_pct: float | None = None
    stockout_rate_pct: float | None = None
    if not inv_meta:
        inv_note = "N/A — Inventory data unavailable (never assume 0% stockout)"
    elif len(inv_meta) > 1:
        inv_note = f"N/A — Incompatible inventory observation types present: {inv_meta}"
        warnings.append(inv_note)
    else:
        total_obs, oos_obs = wh.get_inventory_stockout_stats(tid, retailer_id=retailer_id)
        if total_obs > 0:
            stockout_rate_pct = round(100.0 * oos_obs / total_obs, 2)
            stock_avail_pct = round(100.0 - stockout_rate_pct, 2)
            inv_note = f"Verified ({inv_meta[0][1]} / {inv_meta[0][0]}, {total_obs} observations)"
        else:
            inv_note = "N/A — Inventory snapshots lack stockout annotations"

    status = "VERIFIED" if rec_passed else "UNRELIABLE"
    return KPISummary(
        tenant_id=tid,
        status=status,
        gross_units_sold=round(gross_u, 4),
        units_returned=round(ret_u, 4),
        net_units=round(net_u, 4),
        net_sales_amt=round(net_sales, 4),
        avg_selling_price=asp,
        unit_of_measure=uoms[0],
        tax_mode=tax_modes[0],
        stock_availability_pct=stock_avail_pct,
        stockout_rate_pct=stockout_rate_pct,
        inventory_status_note=inv_note,
        reconciliation_passed=rec_passed,
        warnings=warnings,
    )


def get_product_performance(
    wh: WarehouseRepository,
    tenant_id: str,
    retailer_id: str | None = None,
    limit: int = 15,
) -> pd.DataFrame:
    """Top products by net sales using governed ratio-of-sums ASP."""
    return wh.get_product_performance_df(tenant_id, retailer_id=retailer_id, limit=limit)


def get_daily_sales_trend(
    wh: WarehouseRepository,
    tenant_id: str,
    retailer_id: str | None = None,
) -> pd.DataFrame:
    """Daily revenue and unit trend strictly from Gold fact_sales_daily."""
    return wh.get_daily_sales_trend_df(tenant_id, retailer_id=retailer_id)
