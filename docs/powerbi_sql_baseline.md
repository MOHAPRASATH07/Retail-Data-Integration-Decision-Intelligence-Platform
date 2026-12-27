# Power BI ↔ Live PostgreSQL 16 SQL Baseline

Connect Power BI Desktop to **PostgreSQL database** (`127.0.0.1:5433`, database `retail_dw`, schema `retail_gold`).

## Seeded Dataset Scope (`tenant_demo`)
- **Stores:** `3` (`STR_01`, `STR_02`, `STR_03`)
- **Products:** `8` SKUs (`SKU-101` .. `SKU-108`)
- **Dates:** `14` days (`2026-11-01` to `2026-11-14`)
- **Rows:** `336` transaction lines, `336` daily aggregated rows, `336` inventory observations (`closing`, `store`, `daily`)
- **dbt build:** `PASS=15 WARN=0 ERROR=0 SKIP=0 TOTAL=15` (`1.62s`)

## Exact Expected DAX Values (Reconcile to `±0.01`)

| Metric | SQL Ground Truth (`retail_gold.kpi_summary`) | Power BI DAX Measure |
| :--- | :---: | :--- |
| **Net Sales** | **`355,630.00`** | `[Net Sales]` |
| **Gross Units Sold** | **`1,348.0`** | `[Gross Units Sold]` |
| **Units Returned** | **`4.0`** | `[Units Returned]` |
| **Net Units Sold** | **`1,344.0`** | `[Net Units Sold]` |
| **Average Selling Price** | **`264.61`** (`264.6057`) | `[Average Selling Price]` |
| **Stockout Rate** | **`2.68%`** (`9 / 336`) | `[Stockout Rate]` |
| **Stock Availability** | **`97.32%`** | `[Stock Availability]` |
| **Reconciliation Status** | **`VERIFIED`** | `[Reconciliation Status]` |
