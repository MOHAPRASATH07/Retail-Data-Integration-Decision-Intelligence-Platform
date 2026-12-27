"""Semantic guard tests: column names are evidence, not proof of business meaning."""

from __future__ import annotations

import pandas as pd

from src.matching.matchers import HybridMatcher
from src.profiler.profile import profile_dataframe


def test_discount_ratio_pct_rate_and_scale_ambiguity() -> None:
    df = pd.DataFrame(
        {
            "store_id": ["S1", "S2", "S3", "S4"],
            "product_id": ["P1", "P2", "P3", "P4"],
            "discount_ratio": [0.15, 0.20, 0.0, 0.05],
            "discount_pct": [15, 20, 0, 5],
            "discount_rate": [0.15, 0.10, 0.25, 0.0],
        }
    )
    prof = profile_dataframe(df, "disc.csv")
    props = {p.source_column: p for p in HybridMatcher(allow_auto_approve=False).propose(prof)}
    for col in ("discount_ratio", "discount_pct", "discount_rate"):
        assert props[col].suggested_field == "discount_amt", f"{col} should suggest discount_amt"
        assert "scale_ambiguity_ratio_vs_amount" in props[col].semantic_flags, f"{col} must flag scale ambiguity"


def test_stockout_counts_vs_ordinary_stock_quantities() -> None:
    df = pd.DataFrame(
        {
            "store_id": ["S1", "S2", "S3", "S4"],
            "product_id": ["P1", "P2", "P3", "P4"],
            "stock_hour6_22_cnt": [0, 3, 1, 5],
            "oos_count": [0, 2, 0, 1],
            "stockout_hours": [0, 4, 2, 6],
            "available_qty": [120, 85, 210, 40],
            "stock_count": [140, 95, 230, 55],
        }
    )
    prof = profile_dataframe(df, "inv_sem.csv")
    props = {p.source_column: p for p in HybridMatcher(allow_auto_approve=False).propose(prof)}

    # Strong evidence (hour/oos/stockout name + small 0..24 count range) -> blocked for safety
    for col in ("stock_hour6_22_cnt", "oos_count", "stockout_hours"):
        if props[col].suggested_field == "stock_on_hand":
            assert "stockout_count_not_on_hand" in props[col].semantic_flags
            assert props[col].status == "blocked"

    # Ordinary stock quantities must NOT be blindly flagged as stockout hour counts
    assert "stockout_count_not_on_hand" not in props["available_qty"].semantic_flags
    assert props["available_qty"].status == "review_required"

    # Ambiguous name ("stock_count") with ordinary stock values (55..230) -> human review, NOT blocked
    assert "stockout_count_not_on_hand" not in props["stock_count"].semantic_flags
    assert props["stock_count"].status == "review_required"
