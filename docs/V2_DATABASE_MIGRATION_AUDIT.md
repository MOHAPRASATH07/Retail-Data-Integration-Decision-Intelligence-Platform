# Meridian V2 — Phase A: Database Unification Audit & Migration Plan

> **Status:** **READ-ONLY AUDIT & DESIGN (STOPPED AT APPROVAL GATE)**  
> No source files were modified. Implementation begins only after this plan is reviewed and approved.

---

## Step 1 — Audit of Current Database & State Dependencies

### 1.1 Split-Brain Reality
| Runtime Path | Database | Consumer |
| :--- | :--- | :--- |
| FastAPI (`src/api/app.py:116`) + Meridian Web UI (`src/web/`) | Local DuckDB file (`data/warehouse.duckdb`) | Uploads, schema matching, Data Health, KPIs, Q&A |
| Docker Compose (`docker-compose.yml`), `dbt/`, `superset/` | PostgreSQL 16 (`retail_dw`, schema `retail_gold`, port `5433`) | Forced RLS tests, dbt models/tests, optional Apache Superset |

**Impact:** Files uploaded in the Meridian UI never land in PostgreSQL 16 and never appear in `dbt` or Apache Superset.

### 1.2 Every DuckDB-Specific Dependency Found
| Location | Current DuckDB Construct | PostgreSQL 16 Equivalent / Risk |
| :--- | :--- | :--- |
| `src/warehouse/engine.py:13,63` | `import duckdb`; `self.conn = duckdb.connect(self.db_path)` | Replace direct connection usage with a `WarehouseRepository` backend (`psycopg2` pool / SQLAlchemy engine for Postgres). Single shared DuckDB `conn` has no thread lock. |
| `src/warehouse/engine.py:73-249` | `VARCHAR`, `DOUBLE`, `INTEGER`, `?` placeholders | Postgres uses `TEXT`, `NUMERIC(18,4)` (exact decimal math for money), `TIMESTAMPTZ`, `JSONB`, `%s` placeholders. |
| `src/warehouse/engine.py:254-261` | `PRAGMA table_info('...')` ad-hoc forward migration | Postgres has no `PRAGMA`; replace with versioned migrations (Alembic or ordered SQL files). |
| `src/warehouse/engine.py:283,287,673,676,1017,1020,1127,1128` | `INSERT OR IGNORE INTO ...` | Postgres uses `INSERT ... ON CONFLICT (...) DO NOTHING` — **and never use it to mask cross-tenant ID collisions.** |
| `src/warehouse/engine.py:1155` | `INSERT OR REPLACE INTO fact_inventory_obs` (legacy `ingest_inventory`) | DuckDB-only; remove/deprecate legacy method in favor of validated `ingest_inventory_validated`. |
| `src/warehouse/engine.py:703` | `md5(tenant_id \|\| ...)` for `aggregated_from_txn` keys | Inconsistent with `_stable_id` (`sha256[:24]`) used in Python for `daily_summary` (`engine.py:647`). Standardize on `sha256[:24]` (or `encode(sha256(...), 'hex')`). |
| `src/warehouse/engine.py:1239,1243,1257,1267,1284` | `.df()` cursor method returning `pandas.DataFrame` | `psycopg2` cursors do not have `.df()`. Use explicit row mapping or `pd.read_sql_query` / dict records. |
| `src/analytics/kpis.py:42,265,293` | Direct `wh.conn.execute(..., params)` with `?` placeholders and `.df()` | Analytics layer leaks DuckDB internals. Move queries behind repository methods so `kpis.py` never touches `wh.conn`. |

### 1.3 In-Memory Runtime State (Non-Persistent / Multi-Worker Unsafe)
| Location | Current State | Failure Mode |
| :--- | :--- | :--- |
| `src/api/app.py:131,323,341` | `staged_files: dict[str, dict[str, Any]]` | Lost on API restart; breaks across >1 uvicorn worker; unbounded RAM growth (no TTL cleanup). |
| `src/api/auth.py:15,56,61,110` | `_REVOKED_JTIS: set[str]` | Revoked tokens become valid again after API restart; not shared across workers. |
| `src/api/auth.py:14` | `_DEFAULT_DEV_SECRET` fallback | Safe only for isolated local dev/CI; fail-closed required for production env. |

### 1.4 Global Primary Key & Schema Drift Defects
1. **Tenant Collision Trap (`engine.py:73,80` & `postgres_rls.sql:10,18`):**
   - `dim_retailer.retailer_id` and `dim_source_system.source_id` are **global** single-column primary keys.
   - If Tenant A and Tenant B both register `source_id = 'pos_csv'` (or `retailer_id = 'ret_01'`), `INSERT OR IGNORE` silently drops Tenant B's registration (DuckDB) or fails with PK violation / RLS conflict (Postgres).
2. **Column / Type / Constraint Drift (`engine.py` vs `postgres_rls.sql`):**
   - `silver_quarantine`: DuckDB stores `net_amt_raw DOUBLE`; `postgres_rls.sql:106` is **missing `net_amt_raw`**!
   - `fact_sales_txn` & `fact_sales_daily`: DuckDB uses `business_date DATE`; `postgres_rls.sql:172,193` uses `date_sk INTEGER REFERENCES dim_date(date_sk)` (requires `dim_date` auto-population before insert).
   - `fact_sales_txn` / `fact_inventory_obs`: DuckDB uses `DOUBLE` (binary float); Postgres uses `NUMERIC(18,4)` (exact decimal — prevents rounding drift).
   - `meta_schema_versions`: DuckDB column is `drift_json`; Postgres column is `drift_summary JSONB`.
   - `meta_quarantine_actions`: Exists in both now, **but** append-only enforcement (`REVOKE UPDATE, DELETE`) is not yet granted in SQL.
3. **Hardcoded Currency (`src/analytics/qa_engine.py`, `src/web/app.js`):**
   - `₹` is hardcoded instead of reading `dim_retailer.currency`.
4. **dbt Compatibility (`dbt/models/semantic/kpi_summary.sql`):**
   - `dbt` reads from `retail_gold.fact_sales_daily` and exposes `avg_selling_price` (aligned with `superset/README.md`).
   - `fact_sales_daily` joins `dim_date` in Postgres; any Python Postgres adapter must ensure `dim_date` rows exist for every incoming `business_date` inside the same transaction.

---

## Step 2 — Target V2 Architecture & Design

### 2.1 `WarehouseRepository` Protocol (`src/warehouse/repository.py`)
Define a strict, backend-agnostic `typing.Protocol` (no `.conn`, no `.df()`, no raw SQL leaks):
- `register_retailer_and_source(tenant_id, retailer_id, retailer_name, source_id, source_name, grain_type, default_tax_mode, currency, feed_type)`
- `detect_schema_drift(tenant_id, source_id, dtypes_map) -> DriftReport`
- `save_approved_mapping(...) -> str`
- `ingest_sales(...) -> IngestResult`
- `ingest_inventory_validated(...) -> IngestResult`
- `record_quarantine_action(tenant_id, quarantine_id, decision, reason, decided_by) -> dict`
- `get_quarantine_df(tenant_id, upload_id=None) -> pd.DataFrame`
- `get_quarantine_actions_df(tenant_id, quarantine_id=None) -> pd.DataFrame`
- `get_lineage_df(tenant_id) -> pd.DataFrame`
- `get_kpi_inputs(tenant_id, retailer_id=None) -> KPIInputs` (sales meta, reconciliation status, totals, inventory stats, retailer currency)
- `get_product_performance(tenant_id, retailer_id=None, limit=10) -> pd.DataFrame`
- `get_daily_sales_trend(tenant_id, retailer_id=None) -> pd.DataFrame`
- **New persistence methods:**
  - `save_staged_upload(staging_id, tenant_id, source_id, file_name, sha256, schema_version_id, file_path, ttl_seconds)`
  - `get_staged_upload(staging_id, tenant_id) -> StagedUpload | None`
  - `delete_staged_upload(staging_id, tenant_id)`
  - `revoke_token(jti, tenant_id, expires_at)` / `is_token_revoked(jti) -> bool`

**Implementations:**
- `DuckDBWarehouse(WarehouseRepository)` — wraps current `engine.py` logic for fast isolated unit tests & offline notebooks.
- `PostgresWarehouse(WarehouseRepository)` — production authoritative adapter using `psycopg2.pool.ThreadedConnectionPool` (env `DATABASE_URL` or `PGHOST`/`PGPORT`/`PGDATABASE`/`PGUSER`/`PGPASSWORD`).
- Factory `create_warehouse_from_env()` selects `PostgresWarehouse` when `RETAIL_WAREHOUSE_BACKEND=postgres` (default in Docker/prod) or `DuckDBWarehouse` when `duckdb` (default for unit tests).

### 2.2 Composite Tenant-Scoped Primary & Foreign Keys
Every business identifier is scoped by `tenant_id` so two tenants can independently register `ret_01` and `pos_csv`:

```sql
-- Retailers: two tenants can both have retailer_id='ret_01'
PRIMARY KEY (tenant_id, retailer_id)

-- Sources: two tenants can both have source_id='pos_csv'
PRIMARY KEY (tenant_id, source_id)
FOREIGN KEY (tenant_id, retailer_id) REFERENCES retail_gold.dim_retailer(tenant_id, retailer_id)

-- Stores, Products, Uploads, Facts all carry composite FKs referencing (tenant_id, ...)
UNIQUE (tenant_id, retailer_id, store_code)
UNIQUE (tenant_id, canonical_sku)
UNIQUE (tenant_id, source_id, file_sha256)
UNIQUE (tenant_id, source_id, source_txn_id, line_fingerprint)
```

- **No `INSERT OR IGNORE` masking collisions:** On `(tenant_id, source_id)` conflict, either update explicitly only when owned by the same `tenant_id`, or raise an explicit error — RLS `WITH CHECK` blocks cross-tenant writes at the DB layer.
- **Append-only audit protection:** `REVOKE UPDATE, DELETE ON retail_gold.meta_quarantine_actions FROM retail_app;` so even application code cannot tamper with historical audit decisions.

### 2.3 Transaction Boundaries & RLS Context
Every `PostgresWarehouse` method wraps DB work in a single context manager:
```python
with self._tenant_tx(tenant_id) as cur:
    # SELECT set_config('app.current_tenant_id', %s, true);  (transaction-local!)
    # ... all reads/writes + dim_date upsert + independent reconciliation query ...
```
- Using `is_local=true` ensures pooled connections **never leak** `app.current_tenant_id` to the next request.
- `meta_uploads`, `bronze_raw_files`, `silver_quarantine`, fact inserts, reconciliation totals, and lineage rows commit or roll back **atomically**.

### 2.4 Persistent Upload Staging & Token Revocation
- **New table `retail_gold.meta_staged_uploads`** (RLS-scoped by `tenant_id`):
  - Columns: `staging_id PK`, `tenant_id`, `source_id`, `file_name`, `file_sha256`, `schema_version_id`, `storage_uri` (local volume path `data/staging/...` or S3/GCS URI), `expires_at TIMESTAMPTZ`, `created_at TIMESTAMPTZ`.
  - Survives API restarts and works across multiple workers. Expired staged files are purged cleanly.
- **New table `retail_gold.meta_revoked_tokens`** (no tenant RLS on lookup by `jti` — restricted to auth service role):
  - Columns: `jti TEXT PRIMARY KEY`, `tenant_id TEXT`, `expires_at TIMESTAMPTZ NOT NULL`, `revoked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()`.
  - Token revocation survives API restarts and is shared across all workers.

### 2.5 Database Migration Strategy
- Adopt **Alembic** (`alembic/` targeting PostgreSQL `retail_gold`) with versioned, forward-and-rollback migration scripts:
  - `0001_baseline_schema_rls.py` (creates current tables + RLS + `retail_app` + `retail_bi` grants).
  - `0002_composite_tenant_keys.py` (migrates `dim_retailer` / `dim_source_system` to composite `(tenant_id, ...)` keys, adds `silver_quarantine.net_amt_raw`, renames `drift_summary`→`drift_json` compatibility view/column).
  - `0003_persistent_staging_and_revocation.py` (adds `meta_staged_uploads`, `meta_revoked_tokens`, `REVOKE UPDATE, DELETE` on `meta_quarantine_actions`).
- Replace `PRAGMA` ad-hoc migrations for Postgres; keep lightweight init strictly for ephemeral DuckDB tests.

### 2.6 Backup & Restore Strategy
- Automated `pg_dump --format=custom --schema=retail_gold retail_dw > backup.dump` + verified `pg_restore` script (`scripts/backup_restore_check.py`).
- Quarterly/CI restore smoke test verifies restored row counts and `kpi_summary` totals match pre-backup values to `±0.0001`.

### 2.7 DuckDB vs PostgreSQL Semantic Compatibility Risks
| Risk | Mitigation |
| :--- | :--- |
| `DOUBLE` vs `NUMERIC(18,4)` rounding | Quantize amounts with `Decimal` / `ROUND(..., 4)` in reconciliation (`±0.01` tolerance unchanged). |
| `md5` vs `sha256[:24]` hash mismatch | Standardize both adapters on Python `_stable_id` (`sha256[:24]`) — zero SQL-side hash drift. |
| `dim_date` FK missing date on upload | Upsert missing `dim_date` rows (`ON CONFLICT (date_sk) DO NOTHING`) inside the ingestion transaction. |
| Pooled connection tenant leak | Always use `set_config('app.current_tenant_id', %s, true)` (transaction-local) inside `with conn:`. |
| Superset reading stale/unfiltered rows | Keep `retail_bi` read-only with forced RLS; require tenant context in embedded session hooks. |

---

## Step 3 — Small, Independently Testable Implementation Tasks

| # | Task | Files Changed | DB Changes | Backward Compat & Rollback | Tests & Acceptance Criteria |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A1** | Define `WarehouseRepository` protocol & decouple `kpis.py`/`qa_engine.py` from `wh.conn` | `src/warehouse/repository.py`, `src/analytics/kpis.py`, `src/analytics/qa_engine.py` | None | Zero schema break; rollback = revert commit | All existing unit tests pass without accessing `wh.conn` from `analytics/` |
| **A2** | Add Alembic migrations `0001`–`0003` (composite keys, `net_amt_raw`, `meta_staged_uploads`, `meta_revoked_tokens`, append-only `meta_quarantine_actions`) | `alembic/`, `src/warehouse/postgres_rls.sql`, `src/warehouse/postgres_bi_role.sql` | Composite PKs/FKs + 2 new tables + `REVOKE UPDATE, DELETE` | `alembic downgrade -1` supported; existing single-tenant rows preserved | Migration upgrade+downgrade test on populated PG 16 |
| **A3** | Implement `PostgresWarehouse` adapter with threaded pool + transaction-local RLS | `src/warehouse/postgres_adapter.py`, `src/warehouse/__init__.py` | Uses `retail_app` non-superuser role | DuckDB stays default for unit tests; factory toggled via `RETAIL_WAREHOUSE_BACKEND` | Parity test suite runs identical ingest/dedup/quarantine/KPI assertions on DuckDB **and** PG 16 |
| **A4** | Persist staged uploads (disk/object storage + `meta_staged_uploads`) & TTL cleanup | `src/api/app.py`, `src/warehouse/staging.py` | Uses `meta_staged_uploads` | API contract (`staging_id`) unchanged | Upload file → restart FastAPI → `approve-and-load` succeeds |
| **A5** | Persist token revocation in `meta_revoked_tokens` | `src/api/auth.py`, `src/api/app.py` | Uses `meta_revoked_tokens` | Token wire format unchanged | Revoke token → restart FastAPI → token still returns `401` |
| **A6** | Replace hardcoded `₹` with `dim_retailer.currency` | `src/analytics/qa_engine.py`, `src/web/app.js` | Reads existing `dim_retailer.currency` | Defaults to `'INR'` | Tenant with `USD` sees `$`/`USD`, tenant with `INR` sees `₹` |
| **A7** | End-to-end PG 16 + dbt + Superset acceptance test + backup/restore check | `tests/test_pg_e2e_unification.py`, `scripts/backup_restore_check.py`, `docker-compose.yml` | Mounts backend service pointing at PG 16 | Keep `--profile bi` optional | Upload via Meridian API → restart API → `dbt build` passes → `retail_gold.kpi_summary` & `retail_bi` read identical totals; backup/restore matches `±0.0001` |

---

## Step 4 — Approval Gate

**STOP.** No source files have been changed.  
Please review this audit and migration plan and confirm:
1. Approve **Tasks A1–A7** in sequence (starting with **A1: `WarehouseRepository` interface**)?
2. Confirm whether `RETAIL_WAREHOUSE_BACKEND` should default to **`postgres`** in Docker/production and **`duckdb`** in local isolated unit tests.
