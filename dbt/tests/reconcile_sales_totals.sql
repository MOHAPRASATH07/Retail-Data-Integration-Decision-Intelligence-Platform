-- Custom dbt test: fails if any reconciliation run has failed or discrepancy exceeds 0.01
SELECT
    run_id,
    tenant_id,
    upload_id,
    source_net_total,
    warehouse_net_total,
    quarantine_net_total
FROM {{ source('retail_gold', 'meta_reconciliation_runs') }}
WHERE NOT passed
   OR ABS(source_net_total - (warehouse_net_total + quarantine_net_total)) > 0.01
