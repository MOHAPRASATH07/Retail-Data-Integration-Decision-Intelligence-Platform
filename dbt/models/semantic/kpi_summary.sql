-- Governed Semantic KPI View (matches docs/kpi_dictionary.md & src/analytics/kpis.py)
-- Explicitly groups by source_grain to prevent silent double-counting across transaction-derived and summary feeds.
SELECT
    f.tenant_id,
    f.retailer_id,
    f.source_grain,
    f.unit_of_measure,
    f.tax_mode,
    SUM(f.units_sold) AS gross_units_sold,
    SUM(f.units_returned) AS units_returned,
    SUM(f.units_sold - f.units_returned) AS net_units,
    SUM(f.net_sales_amt) AS net_sales_amt,
    CASE
        WHEN SUM(f.units_sold - f.units_returned) > 0
        THEN SUM(f.net_sales_amt) / SUM(f.units_sold - f.units_returned)
        ELSE NULL
    END AS avg_selling_price
FROM {{ source('retail_gold', 'fact_sales_daily') }} f
GROUP BY 1, 2, 3, 4, 5
