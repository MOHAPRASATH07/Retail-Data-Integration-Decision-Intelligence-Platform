-- PostgreSQL Canonical Retail Warehouse DDL with Row-Level Security (RLS)
-- V2 Authoritative Schema: composite tenant-scoped PKs/FKs, separated sales fact grains,
-- operational inventory metadata, append-only audit log, persistent staging & token revocation.

CREATE SCHEMA IF NOT EXISTS retail_gold;

-- 1. Conformed Dimensions (Composite tenant-scoped keys: zero cross-tenant collisions)
CREATE TABLE IF NOT EXISTS retail_gold.dim_retailer (
    tenant_id             TEXT NOT NULL,
    retailer_id           TEXT NOT NULL,
    retailer_name         TEXT NOT NULL,
    currency              TEXT NOT NULL DEFAULT 'INR',
    default_return_policy TEXT NOT NULL DEFAULT 'deduct_returns',
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, retailer_id)
);

CREATE TABLE IF NOT EXISTS retail_gold.dim_source_system (
    tenant_id                TEXT NOT NULL,
    source_id                TEXT NOT NULL,
    retailer_id              TEXT NOT NULL,
    source_name              TEXT NOT NULL,
    feed_type                TEXT NOT NULL CHECK (feed_type IN ('sales', 'inventory', 'product_master')),
    grain_type               TEXT NOT NULL CHECK (grain_type IN ('transaction', 'daily', 'snapshot', 'inventory')),
    default_tax_mode         TEXT NOT NULL CHECK (default_tax_mode IN ('inclusive', 'exclusive', 'unknown', 'not_applicable')),
    active_schema_version_id TEXT,
    PRIMARY KEY (tenant_id, source_id),
    FOREIGN KEY (tenant_id, retailer_id) REFERENCES retail_gold.dim_retailer(tenant_id, retailer_id)
);

CREATE TABLE IF NOT EXISTS retail_gold.dim_product (
    product_sk      TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    canonical_sku   TEXT NOT NULL,
    product_name    TEXT,
    category        TEXT,
    subcategory     TEXT,
    unit_of_measure TEXT NOT NULL DEFAULT 'pcs',
    shelf_life_days INTEGER,
    lead_time_days  INTEGER,
    UNIQUE (tenant_id, canonical_sku)
);

CREATE TABLE IF NOT EXISTS retail_gold.dim_store (
    store_sk    TEXT PRIMARY KEY,
    tenant_id   TEXT NOT NULL,
    retailer_id TEXT NOT NULL,
    store_code  TEXT NOT NULL,
    store_name  TEXT,
    city        TEXT,
    region      TEXT,
    channel     TEXT,
    UNIQUE (tenant_id, retailer_id, store_code),
    FOREIGN KEY (tenant_id, retailer_id) REFERENCES retail_gold.dim_retailer(tenant_id, retailer_id)
);

CREATE TABLE IF NOT EXISTS retail_gold.dim_date (
    date_sk     INTEGER PRIMARY KEY, -- YYYYMMDD
    full_date   DATE NOT NULL UNIQUE,
    iso_week    INTEGER NOT NULL,
    month_num   INTEGER NOT NULL,
    quarter_num INTEGER NOT NULL,
    year_num    INTEGER NOT NULL,
    is_weekend  BOOLEAN NOT NULL
);

-- 2. Metadata, Bronze, Drift, Quarantine (Append-Only Audit), Staging & Revocation
CREATE TABLE IF NOT EXISTS retail_gold.meta_uploads (
    upload_id         TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    source_id         TEXT NOT NULL,
    file_name         TEXT NOT NULL,
    file_sha256       TEXT NOT NULL,
    schema_version_id TEXT NOT NULL,
    raw_row_count     INTEGER NOT NULL,
    status            TEXT NOT NULL,
    uploaded_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, source_id, file_sha256),
    FOREIGN KEY (tenant_id, source_id) REFERENCES retail_gold.dim_source_system(tenant_id, source_id)
);

CREATE TABLE IF NOT EXISTS retail_gold.meta_schema_versions (
    schema_version_id TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    source_id         TEXT NOT NULL,
    columns_json      JSONB NOT NULL,
    drift_summary     JSONB,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS retail_gold.meta_mapping_decisions (
    mapping_version_id TEXT PRIMARY KEY,
    tenant_id          TEXT NOT NULL,
    source_id          TEXT NOT NULL,
    schema_version_id  TEXT NOT NULL,
    approved_by        TEXT NOT NULL,
    tax_mode           TEXT NOT NULL,
    unit_of_measure    TEXT NOT NULL,
    mappings_json      JSONB NOT NULL,
    approved_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS retail_gold.bronze_raw_files (
    upload_id    TEXT PRIMARY KEY,
    tenant_id    TEXT NOT NULL,
    source_id    TEXT NOT NULL,
    file_name    TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    ingested_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS retail_gold.silver_quarantine (
    quarantine_id  TEXT PRIMARY KEY,
    tenant_id      TEXT NOT NULL,
    upload_id      TEXT NOT NULL,
    row_number     INTEGER NOT NULL,
    rule_id        TEXT NOT NULL,
    reason         TEXT NOT NULL,
    net_amt_raw    NUMERIC(18, 4) NOT NULL DEFAULT 0,
    raw_payload    JSONB NOT NULL,
    quarantined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    review_status  TEXT NOT NULL DEFAULT 'quarantined'
);

CREATE TABLE IF NOT EXISTS retail_gold.meta_quarantine_actions (
    action_id        TEXT PRIMARY KEY,
    tenant_id        TEXT NOT NULL,
    quarantine_id    TEXT NOT NULL REFERENCES retail_gold.silver_quarantine(quarantine_id),
    upload_id        TEXT NOT NULL,
    original_rule_id TEXT NOT NULL,
    original_reason  TEXT NOT NULL,
    decision         TEXT NOT NULL,
    reason           TEXT NOT NULL,
    decided_by       TEXT NOT NULL,
    previous_status  TEXT NOT NULL,
    resulting_status TEXT NOT NULL,
    decided_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS retail_gold.meta_reconciliation_runs (
    run_id               TEXT PRIMARY KEY,
    tenant_id            TEXT NOT NULL,
    upload_id            TEXT NOT NULL,
    bronze_rows          INTEGER NOT NULL,
    silver_valid_rows    INTEGER NOT NULL,
    quarantined_rows     INTEGER NOT NULL,
    source_net_total     NUMERIC(18, 4) NOT NULL,
    warehouse_net_total  NUMERIC(18, 4) NOT NULL,
    quarantine_net_total NUMERIC(18, 4) NOT NULL,
    passed               BOOLEAN NOT NULL,
    checked_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS retail_gold.meta_transformation_lineage (
    lineage_id         TEXT PRIMARY KEY,
    tenant_id          TEXT NOT NULL,
    upload_id          TEXT NOT NULL,
    mapping_version_id TEXT NOT NULL,
    source_column      TEXT NOT NULL,
    target_table       TEXT NOT NULL,
    target_column      TEXT NOT NULL,
    metric_name        TEXT,
    transformation_sql TEXT NOT NULL,
    recorded_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS retail_gold.meta_staged_uploads (
    staging_id        TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    source_id         TEXT NOT NULL,
    file_name         TEXT NOT NULL,
    file_sha256       TEXT NOT NULL,
    schema_version_id TEXT NOT NULL,
    storage_uri       TEXT NOT NULL,
    expires_at        TIMESTAMPTZ NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS retail_gold.meta_revoked_tokens (
    jti        TEXT PRIMARY KEY,
    tenant_id  TEXT,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Separated Sales Fact Grains (Never Mix Silently)
CREATE TABLE IF NOT EXISTS retail_gold.fact_sales_txn (
    sale_sk            TEXT PRIMARY KEY,
    tenant_id          TEXT NOT NULL,
    retailer_id        TEXT NOT NULL,
    source_id          TEXT NOT NULL,
    source_txn_id      TEXT NOT NULL,
    line_fingerprint   TEXT NOT NULL,
    store_sk           TEXT NOT NULL REFERENCES retail_gold.dim_store(store_sk),
    product_sk         TEXT NOT NULL REFERENCES retail_gold.dim_product(product_sk),
    date_sk            INTEGER NOT NULL REFERENCES retail_gold.dim_date(date_sk),
    units_sold         NUMERIC(18, 4) NOT NULL,
    units_returned     NUMERIC(18, 4) NOT NULL DEFAULT 0,
    gross_sales_amt    NUMERIC(18, 4),
    discount_amt       NUMERIC(18, 4) NOT NULL DEFAULT 0,
    tax_amt            NUMERIC(18, 4) NOT NULL DEFAULT 0,
    tax_mode           TEXT NOT NULL CHECK (tax_mode IN ('inclusive', 'exclusive')),
    net_sales_amt      NUMERIC(18, 4) NOT NULL,
    unit_of_measure    TEXT NOT NULL,
    upload_id          TEXT NOT NULL,
    mapping_version_id TEXT NOT NULL,
    UNIQUE (tenant_id, source_id, source_txn_id, line_fingerprint)
);

CREATE TABLE IF NOT EXISTS retail_gold.fact_sales_daily (
    daily_sk           TEXT PRIMARY KEY,
    tenant_id          TEXT NOT NULL,
    retailer_id        TEXT NOT NULL,
    source_id          TEXT NOT NULL,
    store_sk           TEXT NOT NULL REFERENCES retail_gold.dim_store(store_sk),
    product_sk         TEXT NOT NULL REFERENCES retail_gold.dim_product(product_sk),
    date_sk            INTEGER NOT NULL REFERENCES retail_gold.dim_date(date_sk),
    units_sold         NUMERIC(18, 4) NOT NULL,
    units_returned     NUMERIC(18, 4) NOT NULL DEFAULT 0,
    net_sales_amt      NUMERIC(18, 4) NOT NULL,
    unit_of_measure    TEXT NOT NULL,
    tax_mode           TEXT NOT NULL CHECK (tax_mode IN ('inclusive', 'exclusive')),
    source_grain       TEXT NOT NULL CHECK (source_grain IN ('aggregated_from_txn', 'daily_summary')),
    upload_id          TEXT NOT NULL,
    UNIQUE (tenant_id, source_id, store_sk, product_sk, date_sk)
);

-- 4. Operational Inventory Observations
CREATE TABLE IF NOT EXISTS retail_gold.fact_inventory_obs (
    inv_sk           TEXT PRIMARY KEY,
    tenant_id        TEXT NOT NULL,
    retailer_id      TEXT NOT NULL,
    source_id        TEXT NOT NULL,
    store_sk         TEXT NOT NULL REFERENCES retail_gold.dim_store(store_sk),
    product_sk       TEXT NOT NULL REFERENCES retail_gold.dim_product(product_sk),
    snapshot_ts      TIMESTAMPTZ NOT NULL,
    reporting_date   DATE NOT NULL,
    snapshot_timing  TEXT NOT NULL CHECK (snapshot_timing IN ('opening', 'closing', 'intraday')),
    location_level   TEXT NOT NULL CHECK (location_level IN ('store', 'warehouse')),
    stock_on_hand    NUMERIC(18, 4) NOT NULL,
    inbound_qty      NUMERIC(18, 4) NOT NULL DEFAULT 0,
    inbound_status   TEXT CHECK (inbound_status IN ('ordered', 'confirmed', 'received', 'none')),
    time_granularity TEXT NOT NULL CHECK (time_granularity IN ('hourly', 'daily', 'snapshot_only')),
    is_stockout      BOOLEAN,
    stockout_hours   NUMERIC(6, 2),
    upload_id        TEXT NOT NULL
);

-- 5. Row-Level Security (RLS) Tenant Isolation
DO $$
DECLARE
    tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'dim_retailer', 'dim_source_system', 'dim_product', 'dim_store',
        'meta_uploads', 'meta_schema_versions', 'meta_mapping_decisions',
        'bronze_raw_files', 'silver_quarantine', 'meta_quarantine_actions',
        'meta_reconciliation_runs', 'meta_transformation_lineage',
        'meta_staged_uploads',
        'fact_sales_txn', 'fact_sales_daily', 'fact_inventory_obs'
    ]
    LOOP
        EXECUTE format('ALTER TABLE retail_gold.%I ENABLE ROW LEVEL SECURITY;', tbl);
        EXECUTE format('ALTER TABLE retail_gold.%I FORCE ROW LEVEL SECURITY;', tbl);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON retail_gold.%I;', tbl);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON retail_gold.%I USING (tenant_id = current_setting(''app.current_tenant_id'', true)) WITH CHECK (tenant_id = current_setting(''app.current_tenant_id'', true));',
            tbl
        );
    END LOOP;
END $$;

-- 6. Append-only protection on audit history when retail_app exists
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'retail_app') THEN
        REVOKE UPDATE, DELETE ON retail_gold.meta_quarantine_actions FROM retail_app;
    END IF;
END $$;
