"""Governed Semantic KPI queries & guardrails backed by RetailWarehouse Gold tables."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import pandas as pd

from src.warehouse.engine import RetailWarehouse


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
    wh: RetailWarehouse,
    tenant_id: str,
    retailer_id: str | None = None,
) -> KPISummary:
    """Compute governed KPIs strictly scoped to tenant_id with unit, tax & inventory guards."""
    tid = wh._require_tenant(tenant_id)
    params: list[Any] = [tid]
    ret_filter = ""
    if retailer_id:
        ret_filter = " AND retailer_id = ?"
        params.append(retailer_id)

    sales_meta = wh.conn.execute(
        f"""
        SELECT DISTINCT tax_mode, unit_of_measure
        FROM fact_sales_daily
        WHERE tenant_id = ? {ret_filter}
        """,
        params,
    ).fetchall()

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

    # Check reconciliation status
    rec_rows = wh.conn.execute(
        "SELECT COUNT(*), SUM(CASE WHEN passed THEN 0 ELSE 1 END) FROM meta_reconciliation_runs WHERE tenant_id = ?",
        [tid],
    ).fetchone()
    rec_passed = bool(rec_rows and rec_rows[0] > 0 and (rec_rows[1] or 0) == 0)
    if not rec_passed:
        warnings.append("Reconciliation failed or missing — report marked UNRELIABLE.")

    # Guard: prevent silent double-counting when both transaction-derived and daily-summary feeds cover the same retailer+date
    grain_overlap = wh.conn.execute(
        f"""
        SELECT COUNT(*) FROM (
            SELECT retailer_id, business_date
            FROM fact_sales_daily
            WHERE tenant_id = ? {ret_filter}
            GROUP BY retailer_id, business_date
            HAVING COUNT(DISTINCT source_grain) > 1
        )
        """,
        params,
    ).fetchone()
    if grain_overlap and int(grain_overlap[0]) > 0:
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

    agg = wh.conn.execute(
        f"""
        SELECT
            COALESCE(SUM(units_sold), 0.0) AS gross_units,
            COALESCE(SUM(units_returned), 0.0) AS returned_units,
            COALESCE(SUM(units_sold - units_returned), 0.0) AS net_units,
            COALESCE(SUM(net_sales_amt), 0.0) AS net_sales
        FROM fact_sales_daily
        WHERE tenant_id = ? {ret_filter}
        """,
        params,
    ).fetchone()

    gross_u, ret_u, net_u, net_sales = [float(x) for x in agg]
    # Ratio of sums ONLY under deduct_returns policy: Net Sales / Net Eligible Units
    asp = round(net_sales / net_u, 4) if net_u > 0 else None

    # Inventory availability guard
    inv_meta = wh.conn.execute(
        f"""
        SELECT DISTINCT snapshot_timing, location_level
        FROM fact_inventory_obs
        WHERE tenant_id = ? {ret_filter}
        """,
        params,
    ).fetchall()

    stock_avail_pct: float | None = None
    stockout_rate_pct: float | None = None
    if not inv_meta:
        inv_note = "N/A — Inventory data unavailable (never assume 0% stockout)"
    elif len(inv_meta) > 1:
        inv_note = f"N/A — Incompatible inventory observation types present: {inv_meta}"
        warnings.append(inv_note)
    else:
        inv_agg = wh.conn.execute(
            f"""
            SELECT COUNT(*), SUM(CASE WHEN is_stockout THEN 1 ELSE 0 END)
            FROM fact_inventory_obs
            WHERE tenant_id = ? {ret_filter} AND is_stockout IS NOT NULL
            """,
            params,
        ).fetchone()
        total_obs = int(inv_agg[0] or 0)
        oos_obs = int(inv_agg[1] or 0)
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
    wh: RetailWarehouse,
    tenant_id: str,
    retailer_id: str | None = None,
    limit: int = 15,
) -> pd.DataFrame:
    """Top products by net sales using governed ratio-of-sums ASP."""
    tid = wh._require_tenant(tenant_id)
    params: list[Any] = [tid]
    ret_filter = ""
    if retailer_id:
        ret_filter = " AND f.retailer_id = ?"
        params.append(retailer_id)
    params.append(limit)
    return wh.conn.execute(
        f"""
        SELECT
            p.canonical_sku,
            COALESCE(MAX(p.product_name), p.canonical_sku) AS product_name,
            COALESCE(MAX(p.category), 'Uncategorized') AS category,
            SUM(f.units_sold) AS gross_units_sold,
            SUM(f.units_returned) AS units_returned,
            SUM(f.units_sold - f.units_returned) AS net_units,
            SUM(f.net_sales_amt) AS net_sales_amt,
            CASE WHEN SUM(f.units_sold - f.units_returned) > 0 THEN SUM(f.net_sales_amt) / SUM(f.units_sold - f.units_returned) ELSE NULL END AS asp
        FROM fact_sales_daily f
        JOIN dim_product p ON f.product_sk = p.product_sk AND f.tenant_id = p.tenant_id
        WHERE f.tenant_id = ? {ret_filter}
        GROUP BY p.canonical_sku
        ORDER BY net_sales_amt DESC
        LIMIT ?
        """,
        params,
    ).df()


def get_daily_sales_trend(
    wh: RetailWarehouse,
    tenant_id: str,
    retailer_id: str | None = None,
) -> pd.DataFrame:
    """Daily revenue and unit trend strictly from Gold fact_sales_daily."""
    tid = wh._require_tenant(tenant_id)
    params: list[Any] = [tid]
    ret_filter = ""
    if retailer_id:
        ret_filter = " AND retailer_id = ?"
        params.append(retailer_id)
    return wh.conn.execute(
        f"""
        SELECT
            business_date,
            SUM(units_sold) AS gross_units_sold,
            SUM(units_returned) AS units_returned,
            SUM(net_sales_amt) AS net_sales_amt
        FROM fact_sales_daily
        WHERE tenant_id = ? {ret_filter}
        GROUP BY business_date
        ORDER BY business_date
        """,
        params,
    ).df()
