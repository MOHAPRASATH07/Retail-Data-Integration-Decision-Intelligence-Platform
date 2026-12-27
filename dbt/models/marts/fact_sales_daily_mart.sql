-- Aggregated daily sales mart built strictly from validated Gold fact tables
SELECT
    md5(tenant_id || '|' || source_id || '|' || store_sk || '|' || product_sk || '|' || CAST(date_sk AS TEXT)) AS daily_sk,
    tenant_id,
    retailer_id,
    source_id,
    store_sk,
    product_sk,
    date_sk,
    SUM(units_sold) AS units_sold,
    SUM(units_returned) AS units_returned,
    SUM(units_sold - units_returned) AS net_units,
    SUM(net_sales_amt) AS net_sales_amt,
    MIN(unit_of_measure) AS unit_of_measure,
    MIN(tax_mode) AS tax_mode
FROM {{ source('retail_gold', 'fact_sales_txn') }}
GROUP BY 1, 2, 3, 4, 5, 6, 7
