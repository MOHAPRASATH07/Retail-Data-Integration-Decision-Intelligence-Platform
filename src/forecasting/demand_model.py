"""Phase 5: Fixed-origin multi-step forecasting & stateful daily inventory simulator (zero test leakage)."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd
from xgboost import XGBRegressor


@dataclass
class ForecastModelReport:
    model_name: str
    horizon_days: int
    mae: float
    rmse: float
    wape: float | None
    bias: float
    stockout_slice_mae: float | None
    stockout_slice_bias: float | None
    worst_sku_mae: float | None
    sim_lost_sales_units: float
    sim_ending_holding_units: float
    sim_stockout_days: int
    sim_total_cost: float


def generate_censored_retail_panel(
    n_skus: int = 12,
    n_stores: int = 3,
    n_days: int = 90,
    seed: int = 42,
) -> pd.DataFrame:
    """Create a realistic 90-day retail panel with stockout-censored observed sales."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2026-01-01", periods=n_days, freq="D")
    rows: list[dict[str, Any]] = []

    for s_idx in range(n_stores):
        store_id = f"STORE_{s_idx + 1:02d}"
        store_mult = 0.8 + 0.25 * s_idx
        for p_idx in range(n_skus):
            sku_id = f"SKU_{p_idx + 1:03d}"
            base_rate = float(rng.uniform(8.0, 28.0)) * store_mult
            for dt in dates:
                dow = dt.dayofweek
                weekend_boost = 1.30 if dow in (4, 5, 6) else 1.0
                promo = int(rng.random() < 0.12)
                promo_boost = 1.35 if promo else 1.0
                lam = base_rate * weekend_boost * promo_boost
                true_demand = int(rng.poisson(lam))

                if rng.random() < 0.22:
                    avail_stock = int(max(0, rng.integers(0, max(1, int(lam * 0.75)))))
                else:
                    avail_stock = int(lam * 2.0 + 10)

                observed_sales = min(true_demand, avail_stock)
                is_stockout = int(avail_stock <= true_demand)
                rows.append(
                    {
                        "store_id": store_id,
                        "product_id": sku_id,
                        "business_date": dt.date(),
                        "observed_sales": float(observed_sales),
                        "true_demand": float(true_demand),
                        "avail_stock": float(avail_stock),
                        "is_stockout": is_stockout,
                        "promo_flag": promo,
                        "unit_price": round(float(20 + (p_idx % 5) * 15), 2),
                    }
                )
    return pd.DataFrame(rows).sort_values(["store_id", "product_id", "business_date"]).reset_index(drop=True)


def _add_strict_lag_features(df: pd.DataFrame, target_col: str) -> pd.DataFrame:
    """Compute lag & rolling features strictly using past observations (t-1 and earlier)."""
    out = df.sort_values(["store_id", "product_id", "business_date"]).copy()
    dt_ser = pd.to_datetime(out["business_date"])
    out["dow"] = dt_ser.dt.dayofweek
    out["is_weekend"] = out["dow"].isin([4, 5, 6]).astype(int)

    grp = out.groupby(["store_id", "product_id"])[target_col]
    out["lag_1"] = grp.shift(1)
    out["lag_7"] = grp.shift(7)
    out["roll_mean_7"] = grp.transform(lambda s: s.shift(1).rolling(7, min_periods=1).mean())
    out["roll_mean_14"] = grp.transform(lambda s: s.shift(1).rolling(14, min_periods=1).mean())
    return out


def _recover_latent_demand_train(train_df: pd.DataFrame) -> pd.Series:
    """Stage 1: Recover censored demand strictly on training rows using uncensored store-SKU-dow history."""
    df = train_df.copy()
    df["dow"] = pd.to_datetime(df["business_date"]).dt.dayofweek
    uncensored = df[df["is_stockout"] == 0]
    dow_means = uncensored.groupby(["store_id", "product_id", "dow"])["observed_sales"].mean()
    sku_means = uncensored.groupby(["store_id", "product_id"])["observed_sales"].mean()
    global_mean = float(uncensored["observed_sales"].mean()) if not uncensored.empty else float(df["observed_sales"].mean())

    recovered = df["observed_sales"].copy()
    for idx, row in df[df["is_stockout"] == 1].iterrows():
        key3 = (row["store_id"], row["product_id"], row["dow"])
        key2 = (row["store_id"], row["product_id"])
        est = dow_means.get(key3, sku_means.get(key2, global_mean))
        if row.get("promo_flag", 0) == 1:
            est *= 1.25
        recovered.loc[idx] = max(float(row["observed_sales"]), float(est))
    return recovered


def _recursive_fixed_origin_forecast(
    model: XGBRegressor,
    train_history: pd.DataFrame,
    test_calendar: pd.DataFrame,
    history_target_col: str,
    feature_cols: list[str],
) -> np.ndarray:
    """Fixed-origin recursive multi-step forecast: NO test-period actuals enter future lag features."""
    preds_map: dict[tuple[str, str, Any], float] = {}
    hist_sorted = train_history.sort_values(["store_id", "product_id", "business_date"])
    test_sorted = test_calendar.sort_values(["store_id", "product_id", "business_date"])

    for (store_id, product_id), grp_test in test_sorted.groupby(["store_id", "product_id"], sort=False):
        grp_hist = hist_sorted[(hist_sorted["store_id"] == store_id) & (hist_sorted["product_id"] == product_id)]
        series_buf = grp_hist[history_target_col].astype(float).tolist()

        for _, row in grp_test.iterrows():
            dt = pd.Timestamp(row["business_date"])
            dow = int(dt.dayofweek)
            is_wknd = int(dow in (4, 5, 6))
            lag_1 = series_buf[-1] if len(series_buf) >= 1 else 0.0
            lag_7 = series_buf[-7] if len(series_buf) >= 7 else float(np.mean(series_buf[-7:]))
            roll_7 = float(np.mean(series_buf[-7:]))
            roll_14 = float(np.mean(series_buf[-14:]))

            feat_row = {
                "dow": dow,
                "is_weekend": is_wknd,
                "promo_flag": int(row.get("promo_flag", 0)),
                "unit_price": float(row.get("unit_price", 0.0)),
                "lag_1": lag_1,
                "lag_7": lag_7,
                "roll_mean_7": roll_7,
                "roll_mean_14": roll_14,
            }
            X_one = np.array([[feat_row[c] for c in feature_cols]], dtype=float)
            yhat = max(0.0, float(model.predict(X_one)[0]))
            preds_map[(store_id, product_id, row["business_date"])] = yhat
            series_buf.append(yhat)  # Feed own forecast forward, NEVER test actuals!

    return np.array(
        [preds_map[(r["store_id"], r["product_id"], r["business_date"])] for _, r in test_calendar.iterrows()],
        dtype=float,
    )


def _simulate_stateful_inventory(
    train_hist: pd.DataFrame,
    test_df: pd.DataFrame,
    preds: np.ndarray,
    actual_col: str,
    lead_time_days: int = 2,
    review_cover_days: int = 5,
    lost_sale_cost: float = 4.0,
    holding_cost: float = 0.5,
) -> tuple[float, float, int, float]:
    """Stateful daily (s, S) replenishment simulator with lead-time pipeline & on-hand carryover."""
    df_sim = test_df[["store_id", "product_id", "business_date", actual_col]].copy()
    df_sim["pred"] = np.maximum(0.0, preds)

    total_lost = 0.0
    total_holding = 0.0
    total_oos_days = 0

    for (store_id, product_id), grp in df_sim.groupby(["store_id", "product_id"]):
        grp = grp.sort_values("business_date").reset_index(drop=True)
        hist_vals = train_hist[(train_hist["store_id"] == store_id) & (train_hist["product_id"] == product_id)][
            "observed_sales"
        ].to_numpy(dtype=float)
        pre_std = float(np.std(hist_vals[-14:])) if len(hist_vals) >= 2 else 3.0
        pre_mean = float(np.mean(hist_vals[-14:])) if len(hist_vals) >= 1 else 10.0

        safety_stock = 1.65 * pre_std * math.sqrt(lead_time_days)
        on_hand = round(pre_mean * (lead_time_days + 1))
        pipeline: deque[float] = deque([0.0] * lead_time_days)
        pred_arr = grp["pred"].to_numpy(dtype=float)
        act_arr = grp[actual_col].to_numpy(dtype=float)

        for t in range(len(grp)):
            on_hand += pipeline.popleft()
            demand = act_arr[t]
            sold = min(on_hand, demand)
            lost = max(0.0, demand - on_hand)
            on_hand = max(0.0, on_hand - sold)

            if lost > 0 or on_hand == 0:
                total_oos_days += 1
            total_lost += lost
            total_holding += on_hand

            # Look ahead over lead_time using the model's fixed-origin forecast slice
            lt_end = min(len(pred_arr), t + 1 + lead_time_days)
            lt_fcst = float(np.sum(pred_arr[t + 1 : lt_end])) if t + 1 < lt_end else float(pred_arr[t]) * lead_time_days
            if lt_end - (t + 1) < lead_time_days:
                lt_fcst += float(pred_arr[-1]) * (lead_time_days - (lt_end - (t + 1)))

            rop = lt_fcst + safety_stock
            order_up_to = lt_fcst + safety_stock + float(np.mean(pred_arr[t:])) * review_cover_days
            inv_pos = on_hand + sum(pipeline)
            order_qty = round(max(0.0, order_up_to - inv_pos)) if inv_pos <= rop else 0.0
            pipeline.append(order_qty)

    total_cost = round(total_lost * lost_sale_cost + total_holding * holding_cost, 2)
    return round(total_lost, 2), round(total_holding, 2), int(total_oos_days), total_cost


def _compute_metrics(
    train_raw: pd.DataFrame,
    test_df: pd.DataFrame,
    preds: np.ndarray,
    actual_col: str,
    model_name: str,
    horizon_days: int,
) -> ForecastModelReport:
    actual = test_df[actual_col].to_numpy(dtype=float)
    preds_clean = np.maximum(0.0, np.asarray(preds, dtype=float))
    err = preds_clean - actual
    mae = float(np.mean(np.abs(err)))
    rmse = float(np.sqrt(np.mean(err ** 2)))
    total_actual = float(np.sum(actual))
    wape = round(float(np.sum(np.abs(err)) / total_actual), 4) if total_actual > 0 else None
    bias = float(np.mean(err))

    oos_mask = (test_df["is_stockout"] == 1).to_numpy()
    if oos_mask.any():
        oos_mae = round(float(np.mean(np.abs(err[oos_mask]))), 4)
        oos_bias = round(float(np.mean(err[oos_mask])), 4)
    else:
        oos_mae = None
        oos_bias = None

    tmp = test_df[["product_id"]].copy()
    tmp["abs_err"] = np.abs(err)
    worst_sku_mae = round(float(tmp.groupby("product_id")["abs_err"].mean().max()), 4)

    sim_lost, sim_hold, sim_oos_days, sim_cost = _simulate_stateful_inventory(
        train_raw, test_df, preds_clean, actual_col
    )

    return ForecastModelReport(
        model_name=model_name,
        horizon_days=horizon_days,
        mae=round(mae, 4),
        rmse=round(rmse, 4),
        wape=wape,
        bias=round(bias, 4),
        stockout_slice_mae=oos_mae,
        stockout_slice_bias=oos_bias,
        worst_sku_mae=worst_sku_mae,
        sim_lost_sales_units=sim_lost,
        sim_ending_holding_units=sim_hold,
        sim_stockout_days=sim_oos_days,
        sim_total_cost=sim_cost,
    )


def evaluate_forecasting_models(
    panel_df: pd.DataFrame,
    test_days: int = 14,
) -> dict[str, Any]:
    """Fixed-origin multi-step chronological evaluation (zero test-window actuals leakage)."""
    df = panel_df.copy()
    df["business_date"] = pd.to_datetime(df["business_date"]).dt.date
    unique_dates = sorted(df["business_date"].unique())
    if len(unique_dates) <= test_days + 7:
        raise ValueError("Panel must contain more than test_days + 7 days for chronological validation.")

    cutoff_date = unique_dates[-test_days]
    actual_eval_col = "true_demand" if "true_demand" in df.columns else "observed_sales"

    train_raw = df[df["business_date"] < cutoff_date].copy()
    test_raw = df[df["business_date"] >= cutoff_date].copy().reset_index(drop=True)
    for c in ("promo_flag", "unit_price"):
        if c not in train_raw.columns:
            train_raw[c] = 0
            test_raw[c] = 0

    # Baseline 1 & 2: Fixed-origin Naive Last & Seasonal Naive (7-day repeating pre-cutoff week)
    p_naive = np.zeros(len(test_raw), dtype=float)
    p_snaive = np.zeros(len(test_raw), dtype=float)
    test_dates_sorted = sorted(test_raw["business_date"].unique())
    date_to_h = {d: i for i, d in enumerate(test_dates_sorted)}

    for (store_id, product_id), grp in test_raw.groupby(["store_id", "product_id"]):
        hist_vals = train_raw[(train_raw["store_id"] == store_id) & (train_raw["product_id"] == product_id)].sort_values(
            "business_date"
        )["observed_sales"].to_numpy(dtype=float)
        last_val = float(hist_vals[-1])
        last_week = hist_vals[-7:] if len(hist_vals) >= 7 else np.resize(hist_vals, 7)
        for idx, row in grp.iterrows():
            h = date_to_h[row["business_date"]]
            p_naive[idx] = last_val
            p_snaive[idx] = float(last_week[h % len(last_week)])

    feature_cols = ["dow", "is_weekend", "promo_flag", "unit_price", "lag_1", "lag_7", "roll_mean_7", "roll_mean_14"]

    # Baseline 3: XGBoost trained on observed censored sales -> recursive fixed-origin forecast
    feat_train_obs = _add_strict_lag_features(train_raw, target_col="observed_sales").dropna(subset=["lag_1", "lag_7"])
    xgb_obs = XGBRegressor(n_estimators=80, max_depth=4, learning_rate=0.08, random_state=42, n_jobs=1, verbosity=0)
    xgb_obs.fit(feat_train_obs[feature_cols].to_numpy(dtype=float), feat_train_obs["observed_sales"].to_numpy(dtype=float))
    p_xgb_obs = _recursive_fixed_origin_forecast(xgb_obs, train_raw, test_raw, "observed_sales", feature_cols)

    # Baseline 4: Two-stage stockout-aware recovery (train split ONLY) -> recursive fixed-origin forecast
    train_raw["recovered_demand"] = _recover_latent_demand_train(train_raw)
    feat_train_rec = _add_strict_lag_features(train_raw, target_col="recovered_demand").dropna(subset=["lag_1", "lag_7"])
    xgb_rec = XGBRegressor(n_estimators=80, max_depth=4, learning_rate=0.08, random_state=42, n_jobs=1, verbosity=0)
    xgb_rec.fit(feat_train_rec[feature_cols].to_numpy(dtype=float), feat_train_rec["recovered_demand"].to_numpy(dtype=float))
    p_xgb_rec = _recursive_fixed_origin_forecast(xgb_rec, train_raw, test_raw, "recovered_demand", feature_cols)

    reports = [
        _compute_metrics(train_raw, test_raw, p_naive, actual_eval_col, "naive_last", test_days),
        _compute_metrics(train_raw, test_raw, p_snaive, actual_eval_col, "seasonal_naive_7d", test_days),
        _compute_metrics(train_raw, test_raw, p_xgb_obs, actual_eval_col, "xgboost_observed_censored", test_days),
        _compute_metrics(train_raw, test_raw, p_xgb_rec, actual_eval_col, "stockout_aware_two_stage", test_days),
    ]
    best_by_mae = min(reports, key=lambda r: r.mae).model_name
    best_by_cost = min(reports, key=lambda r: r.sim_total_cost).model_name

    return {
        "evaluation_protocol": "fixed_origin_multi_step_no_test_lag_leakage",
        "cutoff_date": str(cutoff_date),
        "horizon_days": test_days,
        "test_rows": int(len(test_raw)),
        "evaluation_target": actual_eval_col,
        "best_model_by_mae": best_by_mae,
        "best_model_by_decision_cost": best_by_cost,
        "models": [asdict(r) for r in reports],
    }


def evaluate_cost_sensitivity(panel_df: pd.DataFrame, test_days: int = 14) -> list[dict[str, Any]]:
    """Sweep shortage penalty, holding cost, and lead time to test policy sensitivity honestly."""
    df = panel_df.copy()
    df["business_date"] = pd.to_datetime(df["business_date"]).dt.date
    unique_dates = sorted(df["business_date"].unique())
    cutoff_date = unique_dates[-test_days]
    actual_eval_col = "true_demand" if "true_demand" in df.columns else "observed_sales"
    train_raw = df[df["business_date"] < cutoff_date].copy()
    test_raw = df[df["business_date"] >= cutoff_date].copy().reset_index(drop=True)
    for c in ("promo_flag", "unit_price"):
        if c not in train_raw.columns:
            train_raw[c] = 0
            test_raw[c] = 0

    test_dates_sorted = sorted(test_raw["business_date"].unique())
    date_to_h = {d: i for i, d in enumerate(test_dates_sorted)}
    p_naive = np.zeros(len(test_raw), dtype=float)
    for (store_id, product_id), grp in test_raw.groupby(["store_id", "product_id"]):
        last_val = float(
            train_raw[(train_raw["store_id"] == store_id) & (train_raw["product_id"] == product_id)]
            .sort_values("business_date")["observed_sales"]
            .iloc[-1]
        )
        for idx, _ in grp.iterrows():
            p_naive[idx] = last_val

    feature_cols = ["dow", "is_weekend", "promo_flag", "unit_price", "lag_1", "lag_7", "roll_mean_7", "roll_mean_14"]
    feat_obs = _add_strict_lag_features(train_raw, "observed_sales").dropna(subset=["lag_1", "lag_7"])
    xgb_obs = XGBRegressor(n_estimators=80, max_depth=4, learning_rate=0.08, random_state=42, n_jobs=1, verbosity=0)
    xgb_obs.fit(feat_obs[feature_cols].to_numpy(dtype=float), feat_obs["observed_sales"].to_numpy(dtype=float))
    p_xgb_obs = _recursive_fixed_origin_forecast(xgb_obs, train_raw, test_raw, "observed_sales", feature_cols)

    train_raw["recovered_demand"] = _recover_latent_demand_train(train_raw)
    feat_rec = _add_strict_lag_features(train_raw, "recovered_demand").dropna(subset=["lag_1", "lag_7"])
    xgb_rec = XGBRegressor(n_estimators=80, max_depth=4, learning_rate=0.08, random_state=42, n_jobs=1, verbosity=0)
    xgb_rec.fit(feat_rec[feature_cols].to_numpy(dtype=float), feat_rec["recovered_demand"].to_numpy(dtype=float))
    p_xgb_rec = _recursive_fixed_origin_forecast(xgb_rec, train_raw, test_raw, "recovered_demand", feature_cols)

    regimes = [
        ("Balanced (lost=4, hold=0.5, LT=2d)", 4.0, 0.5, 2),
        ("High Shortage Penalty (lost=10, hold=0.25, LT=2d)", 10.0, 0.25, 2),
        ("Long Lead Time (lost=8, hold=0.5, LT=4d)", 8.0, 0.5, 4),
        ("High Holding Cost (lost=2, hold=0.8, LT=2d)", 2.0, 0.8, 2),
    ]
    model_preds = {
        "naive_last": p_naive,
        "xgboost_observed_censored": p_xgb_obs,
        "stockout_aware_two_stage": p_xgb_rec,
    }
    rows: list[dict[str, Any]] = []
    for label, lcost, hcost, lt in regimes:
        costs: dict[str, float] = {}
        lost_units: dict[str, float] = {}
        for mname, preds in model_preds.items():
            lost, _, _, tot = _simulate_stateful_inventory(
                train_raw, test_raw, preds, actual_eval_col, lead_time_days=lt, lost_sale_cost=lcost, holding_cost=hcost
            )
            costs[mname] = tot
            lost_units[mname] = lost
        winner = min(costs, key=lambda k: costs[k])
        rows.append(
            {
                "regime": label,
                "winner_by_cost": winner,
                "naive_cost": costs["naive_last"],
                "xgb_obs_cost": costs["xgboost_observed_censored"],
                "two_stage_cost": costs["stockout_aware_two_stage"],
                "naive_lost_units": lost_units["naive_last"],
                "two_stage_lost_units": lost_units["stockout_aware_two_stage"],
            }
        )
    return rows
