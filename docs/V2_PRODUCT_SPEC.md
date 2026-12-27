# Meridian V2 — Product Specification

**Aesthetic & Positioning:** Enterprise Editorial + Precision Analytics for multi-tenant retail data onboarding, quality governance, and verified decision intelligence.

## Information Architecture (9-Screen Target Nav)

| # | Screen | V1 Source | Primary Purpose | Key API Endpoints |
|---|--------|-----------|-----------------|-------------------|
| 1 | **Overview** | `overview` | Executive KPIs, trust/freshness status, daily trend, quick jumps into blocked actions. | `GET /analytics/kpis`, `GET /benchmarks/test-evidence` |
| 2 | **Data Sources** | `upload` + `mappings` | Register stores/sources, upload CSV/XLSX, review schema drift, confirm semantic column matches with explicit drift override gating. | `POST /sources/register`, `POST /ingest/profile-and-propose`, `POST /ingest/approve-and-load`, `GET /canonical-fields` |
| 3 | **Data Quality** | `health` | Inspect quarantined/flagged rows, filter by rule/upload/status, export full audit CSV, take Review / Ignore / Resolve decisions. | `GET /data-health/quarantine`, `POST /data-health/quarantine/{id}/action` |
| 4 | **Analytics** | `sales` | Deep-dive daily sales, returns, unit economics, product performance with retailer/date filters and share bars. | `GET /analytics/kpis` (`retailer_id` filter) |
| 5 | **Inventory** | `stock` | Stockout-aware forecasting benchmarks (FreshRetailNet-50K), cost sensitivity scenarios, and refusal-safe replenishment calculator (including `moq` and `shelf_life_days`). | `GET /benchmarks/summary`, `POST /forecasting/replenish` |
| 6 | **Ask Meridian** | `ask` | Governed natural-language Q&A backed strictly by approved metrics; transparently refuses unsupported questions (`Needs Data`). | `POST /analytics/qa` |
| 7 | **Action Centre** | *(new)* | Unified human-in-the-loop queue consolidating pending column mappings, unconfirmed schema drift, identical-line receipt reviews, and unresolved quarantine items. | `GET /data-health/quarantine`, staged upload queue |
| 8 | **Activity & Audit** | `history` + `health-actions-tbody` | End-to-end column lineage, quarantine decision log, schema-matching accuracy benchmarks, and live verification evidence (pytest, Postgres RLS, dbt). | `GET /analytics/lineage`, `GET /data-health/quarantine/actions`, `GET /benchmarks/summary`, `GET /benchmarks/test-evidence` |
| 9 | **Settings** | *(new, replaces `#auth-dialog`)* | Workspace/tenant switcher, role display, default store/source, currency & tax-mode defaults, and read-only session diagnostics. | `POST /auth/token`, `GET /health` |

## Migration Strategy
- **Phase 1–2 (current):** Stabilize existing vanilla SPA (`src/web/`) for correctness, role gating, drift confirmation, and accessibility.
- **Phase 3 (V2 shell):** Build the 9-screen React + TypeScript (Vite) frontend in a dedicated `web-v2/` directory using a typed REST client derived from FastAPI OpenAPI, Radix/ARIA primitives, and interactive charting. Cut over `/` only after feature parity and Playwright checks pass.

## Role Permissions
- **Admin / Editor (`admin`, `analyst`):** Full read/write access across Data Sources, Data Quality actions, and Action Centre approvals.
- **Viewer (`viewer`):** Read-only across all 9 screens; mutating controls (`Upload`, `Try Sample CSV`, `Approve & Load`, `Review/Ignore/Resolve`) are visibly disabled with explanatory tooltips.
