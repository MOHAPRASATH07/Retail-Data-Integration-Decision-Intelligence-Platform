# Live PostgreSQL 16 Row-Level Security (RLS) Verification

- **Database:** `postgres:16-alpine` via `docker-compose.yml` (`retail_pg`, host port `5433:5432`)
- **DDL Applied:** `src/warehouse/postgres_rls.sql`
- **Restricted Test Role:** `retail_app` (`NOSUPERUSER NOBYPASSRLS`)
- **Test File:** `tests/test_postgres_rls.py`
- **Observed Result:** `pytest tests/test_postgres_rls.py -v` → **`1 passed in 0.44s`**

## Assertions Verified Live Against PostgreSQL 16
1. **No tenant context:** `SELECT COUNT(*) FROM retail_gold.fact_sales_txn` returns `0`.
2. **Tenant A insert & native dbt SQL execution:** `kpi_summary.sql` computes `net_units = 4.0`, `net_sales = 200.0`, `ASP = 50.0` (ratio of sums under `deduct_returns`); `reconcile_sales_totals.sql` returns `0` failing rows.
3. **Order-independent duplicate protection:** Duplicate `(tenant_id, source_id, source_txn_id, line_fingerprint)` raises PostgreSQL `UniqueViolation`.
4. **Cross-tenant `SELECT` isolation:** Tenant B context returns `0` rows across `dim_retailer`, `dim_source_system`, `dim_store`, `dim_product`, `fact_sales_txn`, `fact_sales_daily`, and `meta_reconciliation_runs`.
5. **Cross-tenant `INSERT` spoof block:** Inserting `tenant_id = 'rls_tenant_a'` while context is `'rls_tenant_b'` raises PostgreSQL `InsufficientPrivilege` (`WITH CHECK` RLS policy).
