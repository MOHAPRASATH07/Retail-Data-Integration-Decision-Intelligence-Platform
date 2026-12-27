# Meridian — Retail Data Integration & Decision Intelligence Platform

An uncertainty-aware retail data integration and analytics platform that transforms unfamiliar business files into validated, traceable retail data, with human-approved mappings and independently reconciled business metrics.

## Primary Research / Engineering Question

> How reliably can a hybrid schema-matching system interpret unfamiliar retail datasets, identify ambiguous business meanings, and preserve downstream KPI correctness compared with rule-based, embedding-based, and offline proxy/LLM-only approaches?

## Locked Scope (PRD v2)

- **Industry Scope:** Scope A — Retail only (supermarkets, grocery, general retail).
- **Validation:** Validation B — Public datasets (`UCI Online Retail`, `FreshRetailNet-50K`) + *conditional* local retailer files (none supplied yet; zero fabricated pilot claims).

## Implementation & Verification Status (Honest Separation)

| Component | Current Verification Level |
| :--- | :--- |
| **Profiler & Public Datasets** | Executed on `UCI Online Retail` (`541,909` rows) and `FreshRetailNet-50K` (`4.5M` train / `350K` eval rows) |
| **Schema Matching Benchmark** | Executed on **8 dev vs. 8 unseen held-out schema families (`62` test columns)**. `llm_offline_proxy` is an offline heuristic proxy (not a live LLM API call). Auto-approval remains disabled pending larger calibration samples. See `docs/benchmark_report.md`. |
| **Local Warehouse (DuckDB)** | Tested via Pytest (2-level idempotency, order-independent `line_fingerprint#occ`, inventory snapshot ingestion with UOM/timing/location grain, atomic rollback, `±0.01` independent DB reconciliation, tenant scoping). |
| **PostgreSQL 16 RLS** | Verified live on `postgres:16-alpine` (`docker-compose.yml`, host port `5433`, restricted `retail_app` `NOSUPERUSER NOBYPASSRLS` role). See `docs/postgres_rls_verification.md`. |
| **dbt Core** | Verified live on PostgreSQL 16 (`dbt-postgres 1.11.0`: `dbt build` `PASS=15 WARN=0 ERROR=0`). See `docs/dbt_build_verification.md`. |
| **Power BI Semantic Model** | DAX & Power Query M specifications authored (`powerbi/`). Power BI Desktop is installed on Windows; manual `.pbix` build and SQL parity validation remain pending. |
| **Stockout-Aware Forecasting** | Evaluated fixed-origin on both simulated 90-day panel and real `FreshRetailNet-50K` 250 store-SKU sample (experimental evidence, not real retailer pilot savings). |
| **FastAPI & Meridian Web App** | Token-authenticated FastAPI backend (`src/api/`) serving the 8-screen **Meridian** web interface (`src/web/`). Legacy Streamlit UI (`src/ui/`) retained. |

## Test Requirements (External Services & Datasets)

- Core unit, API, adversarial inventory, semantic guard, and simulated forecasting tests run standalone via `pytest -v`.
- `tests/test_postgres_rls.py` requires a live PostgreSQL 16 instance (`PGHOST`/`PGPORT`, default `127.0.0.1:5433`). It **skips** if PostgreSQL is unreachable; CI runs it against a `postgres:16-alpine` service container.
- `tests/test_uci_end_to_end.py` and `tests/test_freshretailnet_real.py` require the public datasets under `data/raw/`.

## Run & Test Locally

```powershell
# Run full test suite
pytest -v

# Start PostgreSQL 16 for live RLS & dbt checks
docker compose up -d

# Run FastAPI + Meridian web app
python -m uvicorn src.api.app:app --host 127.0.0.1 --port 8000
```

## Important Safety Note

Never commit private retailer data. Drop permitted, anonymised sample exports **only** into `data/local_sample/`, which is excluded in `.gitignore`.
