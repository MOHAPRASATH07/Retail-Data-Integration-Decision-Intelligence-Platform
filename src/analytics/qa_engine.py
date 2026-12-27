"""Screen 8: Parameterized Q&A strictly over approved semantic KPIs (no unrestricted SQL)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.analytics.kpis import compute_kpi_summary, get_daily_sales_trend, get_product_performance
from src.warehouse.engine import RetailWarehouse


@dataclass
class QAResponse:
    answered: bool
    intent: str
    metric_used: str
    answer_text: str
    missing_data: list[str] = field(default_factory=list)
    table_records: list[dict[str, Any]] = field(default_factory=list)


def _currency_symbol(code: str) -> str:
    return {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}.get(code.upper(), f"{code.upper()} ")


def answer_business_question(wh: RetailWarehouse, tenant_id: str, question: str) -> QAResponse:
    """Route natural-language questions strictly to governed metric templates or refuse cleanly."""
    q = question.strip().lower()
    summary = compute_kpi_summary(wh, tenant_id)
    sym = _currency_symbol(wh.get_retailer_currency(tenant_id))

    if any(k in q for k in ("margin", "profit", "cogs", "cost of goods")):
        return QAResponse(
            answered=False,
            intent="unsupported_profit_margin",
            metric_used="Gross Margin (Unavailable)",
            answer_text="Cannot calculate profit or margin: purchase cost / COGS is not present in the loaded retail schema.",
            missing_data=["purchase_cost", "cogs_amt"],
        )

    if any(k in q for k in ("stockout", "inventory", "stock availability", "on hand", "reorder", "replenish")):
        if summary.stockout_rate_pct is None:
            return QAResponse(
                answered=False,
                intent="inventory_availability",
                metric_used="Stock Availability / Stockout Rate",
                answer_text=f"Cannot answer inventory question: {summary.inventory_status_note}.",
                missing_data=["fact_inventory_obs (stock_on_hand, snapshot_timing, location_level)"],
            )
        return QAResponse(
            answered=True,
            intent="inventory_availability",
            metric_used="Stock Availability & Stockout Rate",
            answer_text=(
                f"Stock availability is {summary.stock_availability_pct:.2f}% "
                f"(stockout rate: {summary.stockout_rate_pct:.2f}%). Note: {summary.inventory_status_note}."
            ),
        )

    if summary.status in {"EMPTY", "BLOCKED"}:
        return QAResponse(
            answered=False,
            intent="blocked_or_empty",
            metric_used="Governed KPI Gate",
            answer_text="Cannot answer sales question because validated sales metrics are currently empty or blocked.",
            missing_data=summary.warnings,
        )

    if any(k in q for k in ("top", "best", "selling product", "most sold", "sold the most", "most selling", "best seller", "slow")):
        df_all = get_product_performance(wh, tenant_id, limit=100)
        if df_all.empty:
            return QAResponse(
                answered=False,
                intent="top_products",
                metric_used="Net Sales & Units by SKU",
                answer_text="No product sales records found.",
                missing_data=["fact_sales_daily"],
            )
        top_rev = df_all.sort_values("net_sales_amt", ascending=False).iloc[0]
        top_units = df_all.sort_values("net_units", ascending=False).iloc[0]
        meta_ctx = f"({summary.tax_mode} tax mode, unit: {summary.unit_of_measure}, status: {summary.status})"
        if top_rev["canonical_sku"] == top_units["canonical_sku"]:
            answer = (
                f"Top product by both revenue and units sold is {top_rev['product_name']} ({top_rev['canonical_sku']}): "
                f"{sym}{top_rev['net_sales_amt']:,.2f} across {top_rev['net_units']:,.1f} net units {meta_ctx}."
            )
        else:
            answer = (
                f"By revenue: {top_rev['product_name']} ({top_rev['canonical_sku']}) — {sym}{top_rev['net_sales_amt']:,.2f}. "
                f"By units sold: {top_units['product_name']} ({top_units['canonical_sku']}) — {top_units['net_units']:,.1f} net units. "
                f"Approved sales definitions {meta_ctx}."
            )
        return QAResponse(
            answered=True,
            intent="top_products",
            metric_used="Net Sales & Net Units by Product (deduct_returns)",
            answer_text=answer,
            table_records=df_all.head(5).to_dict(orient="records"),
        )

    if any(k in q for k in ("asp", "average price", "selling price")):
        return QAResponse(
            answered=True,
            intent="average_selling_price",
            metric_used="ASP = SUM(net_sales_amt) / SUM(net_units)",
            answer_text=(
                f"Average Selling Price (ratio of sums) is {summary.avg_selling_price:,.2f} per {summary.unit_of_measure} "
                f"(Net Sales {summary.net_sales_amt:,.2f} / Net Units {summary.net_units:,.1f}; status: {summary.status})."
            ),
        )

    if any(k in q for k in ("sales", "revenue", "trend", "total", "units", "week", "month")):
        trend = get_daily_sales_trend(wh, tenant_id)
        return QAResponse(
            answered=True,
            intent="sales_overview",
            metric_used=f"Net Sales ({summary.tax_mode} tax mode) & Net Units ({summary.unit_of_measure})",
            answer_text=(
                f"Total Net Sales: {summary.net_sales_amt:,.2f} | Net Units: {summary.net_units:,.1f} "
                f"(Gross sold: {summary.gross_units_sold:,.1f}, Returned: {summary.units_returned:,.1f}). "
                f"Data status: {summary.status}."
            ),
            table_records=trend.tail(10).to_dict(orient="records"),
        )

    if any(k in q for k in ("quality", "quarantine", "reconcil", "trust", "error")):
        qdf = wh.get_quarantine_df(tenant_id)
        return QAResponse(
            answered=True,
            intent="data_reliability",
            metric_used="Quarantine Count & Reconciliation Status",
            answer_text=(
                f"Reconciliation status: {'PASSED' if summary.reconciliation_passed else 'FAILED'}. "
                f"Quarantined rows awaiting review: {len(qdf)}."
            ),
            table_records=qdf.head(10).to_dict(orient="records"),
        )

    return QAResponse(
        answered=False,
        intent="unrecognized_template",
        metric_used="None (Parameterized Q&A Guardrail)",
        answer_text=(
            "Question outside governed metric templates. Ask about total sales/revenue, top products, "
            "average selling price, data quality/reconciliation, or stock availability/replenishment."
        ),
        missing_data=["Supported template match"],
    )
