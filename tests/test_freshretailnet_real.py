"""Real FreshRetailNet-50K fixed-origin forecasting integration check (runs when parquet exists)."""

from pathlib import Path

import duckdb
import pytest

from src.forecasting.demand_model import evaluate_forecasting_models


def test_freshretailnet_real_fixed_origin_eval() -> None:
    train_pq = Path("data/raw/freshretailnet/data/train.parquet")
    eval_pq = Path("data/raw/freshretailnet/data/eval.parquet")
    if not train_pq.exists() or not eval_pq.exists():
        pytest.skip("FreshRetailNet-50K parquet files not present in data/raw/freshretailnet/data/")

    con = duckdb.connect()
    pairs = con.execute(
        f"SELECT DISTINCT store_id, product_id FROM '{eval_pq.as_posix()}' ORDER BY store_id, product_id LIMIT 40"
    ).df()
    con.register("pairs", pairs)
    panel = con.execute(
        f"""
        SELECT
            CAST(t.store_id AS VARCHAR) AS store_id,
            CAST(t.product_id AS VARCHAR) AS product_id,
            t.dt AS business_date,
            t.sale_amount AS observed_sales,
            CASE WHEN t.stock_hour6_22_cnt > 0 THEN 1 ELSE 0 END AS is_stockout,
            t.activity_flag AS promo_flag,
            t.discount AS unit_price
        FROM '{train_pq.as_posix()}' t
        JOIN pairs p ON t.store_id = p.store_id AND t.product_id = p.product_id
        UNION ALL
        SELECT
            CAST(e.store_id AS VARCHAR) AS store_id,
            CAST(e.product_id AS VARCHAR) AS product_id,
            e.dt AS business_date,
            e.sale_amount AS observed_sales,
            CASE WHEN e.stock_hour6_22_cnt > 0 THEN 1 ELSE 0 END AS is_stockout,
            e.activity_flag AS promo_flag,
            e.discount AS unit_price
        FROM '{eval_pq.as_posix()}' e
        JOIN pairs p ON e.store_id = p.store_id AND e.product_id = p.product_id
        """
    ).df()

    rep = evaluate_forecasting_models(panel, test_days=7)
    assert rep["evaluation_protocol"] == "fixed_origin_multi_step_no_test_lag_leakage"
    assert rep["test_rows"] == 280
    assert len(rep["models"]) == 4
