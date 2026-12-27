# Governed Retail KPI Dictionary (v1 — PRD v2)

Single source of truth for **SQL / dbt Core**, **FastAPI semantic endpoints**, **Screen 8 parameterized Q&A**, and **Power BI DAX**.

> **Core rule:** A mathematically valid formula on an undefined business meaning still produces a wrong KPI. Every KPI below must pass its guardrail before being marked `VERIFIED`.

---

## 1. Gross Sales (`gross_sales_amt`)

- **Definition:** Monetary value of sold items before returns and specified deductions.
- **Required source metadata:** `currency`, `tax_mode` (`inclusive` | `exclusive` | `unknown`), `discount_treatment` (`pre_discount` | `post_discount` | `unknown`).
- **Aggregation rule:** `SUM(gross_sales_amt)` over compatible `currency` and `tax_mode` only.
- **Block condition:** Do **not** sum rows with mixed `currency` or mixed `tax_mode` without explicit conversion/normalization. Always label whether reported Gross Sales includes or excludes tax.

## 2. Net Sales (`net_sales_amt`)

- **Definition:** Gross sales minus returns/cancellations and defined discounts/deductions, excluding pass-through tax when standardized to net revenue.
- **Aggregation rule:** `SUM(net_sales_amt)`.
- **Block condition:** **BLOCK** calculation if `tax_mode = 'unknown'` or return policy is unconfirmed. Must reconcile to source control total (within rounding tolerance `±0.01`).

## 3. Units Sold (`net_units`)

- **Separate raw columns:** `units_sold` (gross positive quantity sold) and `units_returned` (positive quantity returned).
- **Formula:** `net_units = units_sold - units_returned`.
- **Aggregation rule:** `SUM(units_sold)`, `SUM(units_returned)`, `SUM(net_units)` **only within compatible `unit_of_measure`** (`pcs`, `kg`, `l`, etc.) or after applying an explicit, verified conversion factor.
- **Block condition:** **BLOCK** summing mixed incompatible units (e.g., `pcs` + `kg`).

## 4. Average Selling Price (`asp`)

- **Formula (ratio of sums):**
  $$\text{ASP} = \frac{\sum \text{net\_sales\_amt}}{\sum \text{net\_units}}$$
- **Eligible units:** Under `deduct_returns` policy, `net_units = units_sold - units_returned`, matching the net sales numerator.
- **Forbidden:** **Never** compute `AVG(daily_asp)` or `SUM(asp)`.
- **Zero/negative guard:** Return `NULL` / `N/A` if `net_units <= 0`.

## 5. Stock Availability & Stockout Rate

- **Stockout Rate formula:**
  $$\text{Stockout Rate} = \frac{\text{Observed stockout intervals}}{\text{Total observed compatible intervals}}$$
- **Stock Availability formula:** `1 - Stockout Rate`.
- **Compatibility guard:** Never mix `opening`, `closing`, and `intraday` snapshots or `store` and `warehouse` observations in the same denominator.
- **Granularity guard:** Compute `stockout_hours` **only** when `time_granularity = 'hourly'`.
- **Missing-data rule:** If no inventory/stockout feed is loaded, display **`N/A` ("Inventory data unavailable")** — **never** `0%`.

## 6. Days of Cover (`days_of_cover`)

- **Formula:** `current_stock_on_hand / avg_daily_forecast_demand`
- **Block condition:** Refuse if `stock_on_hand` is missing/stale, `location_level` is ambiguous, or a valid chronological forecast is unavailable.

## 7. Reorder Point (Phase 5 — Constrained Decision)

- **Formula:** `expected_lead_time_demand + safety_stock`
- **Required inputs:** Current stock on hand, supplier `lead_time_days`, `inbound_qty` + `inbound_status`, and explicit safety-stock policy.
- **Refusal message:** `"Cannot compute reliable reorder quantity — missing: <fields>."`

---

## Reconciliation Sign-Off Checklist (Per Upload / Source)

| Check | Assertion | On Failure |
| :--- | :--- | :--- |
| Row count | `bronze_rows = silver_valid_rows + silver_quarantine_rows` | Fail pipeline |
| Monetary control total | `ABS(source_total - (silver_valid_total + quarantine_total)) <= 0.01` | Flag `RECONCILIATION_FAILED` |
| Grain uniqueness | No duplicate PK in `fact_sales_txn` or `fact_sales_daily` | Fail dbt test |
| Cross-layer KPI match | Power BI DAX KPI == Gold SQL KPI | Mark report `UNRELIABLE` |
