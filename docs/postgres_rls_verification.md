# Live PostgreSQL 16 RLS Verification

- **Date:** 2026-12-27
- **Database:** `postgres:16-alpine` (`retail_pg` container on `127.0.0.1:5433/retail_dw`)
- **Application Role:** `retail_app` (`NOSUPERUSER NOBYPASSRLS`)
- **Command:** `pytest tests/test_postgres_rls.py -v`
- **Environment:** Python 3.12.4, pytest 9.1.1

## Observed Result

```text
collected 1 item

tests\test_postgres_rls.py .                                             [100%]

============================== 1 passed in 0.58s ==============================
```

## Verified Guarantees

1. Zero rows visible without `app.current_tenant_id` session context.
2. Tenant A reads only its own records and executes dbt semantic KPI & reconciliation SQL live.
3. Duplicate `(tenant_id, source_id, source_txn_id, line_fingerprint)` raises `UniqueViolation`.
4. Tenant B sees zero rows across all tenant-scoped tables.
5. Tenant B attempting to spoof `tenant_id='rls_tenant_a'` on `INSERT` raises `InsufficientPrivilege` (`WITH CHECK` RLS policy).
