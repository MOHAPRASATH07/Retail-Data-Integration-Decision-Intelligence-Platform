-- Dedicated least-privilege READ-ONLY role for Apache Superset BI queries.
-- Set password OUTSIDE source control via environment / ALTER ROLE after creation:
--   ALTER ROLE retail_bi WITH PASSWORD '<strong-random-password>';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'retail_bi') THEN
        CREATE ROLE retail_bi LOGIN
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

DO $$
BEGIN
    IF to_regclass('retail_gold.kpi_summary') IS NOT NULL THEN
        EXECUTE 'GRANT SELECT ON retail_gold.kpi_summary TO retail_bi';
    END IF;
    IF to_regclass('retail_gold.fact_sales_daily_mart') IS NOT NULL THEN
        EXECUTE 'GRANT SELECT ON retail_gold.fact_sales_daily_mart TO retail_bi';
    END IF;
END $$;
