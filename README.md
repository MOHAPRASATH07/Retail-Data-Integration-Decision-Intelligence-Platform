# Meridian — Retail Data Integration & Decision Intelligence Platform

An uncertainty-aware retail data integration and analytics platform that transforms unfamiliar business files into validated, traceable retail data, with human-approved mappings, auditable Data Health governance, and independently reconciled business metrics.

## Primary Research / Engineering Question

> How reliably can a hybrid schema-matching system interpret unfamiliar retail datasets, identify ambiguous business meanings, and preserve downstream KPI correctness compared with rule-based, embedding-based, and offline proxy/LLM-only approaches?

## Locked Scope (PRD v2)

- **Industry Scope:** Scope A — Retail only (supermarkets, grocery, general retail).
- **Validation:** Validation B — Public datasets (`UCI Online Retail`, `FreshRetailNet-50K`) + *conditional* local retailer files (none supplied yet; zero fabricated pilot claims).

## Architecture

```text
Meridian Web UI (src/web/)  ──►  FastAPI (src/api/) [HMAC Bearer + RBAC]
                                     │
         ┌───────────────────────────┼───────────────────────────┐
         ▼                           ▼                           ▼
  Profiler & Hybrid           Warehouse Engine            Analytics & Q&A
  Schema Matcher              (DuckDB + PG 16 RLS)        (Governed KPIs)
                                     │
                                     ▼
                         dbt Gold Layer (retail_gold)
                                     │
                                     ▼
                    Apache Superset BI (optional --profile bi)
```

## Implementation & Verification Status (Honest Separation)

| Component | Verification Status |
| :--- | :--- |
| **Profiler & Public Datasets** | Executed on `UCI Online Retail` (`541,909` rows) and `FreshRetailNet-50K` (`4.5M` train / `350K` eval rows) — see [docs/audits/](docs/audits/). |
| **Schema Matching Benchmark** | Executed on **8 dev vs. 8 unseen held-out schema families (`62` test columns)**. `llm_offline_proxy` is an offline heuristic proxy (not a live LLM API). Auto-approval remains disabled. See [docs/benchmark_report.md](docs/benchmark_report.md). |
| **Warehouse & Data Health** | Cross-export record-level deduplication, preserved & flagged identical receipt lines, validated inventory snapshot ingestion (UOM/timing/location grain), atomic rollback, independent `±0.01` reconciliation, and append-only Data Health actions (`Review`, `Ignore with reason`, `Resolve`). |
| **PostgreSQL 16 RLS** | Verified live on `postgres:16-alpine` (`127.0.0.1:5433`, restricted `retail_app` `NOSUPERUSER NOBYPASSRLS` role, `1 passed in 0.58s`). See [docs/postgres_rls_verification.md](docs/postgres_rls_verification.md). |
| **dbt Core** | Verified live on PostgreSQL 16 (`dbt build`: `PASS=15 WARN=0 ERROR=0 SKIP=0 TOTAL=15`). See [docs/dbt_build_verification.md](docs/dbt_build_verification.md). |
| **BI Layer (Apache Superset)** | Optional open-source BI service configured in `docker-compose.yml` (`--profile bi`, port `8088`) with governed `retail_gold` SQL queries in [superset/README.md](superset/README.md). |
| **Stockout-Aware Forecasting** | Fixed-origin evaluation on simulated 90-day panel and real `FreshRetailNet-50K` 250 store-SKU sample (experimental evidence, not real retailer savings). |
| **FastAPI & Meridian Web App** | Token-authenticated backend serving the 8-screen **Meridian** web interface (`src/web/`). Legacy Streamlit UI removed. |

## Test Requirements (External Services & Datasets)

- Core unit, API, adversarial inventory, semantic guard, Data Health, and cross-export tests run standalone via `pytest -v`.
- `tests/test_postgres_rls.py` requires live PostgreSQL 16 (`PGHOST`/`PGPORT`, default `127.0.0.1:5433`). It **skips** if unreachable; GitHub Actions CI runs it against a `postgres:16-alpine` service container.
- `tests/test_uci_end_to_end.py` and `tests/test_freshretailnet_real.py` require public datasets under `data/raw/`.

## Live Demo, Screenshots & Outcomes

See **[docs/DEMO_WALKTHROUGH.md](docs/DEMO_WALKTHROUGH.md)** for the full Problem → Solution → Screen-by-Screen walkthrough, **10 live screenshots**, verified outcomes, and the recorded demo video (**[`docs/media/meridian_demo.webm`](docs/media/meridian_demo.webm)**).

## Quick Start

```powershell
# Install package & dev tools
pip install -e ".[dev]"

# Run test suite
pytest -v

# Start PostgreSQL 16 (add --profile bi for Apache Superset on :8088)
docker compose up -d

# Run Meridian Web + API on http://127.0.0.1:8000
python -m uvicorn src.api.app:app --host 127.0.0.1 --port 8000
```

## Important Safety Note

Never commit private retailer data or `.env` files. Place permitted, anonymised sample exports **only** in `data/local_sample/` (excluded in `.gitignore`).
