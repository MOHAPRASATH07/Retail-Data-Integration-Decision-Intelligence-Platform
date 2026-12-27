"""Live PostgreSQL 16 verification for the read-only retail_bi Superset role & governed Gold queries."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

import psycopg2
import pytest
from psycopg2 import errors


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
    except psycopg2.OperationalError:
        return False


@pytest.mark.skipif(not _can_connect_postgres(), reason="Live PostgreSQL instance not reachable on PGHOST:PGPORT")
def test_retail_bi_role_is_readonly_isolated_and_cannot_read_quarantine() -> None:
    admin = psycopg2.connect(**_pg_params())
    admin.autocommit = True
    bi_pass = secrets.token_urlsafe(16)
    with admin.cursor() as cur:
        cur.execute(Path("src/warehouse/postgres_rls.sql").read_text(encoding="utf-8"))
        cur.execute(Path("src/warehouse/postgres_bi_role.sql").read_text(encoding="utf-8"))
        cur.execute("ALTER ROLE retail_bi WITH PASSWORD %s;", (bi_pass,))
        cur.execute(
            """
            INSERT INTO retail_gold.dim_retailer (tenant_id, retailer_id, retailer_name)
            VALUES ('tenant_bi_test', 'ret_bi_test', 'BI Test Retailer')
            ON CONFLICT (tenant_id, retailer_id) DO NOTHING;
            INSERT INTO retail_gold.dim_store (store_sk, tenant_id, retailer_id, store_code)
            VALUES ('store_bi_test', 'tenant_bi_test', 'ret_bi_test', 'BI-S1')
            ON CONFLICT (store_sk) DO NOTHING;
            INSERT INTO retail_gold.dim_product (product_sk, tenant_id, canonical_sku)
            VALUES ('prod_bi_test', 'tenant_bi_test', 'BI-SKU-1')
            ON CONFLICT (product_sk) DO NOTHING;
            INSERT INTO retail_gold.dim_date (date_sk, full_date, iso_week, month_num, quarter_num, year_num, is_weekend)
            VALUES (20261201, '2026-12-01', 49, 12, 4, 2026, false)
            ON CONFLICT (date_sk) DO NOTHING;
            INSERT INTO retail_gold.fact_sales_daily (
                daily_sk, tenant_id, retailer_id, source_id, store_sk, product_sk, date_sk,
                units_sold, units_returned, net_sales_amt, unit_of_measure, tax_mode, source_grain, upload_id
            ) VALUES (
                'daily_bi_test', 'tenant_bi_test', 'ret_bi_test', 'src_bi_test',
                'store_bi_test', 'prod_bi_test', 20261201,
                5, 0, 250.00, 'pcs', 'exclusive', 'daily_summary', 'upl_bi_test'
            ) ON CONFLICT (daily_sk) DO NOTHING;
            """
        )

    bi_conn = psycopg2.connect(**_pg_params(user="retail_bi", password=bi_pass))
    try:
        # 1. Without tenant context -> 0 rows visible (RLS enforced)
        with bi_conn, bi_conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM retail_gold.fact_sales_daily;")
            assert cur.fetchone()[0] == 0

        # 2. Cannot read raw/quarantine/operational metadata tables
        for forbidden in ("silver_quarantine", "meta_uploads", "meta_transformation_lineage"):
            with pytest.raises(errors.InsufficientPrivilege), bi_conn, bi_conn.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) FROM retail_gold.{forbidden};")

        # 3. Cannot INSERT/DELETE into governed tables
        with pytest.raises(errors.InsufficientPrivilege), bi_conn, bi_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO retail_gold.dim_store (store_sk, tenant_id, retailer_id, store_code) "
                "VALUES ('bi_spoof', 't1', 'r1', 'S1');"
            )

        # 4. Under seeded tenant context, governed Gold query returns exact tenant rows only
        with bi_conn, bi_conn.cursor() as cur:
            cur.execute("SELECT set_config('app.current_tenant_id', 'tenant_bi_test', true);")
            cur.execute(
                "SELECT COUNT(*), COALESCE(SUM(net_sales_amt), 0.0) FROM retail_gold.fact_sales_daily;"
            )
            cnt, total = cur.fetchone()
            assert cnt == 1
            assert float(total) == pytest.approx(250.0)

        # 5. Another tenant context sees zero rows from tenant_bi_test
        with bi_conn, bi_conn.cursor() as cur:
            cur.execute("SELECT set_config('app.current_tenant_id', 'tenant_bi_other', true);")
            cur.execute("SELECT COUNT(*) FROM retail_gold.fact_sales_daily;")
            assert cur.fetchone()[0] == 0
    finally:
        bi_conn.close()
        with admin.cursor() as cur:
            cur.execute("DELETE FROM retail_gold.fact_sales_daily WHERE tenant_id = 'tenant_bi_test';")
            cur.execute("DELETE FROM retail_gold.dim_product WHERE tenant_id = 'tenant_bi_test';")
            cur.execute("DELETE FROM retail_gold.dim_store WHERE tenant_id = 'tenant_bi_test';")
            cur.execute("DELETE FROM retail_gold.dim_retailer WHERE tenant_id = 'tenant_bi_test';")
        admin.close()
