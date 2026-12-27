# Meridian — Demo Walkthrough, Screenshots & Outcomes

> **Live Demo Video:** [`docs/media/meridian_demo.webm`](media/meridian_demo.webm) (1280×800, ~33s full end-to-end walkthrough recorded against the live FastAPI + DuckDB backend)

---

## 1. The Business Problem

Retailers and consumer-goods teams receive sales and stock exports in incompatible formats:
- Different column names (`bill_no` vs `receipt_no`, `item_code` vs `product_ref`, `qty` vs `units_sold`).
- Hidden **semantic traps** (`discount_pct` represented as `10` vs `0.10`, `stock_hour6_22_cnt` representing *out-of-stock hours* instead of *stock on hand*).
- Bad rows (missing SKUs, unparseable dates, negative stock) and repeated exports that inflate sales totals when loaded naively.
- Dashboards that silently display misleading numbers (`0%` stockout rate when no inventory file exists, or invented profit margins when cost data is missing).

## 2. The Solution — Meridian

**Meridian** is an uncertainty-aware retail data integration and decision intelligence platform:
1. **Profiles** unfamiliar CSV/Excel exports automatically (types, sample values, arithmetic checks, grain hints, drift detection).
2. **Proposes schema mappings** with a hybrid matcher (rules + embeddings + offline proxy + semantic ambiguity guards) — defaulting dangerous columns like `stock_hour6_22_cnt` to **`Skip`** until a human explicitly approves.
3. **Validates & reconciles** every upload atomically (`Bronze → Silver → Gold`), quarantining bad rows into **Data Health** with auditable **Review / Ignore / Resolve** actions while preserving exact source-to-warehouse totals (`±0.01`).
4. **Serves governed analytics & Q&A** — every KPI uses explicit tax/unit/return policies, refuses unsupported questions honestly, and pairs with an optional read-only **Apache Superset** BI layer (`--profile bi`) backed by **PostgreSQL 16 RLS** and **dbt Core**.

---

## 3. Screen-by-Screen Working Walkthrough

### Screen 1 — Overview (Business Home)
Displays verified KPIs (`Net Sales`, `Units Sold`, `Avg Price`, `In Stock`), daily sales trend, and a 4-step workflow guide. Developer diagnostics stay tucked inside a collapsed **System Checks** drawer so business users see only retail performance.

![Overview](screenshots/01_overview.png)

### Screen 2 — Upload Files (Data Profiling & Drift Detection)
Supports **Receipts**, **Daily Summary**, and **Inventory Snapshot** uploads (CSV/XLSX/XLS). Automatically profiles row/column counts, detects schema drift, and flags columns needing human confirmation.

![Upload Files](screenshots/02_upload_profiled.png)

### Screen 3 — Match Columns (Semantic Guardrails & Human Approval)
Shows real sample values under every source column and translates ambiguous flags into plain English (`Ratio or ₹?`, `Stockout count, not stock on hand`). High-risk stockout-hour columns (`stock_hour6_22_cnt`) default safely to **`Skip`**.

![Match Columns](screenshots/03_match_columns.png)

### Screen 4 — Reconciled Load & Preserved Identical-Line Warning
After selecting **Ex-Tax** and clicking **Approve & Load**, Meridian writes atomically, verifies totals directly against persisted DB rows, and flags identical within-invoice lines for review rather than silently dropping legitimate repeats.

![Reconciled Load](screenshots/04_reconciled_load.png)

### Screen 5 — Data Health (Quarantine & Action Audit Log)
Flagged rows (bad dates, missing SKUs, missing/negative stock) remain excluded from totals until resolved. Every **Review**, **Ignore with reason**, and **Resolve** decision is logged in the append-only **Action Audit Log**.

![Data Health](screenshots/05_data_health.png)

### Screen 6 — Sales & Products
Verified daily sales chart and product-level breakdown (`Sold`, `Returned`, `Net Qty`, `Sales`, `Avg Price`, and revenue share).

![Sales and Products](screenshots/06_sales_products.png)

### Screen 7 — History & Audits (Security & Evidence Freshness)
Displays real, dynamically parsed verification evidence with timestamps and honest freshness badges (`Current`, `Previous`, `Stale`, `Missing`).

![History Security](screenshots/07_history_security.png)

### Screen 8 — Stock & Forecast
Shows observed **FreshRetailNet-50K** forecasting metrics, a reorder calculator that explicitly refuses when required inputs (`On Hand`, `Lead Days`) are missing, and inventory cost-sensitivity scenarios.

![Stock and Forecast](screenshots/08_stock_forecast.png)

### Screen 9 — Ask Data (Governed Q&A & Honest Refusals)
- **`"Which product sold the most?"`** → Returns **both** the revenue leader (`Filter Coffee 500g`) and the units-sold leader (`Whole Milk 1L`) with tax mode and unit context.
- **`"What is our profit margin?"`** → Refuses honestly because purchase cost / COGS is absent.

![Ask Data](screenshots/09_ask_data.png)

### Final Overview (With System Checks Expanded)
Updated KPIs after the upload, alongside the collapsed-by-default **System Checks (Developer Diagnostics)** strip.

![Overview Final](screenshots/10_overview_final.png)

---

## 4. Verified Engineering Outcomes

| Area | Verified Result |
| :--- | :--- |
| **GitHub Actions CI (`f1068d8`)** | **Green (`success`)** — `ruff check` (0 errors), `pytest -v`, live `postgres:16-alpine` RLS, and `retail_bi` read-only BI security tests |
| **Live Playwright Walkthrough** | **10/10 screens captured**, `3.6 MB` `.webm` video recorded, **0 HTTP 4xx/5xx API errors** |
| **Schema Matching (8v8 synthetic)** | Hybrid matcher with semantic guards & auto-approval kept disabled pending larger real-world calibration |
| **Data Health & Cross-Export Dedup** | Reordered exports & extra timestamps deduplicated; identical within-invoice lines preserved & flagged; viewer role blocked (`403`); cross-tenant probes return `404` |
| **dbt Core + PostgreSQL 16** | `dbt build` `PASS=15 WARN=0 ERROR=0`; forced RLS verified with `retail_app` and read-only `retail_bi` roles |

---

## 5. Where & Why to Use Meridian

- **Where:** Independent supermarkets, multi-store retail chains, CPG/distributor analytics teams, and consulting engagements consolidating inconsistent POS, billing, and stock exports.
- **Why:**
  - **Prevents silent metric corruption** from ambiguous totals, tax modes, unit mismatches, and stockout-hour columns misread as stock on hand.
  - **Prevents double-counting** across re-exports while preserving legitimate repeated lines.
  - **Replaces ad-hoc Excel glue** with traceable lineage, append-only Data Health governance, tenant-isolated PostgreSQL RLS, governed Q&A, and optional open-source **Apache Superset** BI (`docker compose --profile bi up -d`).
  - **Honest about uncertainty:** refuses unsupported questions (e.g., profit margin without cost data, stockout rate without inventory snapshots) rather than fabricating numbers.
