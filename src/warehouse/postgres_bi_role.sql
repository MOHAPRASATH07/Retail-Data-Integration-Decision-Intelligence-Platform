-- Dedicated least-privilege READ-ONLY role for Apache Superset BI queries.
-- Enforces PostgreSQL RLS (NOSUPERUSER NOBYPASSRLS), blocks all writes,
-- and restricts SELECT strictly to governed retail_gold analytics tables/views.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'retail_bi') THEN
        CREATE ROLE retail_bi LOGIN PASSWORD 'retail_bi_pass'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END $$;

REVOKE ALL ON SCHEMA retail_gold FROM retail_bi;
REVOKE ALL ON ALL TABLES IN SCHEMA retail_gold FROM retail_bi;

GRANT USAGE ON SCHEMA retail_gold TO retail_bi;
GRANT SELECT ON
    retail_gold.fact_sales_daily,
    retail_gold.fact_inventory_obs,
    retail_gold.dim_product,
    retail_gold.dim_store,
    retail_gold.dim_date,
    retail_gold.meta_reconciliation_runs
TO retail_bi;

-- Grant SELECT on dbt-built marts/views if they exist
DO $$
BEGIN
    IF to_regclass('retail_gold.kpi_summary') IS NOT NULL THEN
        EXECUTE 'GRANT SELECT ON retail_gold.kpi_summary TO retail_bi';
    END IF;
    IF to_regclass('retail_gold.fact_sales_daily_mart') IS NOT NULL THEN
        EXECUTE 'GRANT SELECT ON retail_gold.fact_sales_daily_mart TO retail_bi';
    END IF;
END $$;
