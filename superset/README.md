# Apache Superset Analyst Workspace (Optional Open-Source BI)

Meridian keeps **Meridian Web (`src/web/`)** as the primary business interface for onboarding, column matching, Data Health governance, KPIs, and governed Q&A. **Apache Superset** (`--profile bi`) provides an optional open-source (Apache 2.0) analyst BI layer reading directly from the governed PostgreSQL `retail_gold` schema — zero duplicated KPI definitions.

## Start Superset Alongside PostgreSQL 16

```powershell
# Set a strong secret before production use
$env:SUPERSET_SECRET_KEY = "replace-with-long-random-secret"
$env:SUPERSET_ADMIN_PASSWORD = "replace-with-strong-password"

docker compose --profile bi up -d
```

Open **http://127.0.0.1:8088** and sign in with your configured admin credentials.

## Connect to Governed `retail_gold`

Add a PostgreSQL database connection in **Settings → Database Connections → + Database** using the dedicated **read-only `retail_bi` role** (apply `src/warehouse/postgres_bi_role.sql` first):

```text
postgresql+psycopg2://retail_bi:retail_bi_pass@postgres:5432/retail_dw
```

> **Security note:** `retail_bi` has `NOSUPERUSER NOBYPASSRLS`, zero write permissions, and no `SELECT` access to `silver_quarantine`, `meta_uploads`, or `meta_transformation_lineage`. Set `app.current_tenant_id` in your RLS session hook for multi-tenant embedded dashboards.

## Governed Dashboard SQL Queries (Match `retail_gold.kpi_summary`)

1. **Executive Overview (`kpi_summary`)**
   ```sql
   SELECT tenant_id, retailer_id, source_grain, unit_of_measure, tax_mode,
          gross_units_sold, units_returned, net_units, net_sales_amt, avg_selling_price
   FROM retail_gold.kpi_summary;
   ```
2. **Product Performance**
   ```sql
   SELECT p.canonical_sku, COALESCE(p.product_name, p.canonical_sku) AS product_name,
          SUM(s.units_sold) AS gross_units, SUM(s.units_returned) AS returned_units,
          SUM(s.units_sold - s.units_returned) AS net_units,
          SUM(s.net_sales_amt) AS net_sales,
          SUM(s.net_sales_amt) / NULLIF(SUM(s.units_sold - s.units_returned), 0) AS asp
   FROM retail_gold.fact_sales_daily_mart s
   JOIN retail_gold.dim_product p ON s.product_sk = p.product_sk AND s.tenant_id = p.tenant_id
   GROUP BY 1, 2
   ORDER BY net_sales DESC;
   ```
3. **Inventory & Stockouts**
   ```sql
   SELECT reporting_date, location_level, snapshot_timing,
          COUNT(*) AS observations,
          SUM(CASE WHEN is_stockout THEN 1 ELSE 0 END) AS stockout_obs,
          ROUND(100.0 * SUM(CASE WHEN is_stockout THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0), 2) AS stockout_rate_pct
   FROM retail_gold.fact_inventory_obs
   GROUP BY 1, 2, 3
   ORDER BY reporting_date DESC;
   ```
4. **Data Reliability & Reconciliation**
   ```sql
   SELECT upload_id, bronze_rows, silver_valid_rows, quarantined_rows,
          source_net_total, warehouse_net_total, quarantine_net_total, passed, checked_at
   FROM retail_gold.meta_reconciliation_runs
   ORDER BY checked_at DESC;
   ```
