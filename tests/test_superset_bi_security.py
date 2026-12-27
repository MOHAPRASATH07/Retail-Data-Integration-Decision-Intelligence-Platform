"""Live PostgreSQL 16 verification for the read-only retail_bi Superset role & governed Gold queries."""

from __future__ import annotations

import os
from pathlib import Path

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


@pytest.mark.skipif(not _can_connect_postgres(), reason="Live PostgreSQL instance not reachable on PGHOST:PGPORT")
def test_retail_bi_role_is_readonly_isolated_and_cannot_read_quarantine() -> None:
    admin = psycopg2.connect(**_pg_params())
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(Path("src/warehouse/postgres_rls.sql").read_text(encoding="utf-8"))
        cur.execute(Path("src/warehouse/postgres_bi_role.sql").read_text(encoding="utf-8"))
    admin.close()

    bi_conn = psycopg2.connect(**_pg_params(user="retail_bi", password="retail_bi_pass"))
    try:
        # 1. Without tenant context -> 0 rows visible (RLS enforced)
        with bi_conn, bi_conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM retail_gold.fact_sales_daily;")
            assert cur.fetchone()[0] == 0

        # 2. Cannot read raw/quarantine/operational metadata tables
        for forbidden in ("silver_quarantine", "meta_uploads", "meta_transformation_lineage"):
            with pytest.raises(errors.InsufficientPrivilege):
                with bi_conn, bi_conn.cursor() as cur:
                    cur.execute(f"SELECT COUNT(*) FROM retail_gold.{forbidden};")

        # 3. Cannot INSERT/DELETE into governed tables
        with pytest.raises(errors.InsufficientPrivilege):
            with bi_conn, bi_conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO retail_gold.dim_store (store_sk, tenant_id, retailer_id, store_code) "
                    "VALUES ('bi_spoof', 't1', 'r1', 'S1');"
                )

        # 4. Under tenant_demo context, governed Gold query executes and returns rows if seeded
        with bi_conn, bi_conn.cursor() as cur:
            cur.execute("SELECT set_config('app.current_tenant_id', 'tenant_demo', true);")
            cur.execute(
                "SELECT COUNT(*), COALESCE(SUM(net_sales_amt), 0.0) FROM retail_gold.fact_sales_daily;"
            )
            cnt, total = cur.fetchone()
            assert cnt >= 0 and total >= 0.0
    finally:
        bi_conn.close()
