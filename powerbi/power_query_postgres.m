// Power Query (M) template connecting Power BI Desktop to live PostgreSQL 16 (docker-compose retail_pg)
// Database: retail_dw | Schema: retail_gold | Server: 127.0.0.1:5433
// Note: create one blank query per table in Power BI Desktop -> Transform Data -> Advanced Editor.

// --- 1. fact_sales_daily ---
let
    Source = PostgreSQL.Database("127.0.0.1:5433", "retail_dw"),
    Tbl = Source{[Schema="retail_gold", Item="fact_sales_daily"]}[Data]
in
    Tbl

// --- 2. dim_product ---
/*
let
    Source = PostgreSQL.Database("127.0.0.1:5433", "retail_dw"),
    Tbl = Source{[Schema="retail_gold", Item="dim_product"]}[Data]
in
    Tbl
*/

// --- 3. dim_store ---
/*
let
    Source = PostgreSQL.Database("127.0.0.1:5433", "retail_dw"),
    Tbl = Source{[Schema="retail_gold", Item="dim_store"]}[Data]
in
    Tbl
*/

// --- 4. dim_date ---
/*
let
    Source = PostgreSQL.Database("127.0.0.1:5433", "retail_dw"),
    Tbl = Source{[Schema="retail_gold", Item="dim_date"]}[Data]
in
    Tbl
*/

// --- 5. meta_reconciliation_runs ---
/*
let
    Source = PostgreSQL.Database("127.0.0.1:5433", "retail_dw"),
    Tbl = Source{[Schema="retail_gold", Item="meta_reconciliation_runs"]}[Data]
in
    Tbl
*/

// --- 6. kpi_summary (dbt view — SQL ground truth for reconciliation) ---
/*
let
    Source = PostgreSQL.Database("127.0.0.1:5433", "retail_dw"),
    Tbl = Source{[Schema="retail_gold", Item="kpi_summary"]}[Data]
in
    Tbl
*/
