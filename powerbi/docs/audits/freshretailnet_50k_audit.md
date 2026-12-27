# Phase 1 Dataset Audit — FreshRetailNet-50K

- **Source:** Hugging Face `Dingdong-Inc/FreshRetailNet-50K` (`train.parquet` + `eval.parquet`)
- **License:** CC BY 4.0
- **Intended Phase:** Phase 5 (Stockout-aware demand forecasting)

## 1. Structural Profile (Observed)
- **Train split (`train.parquet`):** `4,500,000` rows | `898` stores | `865` SKUs | `2024-03-28` to `2024-06-25`
- **Eval split (`eval.parquet`):** `350,000` rows | `2024-06-26` to `2024-07-02` (7-day horizon)
- **Grain:** Daily row per `(store_id, product_id, dt)` with embedded 24-element hourly arrays (`hours_sale`, `hours_stock_status`)

## 2. Stockout & Censoring Evidence (Observed)
- **Train stockout-day rate (`stock_hour6_22_cnt > 0`):** `44.27%`
- **Eval stockout-day rate (`stock_hour6_22_cnt > 0`):** `40.98%`
- **Mean daily `sale_amount` on in-stock days vs. stockout days:** `0.9745` vs `1.0289`

## 3. Limitations
- Fresh/perishable e-commerce retail context; does not test arbitrary CSV/Excel schema drift or general supermarket POS billing.
- Ground-truth latent demand during stockout hours is unobserved in `eval.parquet` (evaluated against observed `sale_amount`).
