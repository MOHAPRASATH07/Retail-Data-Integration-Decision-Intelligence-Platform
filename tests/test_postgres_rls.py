"""Live PostgreSQL 16 Row-Level Security (RLS) & constraint verification (skips if PG unreachable)."""

from __future__ import annotations

import os
from pathlib import Path
import re

import psycopg2
from psycopg2 import errors
import pytest


def _pg_params(user: str | None = None, password: str | None = None) -> dict[str, str | int]:
    return {
        "host": os.getenv("PGHOST", "127.0.0.1"),
        "port": int(os.getenv("PGPORT", "5433")),
        "dbname": os.getenv("PGDATABASE", "retail_dw"),
        "user": user or os.getenv("PGUSER", "postgres"),
        "password": password or os.getenv("PGPASSWORD", "postgres"),
    }


def _can_connect_postgres() -> bool:
    try:
        conn = psycopg2.connect(**_pg_params(), connect_timeout=2)
        conn.close()
        return True
    except Exception:
        return False


def _render_dbt_sql_pg(sql_text: str) -> str:
    return re.sub(r"\{\{\s*source\('retail_gold',\s*'([^']+)'\)\s*\}\}", r"retail_gold.\1", sql_text)


@pytest.mark.skipif(not _can_connect_postgres(), reason="Live PostgreSQL instance not reachable on PGHOST:PGPORT")
def test_postgres_rls_non_superuser_cross_tenant_isolation() -> None:
    """Verify real PostgreSQL RLS enforcement using a restricted NOSUPERUSER NOBYPASSRLS role."""
    admin = psycopg2.connect(**_pg_params())
    admin.autocommit = True
    cur = admin.cursor()

    # Apply schema idempotently
    ddl = Path("src/warehouse/postgres_rls.sql").read_text(encoding="utf-8")
    cur.execute(ddl)

    # Create restricted non-superuser application role
    cur.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'retail_app') THEN
                CREATE ROLE retail_app LOGIN PASSWORD 'retail_app_pass' NOSUPERUSER NOBYPASSRLS;
            END IF;
        END $$;
        """
    )
    cur.execute("GRANT USAGE ON SCHEMA retail_gold TO retail_app;")
    cur.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA retail_gold TO retail_app;")

    # Clean prior test records cleanly as admin
    for tbl in (
        "fact_sales_txn",
        "fact_sales_daily",
        "meta_reconciliation_runs",
        "silver_quarantine",
        "meta_transformation_lineage",
        "meta_uploads",
        "dim_store",
        "dim_product",
        "dim_source_system",
        "dim_retailer",
    ):
        cur.execute(f"DELETE FROM retail_gold.{tbl} WHERE tenant_id IN ('rls_tenant_a', 'rls_tenant_b');")

    # Seed shared dim_date row
    cur.execute(
        """
        INSERT INTO retail_gold.dim_date (date_sk, full_date, iso_week, month_num, quarter_num, year_num, is_weekend)
        VALUES (20260901, '2026-09-01', 36, 9, 3, 2026, FALSE)
        ON CONFLICT (date_sk) DO NOTHING;
        """
    )
    admin.close()

    # Connect AS restricted non-superuser role
    app_conn = psycopg2.connect(**_pg_params(user="retail_app", password="retail_app_pass"))
    try:
        # 1. Without tenant context -> 0 rows visible
        with app_conn:
            with app_conn.cursor() as ac:
                ac.execute("SELECT COUNT(*) FROM retail_gold.fact_sales_txn;")
                assert ac.fetchone()[0] == 0

        # 2. Insert tenant A records inside tenant A context
        with app_conn:
            with app_conn.cursor() as ac:
                ac.execute("SELECT set_config('app.current_tenant_id', 'rls_tenant_a', true);")
                ac.execute(
                    """
                    INSERT INTO retail_gold.dim_retailer (retailer_id, tenant_id, retailer_name)
                    VALUES ('ret_rls_a', 'rls_tenant_a', 'Tenant A Mart');
                    """
                )
                ac.execute(
                    """
                    INSERT INTO retail_gold.dim_source_system (source_id, tenant_id, retailer_id, source_name, feed_type, grain_type, default_tax_mode)
                    VALUES ('src_rls_a', 'rls_tenant_a', 'ret_rls_a', 'POS A', 'sales', 'transaction', 'exclusive');
                    """
                )
                ac.execute(
                    """
                    INSERT INTO retail_gold.dim_store (store_sk, tenant_id, retailer_id, store_code)
                    VALUES ('st_rls_a', 'rls_tenant_a', 'ret_rls_a', 'S01');
                    """
                )
                ac.execute(
                    """
                    INSERT INTO retail_gold.dim_product (product_sk, tenant_id, canonical_sku)
                    VALUES ('pr_rls_a', 'rls_tenant_a', 'SKU01');
                    """
                )
                ac.execute(
                    """
                    INSERT INTO retail_gold.fact_sales_txn (
                        sale_sk, tenant_id, retailer_id, source_id, source_txn_id, line_fingerprint,
                        store_sk, product_sk, date_sk, units_sold, units_returned, tax_mode,
                        net_sales_amt, unit_of_measure, upload_id, mapping_version_id
                    ) VALUES (
                        'sale_a_1', 'rls_tenant_a', 'ret_rls_a', 'src_rls_a', 'INV1', 'fp1#1',
                        'st_rls_a', 'pr_rls_a', 20260901, 5, 1, 'exclusive',
                        200.0, 'pcs', 'up_a_1', 'mv_a_1'
                    );
                    """
                )
                ac.execute(
                    """
                    INSERT INTO retail_gold.fact_sales_daily (
                        daily_sk, tenant_id, retailer_id, source_id, store_sk, product_sk, date_sk,
                        units_sold, units_returned, net_sales_amt, unit_of_measure, tax_mode, source_grain, upload_id
                    ) VALUES (
                        'day_a_1', 'rls_tenant_a', 'ret_rls_a', 'src_rls_a', 'st_rls_a', 'pr_rls_a', 20260901,
                        5, 1, 200.0, 'pcs', 'exclusive', 'aggregated_from_txn', 'up_a_1'
                    );
                    """
                )
                ac.execute(
                    """
                    INSERT INTO retail_gold.meta_reconciliation_runs (
                        run_id, tenant_id, upload_id, bronze_rows, silver_valid_rows, quarantined_rows,
                        source_net_total, warehouse_net_total, quarantine_net_total, passed
                    ) VALUES ('run_a_1', 'rls_tenant_a', 'up_a_1', 1, 1, 0, 200.0, 200.0, 0.0, TRUE);
                    """
                )

        # 3. Tenant A sees its own row AND dbt semantic SQL / reconciliation SQL work on live PostgreSQL
        with app_conn:
            with app_conn.cursor() as ac:
                ac.execute("SELECT set_config('app.current_tenant_id', 'rls_tenant_a', true);")
                ac.execute("SELECT COUNT(*) FROM retail_gold.fact_sales_txn;")
                assert ac.fetchone()[0] == 1

                kpi_sql = _render_dbt_sql_pg(Path("dbt/models/semantic/kpi_summary.sql").read_text(encoding="utf-8"))
                ac.execute(kpi_sql)
                row = ac.fetchone()
                # (tenant_id, retailer_id, source_grain, uom, tax_mode, gross_u, ret_u, net_u, net_sales, asp)
                assert row[0] == "rls_tenant_a"
                assert float(row[7]) == 4.0
                assert float(row[8]) == 200.0
                assert float(row[9]) == 50.0  # 200 / (5 - 1) = 50.0

                rec_sql = _render_dbt_sql_pg(Path("dbt/tests/reconcile_sales_totals.sql").read_text(encoding="utf-8"))
                ac.execute(rec_sql)
                assert ac.fetchall() == []

        # 4. Duplicate (tenant_id, source_id, source_txn_id, line_fingerprint) rejected by UNIQUE constraint
        with pytest.raises(errors.UniqueViolation):
            with app_conn:
                with app_conn.cursor() as ac:
                    ac.execute("SELECT set_config('app.current_tenant_id', 'rls_tenant_a', true);")
                    ac.execute(
                        """
                        INSERT INTO retail_gold.fact_sales_txn (
                            sale_sk, tenant_id, retailer_id, source_id, source_txn_id, line_fingerprint,
                            store_sk, product_sk, date_sk, units_sold, units_returned, tax_mode,
                            net_sales_amt, unit_of_measure, upload_id, mapping_version_id
                        ) VALUES (
                            'sale_a_dup', 'rls_tenant_a', 'ret_rls_a', 'src_rls_a', 'INV1', 'fp1#1',
                            'st_rls_a', 'pr_rls_a', 20260901, 5, 1, 'exclusive',
                            200.0, 'pcs', 'up_a_2', 'mv_a_1'
                        );
                        """
                    )

        # 5. Tenant B sees ZERO rows across all tenant-scoped tables
        with app_conn:
            with app_conn.cursor() as ac:
                ac.execute("SELECT set_config('app.current_tenant_id', 'rls_tenant_b', true);")
                for tbl in (
                    "dim_retailer",
                    "dim_source_system",
                    "dim_store",
                    "dim_product",
                    "fact_sales_txn",
                    "fact_sales_daily",
                    "meta_reconciliation_runs",
                ):
                    ac.execute(f"SELECT COUNT(*) FROM retail_gold.{tbl};")
                    assert ac.fetchone()[0] == 0, f"RLS leak detected in {tbl}!"

        # 6. Tenant B attempting to INSERT a row spoofed with tenant_id='rls_tenant_a' is BLOCKED by WITH CHECK policy!
        with pytest.raises(errors.InsufficientPrivilege):
            with app_conn:
                with app_conn.cursor() as ac:
                    ac.execute("SELECT set_config('app.current_tenant_id', 'rls_tenant_b', true);")
                    ac.execute(
                        """
                        INSERT INTO retail_gold.dim_retailer (retailer_id, tenant_id, retailer_name)
                        VALUES ('ret_spoof', 'rls_tenant_a', 'Spoofed');
                        """
                    )
    finally:
        app_conn.close()
        # Clean up test records
        admin_cleanup = psycopg2.connect(**_pg_params())
        admin_cleanup.autocommit = True
        with admin_cleanup.cursor() as cc:
            for tbl in (
                "fact_sales_txn",
                "fact_sales_daily",
                "meta_reconciliation_runs",
                "dim_store",
                "dim_product",
                "dim_source_system",
                "dim_retailer",
            ):
                cc.execute(f"DELETE FROM retail_gold.{tbl} WHERE tenant_id IN ('rls_tenant_a', 'rls_tenant_b');")
        admin_cleanup.close()
