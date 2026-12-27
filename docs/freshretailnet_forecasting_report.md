# Phase 5 Real-Data Forecasting Report — FreshRetailNet-50K (250 Store-SKU Sample)

> **Qualification:** Evaluated on the first 250 `(store_id, product_id)` series from real `FreshRetailNet-50K` (`24,250` total rows across 90-day train + 7-day `eval.parquet` horizon) using `fixed_origin_multi_step_no_test_lag_leakage`.
> Because true uncensored demand is unobserved on stockout days in `eval.parquet`, `evaluation_target` is `observed_sales`.

- **Cutoff date:** `2024-06-26` (`horizon_days=7`, `test_rows=1750`)
- **Best by MAE:** `xgboost_observed_censored` | **Best by Sim Cost:** `xgboost_observed_censored`

| Model | MAE | RMSE | WAPE | Bias | Stockout MAE | Stockout Bias | Worst SKU MAE | Sim Cost |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `naive_last` | 0.5433 | 0.9752 | 0.4148 | 0.0841 | 0.5417 | 0.1054 | 4.6143 | 4347.01 |
| `seasonal_naive_7d` | 0.5046 | 0.8312 | 0.3852 | -0.0012 | 0.5013 | 0.03 | 2.6571 | 3895.06 |
| `xgboost_observed_censored` | 0.4258 | 0.7219 | 0.3251 | -0.034 | 0.416 | 0.0252 | 2.3009 | 3673.91 |
| `stockout_aware_two_stage` | 0.4396 | 0.7061 | 0.3356 | 0.1237 | 0.4764 | 0.2011 | 2.0652 | 4236.46 |
