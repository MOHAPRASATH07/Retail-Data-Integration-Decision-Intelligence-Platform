# Power BI Core Report Setup (Phase 4)

> **Status:** `powerbi/retail_executive_core.pbix` is a manual Power BI Desktop deliverable. All governed DAX measures (`measures.dax`) and Power Query M connections (`power_query_postgres.m`) are ready to bind directly to PostgreSQL 16 (`127.0.0.1:5433`, database `retail_dw`, schema `retail_gold`).

## Steps to Build & Verify `powerbi/retail_executive_core.pbix`
1. Ensure PostgreSQL 16 is running: `docker start retail_pg` (or `docker compose up -d`).
2. Open **Power BI Desktop** (`C:\Program Files\Microsoft Power BI Desktop\bin\PBIDesktop.exe`).
3. Create blank queries from `power_query_postgres.m` for:
   - `fact_sales_daily`, `fact_inventory_obs`, `dim_product`, `dim_store`, `dim_date`, `meta_reconciliation_runs`, and `kpi_summary`.
4. Add the governed DAX measures from `measures.dax`.
5. Build the **4 sections** (Executive Sales Overview, Product Performance, Inventory & Stockouts, Data Quality & Reconciliation) and verify every measure matches `retail_gold.kpi_summary` to `±0.01`.
6. Save as `powerbi/retail_executive_core.pbix`.

## Verified SQL Baseline (`retail_gold.kpi_summary` — `tenant_demo`)
- `Net Sales`: `355,630.00`
- `Gross Units Sold`: `1,348.0` | `Units Returned`: `4.0` | `Net Units`: `1,344.0`
- `Average Selling Price`: `264.6057` (`Net Sales / Net Units`)
- `Stockout Rate`: `2.68%` (`9 / 336`) | `Stock Availability`: `97.32%`
- `Reconciliation Status`: `VERIFIED`
