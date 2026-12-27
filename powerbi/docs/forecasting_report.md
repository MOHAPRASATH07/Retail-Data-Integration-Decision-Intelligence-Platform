# Phase 5 Forecasting Report (Fixed-Origin Multi-Step, Simulated Censored-Demand Panel)

> **Audit Qualification:** Evaluated on a **synthetic simulated 90-day panel** (12 SKUs x 3 stores, ~22% simulated stockouts, 504 test rows) using a **fixed-origin 14-day multi-step protocol** (zero test-window actuals enter lag features). Does **not** establish real-world retailer forecasting accuracy.

- **Protocol:** `fixed_origin_multi_step_no_test_lag_leakage`
- **Chronological cutoff:** `2026-03-18` (`horizon_days=14`, `test_rows=504`)
- **Evaluation target:** `true_demand`
- **Stateful simulator:** Daily `(s, S)` pipeline with `lead_time=2d`, safety stock `1.65 * std * sqrt(L)`, `lost_sales * 4.0 + ending_holding * 0.5`

| Model | MAE | RMSE | WAPE | Bias | Stockout MAE | Stockout Bias | Worst SKU MAE | Lost Units | Holding Units | OOS Days | Sim Cost |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `naive_last` | 8.9246 | 12.2801 | 0.3982 | -6.4127 | 8.9712 | -6.7019 | 18.0 | 476.0 | 25927.0 | 41 | 14867.5 |
| `seasonal_naive_7d` | 8.2222 | 10.9713 | 0.3669 | -3.5952 | 8.25 | -2.6538 | 10.8095 | 61.0 | 31643.0 | 8 | 16065.5 |
| `xgboost_observed_censored` | 5.5493 | 7.2569 | 0.2476 | -3.6796 | 4.8642 | -3.1885 | 7.5327 | 0.0 | 30990.0 | 1 | 15495.0 |
| `stockout_aware_two_stage` | 4.1963 | 5.26 | 0.1872 | -0.1267 | 4.0559 | 0.1811 | 4.9136 | 0.0 | 37286.0 | 2 | 18643.0 |

## Cost & Lead-Time Sensitivity Analysis

| Cost / Lead-Time Regime | Winner by Cost | Naive Cost | XGB Observed Cost | Two-Stage Cost | Naive Lost Units | Two-Stage Lost Units |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Balanced (lost=4, hold=0.5, LT=2d) | `naive_last` | 14867.5 | 15495.0 | 18643.0 | 476.0 | 0.0 |
| High Shortage Penalty (lost=10, hold=0.25, LT=2d) | `xgboost_observed_censored` | 11241.75 | 7747.5 | 9321.5 | 476.0 | 0.0 |
| Long Lead Time (lost=8, hold=0.5, LT=4d) | `xgboost_observed_censored` | 21042.0 | 17322.0 | 21491.5 | 976.0 | 173.0 |
| High Holding Cost (lost=2, hold=0.8, LT=2d) | `naive_last` | 21693.6 | 24792.0 | 29828.8 | 476.0 | 0.0 |
