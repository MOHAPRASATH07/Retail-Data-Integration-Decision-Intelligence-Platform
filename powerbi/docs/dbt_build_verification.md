# Live dbt Build Verification (PostgreSQL 16)

- **dbt version:** `1.13.0-b1` with `dbt-postgres 1.11.0`
- **Target:** `retail_pg` (`postgres:16-alpine`, `127.0.0.1:5433`, database `retail_dw`, schema `retail_gold`)
- **Commands executed:**
  - `dbt parse --no-partial-parse --project-dir dbt --profiles-dir dbt` → **exit `0`, `0` warnings**
  - `dbt debug --project-dir dbt --profiles-dir dbt` → **`All checks passed!`**
  - `dbt build --project-dir dbt --profiles-dir dbt` → **`Done. PASS=15 WARN=0 ERROR=0 SKIP=0 NO-OP=0 REUSED=0 TOTAL=15`** (`1.57s`)

## Built Resources
- **Table model:** `retail_gold.fact_sales_daily_mart`
- **View model:** `retail_gold.kpi_summary`
- **Data tests (13 passed):** `reconcile_sales_totals`, source `unique`/`not_null`/`accepted_values` tests (`fact_sales_txn`, `fact_sales_daily`), and mart/semantic model tests.

> **Note:** `dbt/models/schema.yml` was updated to nest `accepted_values` `values` under `arguments:` for dbt 1.13 compatibility.
