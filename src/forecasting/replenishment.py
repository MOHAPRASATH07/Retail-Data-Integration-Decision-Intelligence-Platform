"""Constrained inventory replenishment engine with explicit missing-input refusal."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ReplenishmentRecommendation:
    product_id: str
    store_id: str
    status: str  # 'recommended' | 'healthy_stock' | 'refused'
    reorder_point: float | None
    inventory_position: float | None
    recommended_order_qty: float | None
    days_of_cover: float | None
    missing_fields: list[str] = field(default_factory=list)
    explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_replenishment(
    product_id: str,
    store_id: str,
    avg_daily_forecast: float | None,
    daily_demand_std: float | None,
    stock_on_hand: float | None,
    inbound_qty: float | None,
    inbound_status: str | None,
    lead_time_days: int | None,
    moq: int = 1,
    service_z: float = 1.65,  # ~95% cycle service level
    shelf_life_days: int | None = None,
) -> ReplenishmentRecommendation:
    """Calculate reorder point and order quantity ONLY when operational inputs support it."""
    missing: list[str] = []
    if avg_daily_forecast is None or avg_daily_forecast < 0:
        missing.append("avg_daily_forecast")
    if stock_on_hand is None:
        missing.append("stock_on_hand")
    if lead_time_days is None or lead_time_days <= 0:
        missing.append("lead_time_days")
    if inbound_qty is None or inbound_status not in {"ordered", "confirmed", "received", "none"}:
        missing.append("inbound_qty_and_status")
    if daily_demand_std is None:
        missing.append("daily_demand_std (safety stock policy)")

    if missing:
        return ReplenishmentRecommendation(
            product_id=product_id,
            store_id=store_id,
            status="refused",
            reorder_point=None,
            inventory_position=None,
            recommended_order_qty=None,
            days_of_cover=None,
            missing_fields=missing,
            explanation=f"Cannot compute reliable reorder quantity — missing: {', '.join(missing)}.",
        )

    assert avg_daily_forecast is not None
    assert stock_on_hand is not None
    assert lead_time_days is not None
    assert inbound_qty is not None
    assert daily_demand_std is not None

    lead_time_demand = avg_daily_forecast * lead_time_days
    safety_stock = service_z * daily_demand_std * math.sqrt(lead_time_days)
    reorder_point = round(lead_time_demand + safety_stock, 2)

    effective_inbound = inbound_qty if inbound_status in {"ordered", "confirmed"} else 0.0
    inventory_position = round(stock_on_hand + effective_inbound, 2)
    days_of_cover = round(stock_on_hand / avg_daily_forecast, 2) if avg_daily_forecast > 0 else None

    if inventory_position > reorder_point:
        return ReplenishmentRecommendation(
            product_id=product_id,
            store_id=store_id,
            status="healthy_stock",
            reorder_point=reorder_point,
            inventory_position=inventory_position,
            recommended_order_qty=0.0,
            days_of_cover=days_of_cover,
            explanation=(
                f"Inventory position ({inventory_position}) exceeds reorder point ({reorder_point}). No order needed."
            ),
        )

    raw_order = max(0.0, reorder_point - inventory_position + avg_daily_forecast * 7)
    # Apply MOQ and shelf-life cap if perishable
    order_qty = math.ceil(raw_order / max(1, moq)) * max(1, moq)
    note = ""
    if shelf_life_days is not None and avg_daily_forecast > 0:
        max_non_spoil = math.floor(max(0.0, shelf_life_days * avg_daily_forecast - stock_on_hand))
        if order_qty > max_non_spoil:
            order_qty = max(0, max_non_spoil)
            note = f" (capped to {max_non_spoil} units due to {shelf_life_days}-day shelf-life constraint)"

    return ReplenishmentRecommendation(
        product_id=product_id,
        store_id=store_id,
        status="recommended",
        reorder_point=reorder_point,
        inventory_position=inventory_position,
        recommended_order_qty=float(order_qty),
        days_of_cover=days_of_cover,
        explanation=(
            f"Inventory position ({inventory_position}) <= Reorder Point ({reorder_point}; "
            f"LT demand {lead_time_demand:.1f} + safety stock {safety_stock:.1f}). Recommend {order_qty} units{note}."
        ),
    )
