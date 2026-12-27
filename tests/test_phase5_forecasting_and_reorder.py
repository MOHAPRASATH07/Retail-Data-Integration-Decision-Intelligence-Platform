"""Phase 5 tests: fixed-origin forecasting (zero test-lag leakage), stateful sim & replenishment."""

from src.forecasting.demand_model import (
    evaluate_cost_sensitivity,
    evaluate_forecasting_models,
    generate_censored_retail_panel,
)
from src.forecasting.replenishment import compute_replenishment


def test_fixed_origin_forecasting_zero_test_leakage() -> None:
    panel = generate_censored_retail_panel(n_skus=6, n_stores=2, n_days=45, seed=7)
    report1 = evaluate_forecasting_models(panel, test_days=10)
    assert report1["evaluation_protocol"] == "fixed_origin_multi_step_no_test_lag_leakage"
    assert len(report1["models"]) == 4

    # Adversarial leakage test: corrupt test-window observed_sales & is_stockout!
    # A true fixed-origin model must produce IDENTICAL MAE/bias against unchanged true_demand!
    corrupted = panel.copy()
    cutoff = sorted(corrupted["business_date"].unique())[-10]
    mask_test = corrupted["business_date"] >= cutoff
    corrupted.loc[mask_test, "observed_sales"] = 99999.0
    report2 = evaluate_forecasting_models(corrupted, test_days=10)

    by_1 = {m["model_name"]: m for m in report1["models"]}
    by_2 = {m["model_name"]: m for m in report2["models"]}
    for mname in by_1:
        assert by_1[mname]["mae"] == by_2[mname]["mae"], f"Test-window leakage detected in {mname}!"
        assert by_1[mname]["bias"] == by_2[mname]["bias"], f"Test-window leakage detected in {mname}!"

    assert abs(by_1["stockout_aware_two_stage"]["stockout_slice_bias"]) <= abs(
        by_1["xgboost_observed_censored"]["stockout_slice_bias"]
    )

    sens = evaluate_cost_sensitivity(panel, test_days=10)
    assert len(sens) == 4
    assert all("winner_by_cost" in row for row in sens)


def test_constrained_replenishment_refusal_and_calculation() -> None:
    refused = compute_replenishment(
        product_id="SKU1",
        store_id="ST1",
        avg_daily_forecast=12.0,
        daily_demand_std=3.0,
        stock_on_hand=None,
        inbound_qty=None,
        inbound_status=None,
        lead_time_days=None,
    )
    assert refused.status == "refused"
    assert "stock_on_hand" in refused.missing_fields
    assert "lead_time_days" in refused.missing_fields

    rec = compute_replenishment(
        product_id="SKU1",
        store_id="ST1",
        avg_daily_forecast=10.0,
        daily_demand_std=2.0,
        stock_on_hand=15.0,
        inbound_qty=0.0,
        inbound_status="none",
        lead_time_days=4,
        moq=5,
    )
    assert rec.status == "recommended"
    assert rec.recommended_order_qty is not None and rec.recommended_order_qty > 0
    assert rec.recommended_order_qty % 5 == 0
