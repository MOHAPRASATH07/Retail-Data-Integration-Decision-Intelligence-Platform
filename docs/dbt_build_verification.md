# Live dbt Build Verification

- **Date:** 2026-12-27
- **Database:** `postgres:16-alpine` (`retail_pg` container on `127.0.0.1:5433/retail_dw`)
- **Tooling:** `dbt=1.13.0-b1`, `dbt-postgres=1.11.0`
- **Command:** `dbt build --project-dir dbt --profiles-dir dbt`

## Observed Result

```text
Found 2 models, 13 data tests, 9 sources, 480 macros

9 of 15 OK created sql table model retail_gold.fact_sales_daily_mart [SELECT 336 in 0.38s]
10 of 15 OK created sql view model retail_gold.kpi_summary .......... [CREATE VIEW in 0.37s]
1 of 15 PASS reconcile_sales_totals ................................. [PASS in 0.26s]
...
Finished running 1 table model, 13 data tests, 1 view model in 1.68s.
Completed successfully
Done. PASS=15 WARN=0 ERROR=0 SKIP=0 NO-OP=0 REUSED=0 TOTAL=15
```
