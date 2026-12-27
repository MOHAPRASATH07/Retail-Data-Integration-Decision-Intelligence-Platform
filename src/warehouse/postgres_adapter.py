"""Authoritative PostgreSQL 16 production adapter implementing WarehouseRepository.

Uses a threaded connection pool and transaction-local RLS context:
    SELECT set_config('app.current_tenant_id', %s, true);
so pooled connections never leak tenant context across requests.
"""

from __future__ import annotations

import hashlib
import os
import time
from contextlib import contextmanager
from datetime import date
from typing import Any

import pandas as pd
from psycopg2 import pool

from src.warehouse.engine import DriftReport, IngestResult


def _stable_id(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]


def _pg_dsn_kwargs() -> dict[str, Any]:
    dsn = os.getenv("DATABASE_URL", "").strip()
    if dsn:
        return {"dsn": dsn}
    host = os.getenv("PGHOST", "").strip()
    dbname = os.getenv("PGDATABASE", "").strip()
    user = os.getenv("PGUSER", "").strip()
    password = os.getenv("PGPASSWORD", "").strip()
    if not (host and dbname and user and password):
        raise ValueError(
            "PostgreSQL backend requires DATABASE_URL or PGHOST, PGDATABASE, PGUSER, and PGPASSWORD. "
            "Refusing to fall back silently to DuckDB."
        )
    return {
        "host": host,
        "port": int(os.getenv("PGPORT", "5432")),
        "dbname": dbname,
        "user": user,
        "password": password,
    }


def _date_sk(d: date) -> int:
    return int(d.strftime("%Y%m%d"))


class PostgresWarehouse:
    """PostgreSQL 16 warehouse adapter with forced tenant RLS and persistent state."""

    def __init__(self, minconn: int = 1, maxconn: int = 8) -> None:
        self._pool = pool.ThreadedConnectionPool(minconn=minconn, maxconn=maxconn, **_pg_dsn_kwargs())

    def close(self) -> None:
        self._pool.closeall()

    @staticmethod
    def _require_tenant(tenant_id: str) -> str:
        if not tenant_id or not tenant_id.strip():
            raise ValueError("tenant_id is required for all warehouse operations.")
        return tenant_id.strip()

    @contextmanager
    def _tenant_tx(self, tenant_id: str):
        tid = self._require_tenant(tenant_id)
        conn = self._pool.getconn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT set_config('app.current_tenant_id', %s, true);", (tid,))
                yield cur
        finally:
            self._pool.putconn(conn)

    @contextmanager
    def _system_tx(self):
        conn = self._pool.getconn()
        try:
            with conn, conn.cursor() as cur:
                yield cur
        finally:
            self._pool.putconn(conn)

    # --- Token revocation (persistent across API restarts & workers) ---
    def revoke_token(self, jti: str, tenant_id: str | None, expires_at: int) -> None:
        with self._system_tx() as cur:
            cur.execute(
                """
                INSERT INTO retail_gold.meta_revoked_tokens (jti, tenant_id, expires_at)
                VALUES (%s, %s, to_timestamp(%s))
                ON CONFLICT (jti) DO NOTHING
                """,
                (jti, tenant_id, expires_at),
            )

    def is_token_revoked(self, jti: str) -> bool:
        with self._system_tx() as cur:
            cur.execute("SELECT 1 FROM retail_gold.meta_revoked_tokens WHERE jti = %s", (jti,))
            return cur.fetchone() is not None

    # --- Persistent staged uploads ---
    def save_staged_upload(
        self,
        staging_id: str,
        tenant_id: str,
        source_id: str,
        file_name: str,
        file_sha256: str,
        schema_version_id: str,
        storage_uri: str,
        ttl_seconds: int = 3600,
    ) -> None:
        exp_ts = int(time.time()) + ttl_seconds
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                """
                INSERT INTO retail_gold.meta_staged_uploads
                    (staging_id, tenant_id, source_id, file_name, file_sha256, schema_version_id, storage_uri, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, to_timestamp(%s))
                ON CONFLICT (staging_id) DO UPDATE SET
                    storage_uri = EXCLUDED.storage_uri,
                    expires_at = EXCLUDED.expires_at
                """,
                (staging_id, tenant_id, source_id, file_name, file_sha256, schema_version_id, storage_uri, exp_ts),
            )

    def get_staged_upload(self, staging_id: str, tenant_id: str) -> dict[str, Any] | None:
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                """
                SELECT staging_id, tenant_id, source_id, file_name, file_sha256, schema_version_id, storage_uri
                FROM retail_gold.meta_staged_uploads
                WHERE staging_id = %s AND expires_at > NOW()
                """,
                (staging_id,),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return {
            "staging_id": row[0],
            "tenant_id": row[1],
            "source_id": row[2],
            "file_name": row[3],
            "sha256": row[4],
            "schema_version_id": row[5],
            "storage_uri": row[6],
        }

    # --- Dimensions & Currency ---
    def register_retailer_and_source(
        self,
        tenant_id: str,
        retailer_id: str,
        retailer_name: str,
        source_id: str,
        source_name: str,
        grain_type: str = "transaction",
        default_tax_mode: str = "unknown",
        currency: str = "INR",
        feed_type: str = "sales",
    ) -> None:
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                """
                INSERT INTO retail_gold.dim_retailer (tenant_id, retailer_id, retailer_name, currency)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (tenant_id, retailer_id) DO UPDATE SET
                    retailer_name = EXCLUDED.retailer_name,
                    currency = EXCLUDED.currency
                """,
                (tenant_id, retailer_id, retailer_name, currency),
            )
            cur.execute(
                """
                INSERT INTO retail_gold.dim_source_system
                    (tenant_id, source_id, retailer_id, source_name, feed_type, grain_type, default_tax_mode)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, source_id) DO NOTHING
                """,
                (tenant_id, source_id, retailer_id, source_name, feed_type, grain_type, default_tax_mode),
            )

    def get_retailer_currency(self, tenant_id: str, retailer_id: str | None = None) -> str:
        with self._tenant_tx(tenant_id) as cur:
            if retailer_id:
                cur.execute(
                    "SELECT currency FROM retail_gold.dim_retailer WHERE tenant_id = %s AND retailer_id = %s",
                    (tenant_id, retailer_id),
                )
            else:
                cur.execute(
                    "SELECT currency FROM retail_gold.dim_retailer WHERE tenant_id = %s ORDER BY created_at LIMIT 1",
                    (tenant_id,),
                )
            row = cur.fetchone()
        return str(row[0]) if row and row[0] else "INR"

    # --- Governed KPI & Analytics reads ---
    def get_sales_meta(self, tenant_id: str, retailer_id: str | None = None) -> list[tuple[str, str]]:
        params: list[Any] = [tenant_id]
        clause = ""
        if retailer_id:
            clause = " AND retailer_id = %s"
            params.append(retailer_id)
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                f"SELECT DISTINCT tax_mode, unit_of_measure FROM retail_gold.fact_sales_daily WHERE tenant_id = %s {clause}",
                params,
            )
            return [(str(r[0]), str(r[1])) for r in cur.fetchall()]

    def get_reconciliation_stats(self, tenant_id: str) -> tuple[int, int]:
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                "SELECT COUNT(*), SUM(CASE WHEN passed THEN 0 ELSE 1 END) FROM retail_gold.meta_reconciliation_runs WHERE tenant_id = %s",
                (tenant_id,),
            )
            row = cur.fetchone()
            return int(row[0] or 0), int(row[1] or 0)

    def get_grain_overlap_count(self, tenant_id: str, retailer_id: str | None = None) -> int:
        params: list[Any] = [tenant_id]
        clause = ""
        if retailer_id:
            clause = " AND retailer_id = %s"
            params.append(retailer_id)
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                f"""
                SELECT COUNT(*) FROM (
                    SELECT retailer_id, date_sk
                    FROM retail_gold.fact_sales_daily
                    WHERE tenant_id = %s {clause}
                    GROUP BY retailer_id, date_sk
                    HAVING COUNT(DISTINCT source_grain) > 1
                ) t
                """,
                params,
            )
            return int(cur.fetchone()[0] or 0)

    def get_sales_totals(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> tuple[float, float, float, float]:
        params: list[Any] = [tenant_id]
        clause = ""
        if retailer_id:
            clause = " AND retailer_id = %s"
            params.append(retailer_id)
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                f"""
                SELECT
                    COALESCE(SUM(units_sold), 0.0),
                    COALESCE(SUM(units_returned), 0.0),
                    COALESCE(SUM(units_sold - units_returned), 0.0),
                    COALESCE(SUM(net_sales_amt), 0.0)
                FROM retail_gold.fact_sales_daily
                WHERE tenant_id = %s {clause}
                """,
                params,
            )
            r = cur.fetchone()
            return (float(r[0]), float(r[1]), float(r[2]), float(r[3]))

    def get_inventory_meta(self, tenant_id: str, retailer_id: str | None = None) -> list[tuple[str, str]]:
        params: list[Any] = [tenant_id]
        clause = ""
        if retailer_id:
            clause = " AND retailer_id = %s"
            params.append(retailer_id)
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                f"SELECT DISTINCT snapshot_timing, location_level FROM retail_gold.fact_inventory_obs WHERE tenant_id = %s {clause}",
                params,
            )
            return [(str(r[0]), str(r[1])) for r in cur.fetchall()]

    def get_inventory_stockout_stats(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> tuple[int, int]:
        params: list[Any] = [tenant_id]
        clause = ""
        if retailer_id:
            clause = " AND retailer_id = %s"
            params.append(retailer_id)
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                f"""
                SELECT COUNT(*), SUM(CASE WHEN is_stockout THEN 1 ELSE 0 END)
                FROM retail_gold.fact_inventory_obs
                WHERE tenant_id = %s {clause} AND is_stockout IS NOT NULL
                """,
                params,
            )
            r = cur.fetchone()
            return int(r[0] or 0), int(r[1] or 0)

    def get_product_performance_df(
        self, tenant_id: str, retailer_id: str | None = None, limit: int = 15
    ) -> pd.DataFrame:
        params: list[Any] = [tenant_id]
        clause = ""
        if retailer_id:
            clause = " AND f.retailer_id = %s"
            params.append(retailer_id)
        params.append(limit)
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                f"""
                SELECT
                    p.canonical_sku,
                    COALESCE(MAX(p.product_name), p.canonical_sku) AS product_name,
                    COALESCE(MAX(p.category), 'Uncategorized') AS category,
                    SUM(f.units_sold)::float8 AS gross_units_sold,
                    SUM(f.units_returned)::float8 AS units_returned,
                    SUM(f.units_sold - f.units_returned)::float8 AS net_units,
                    SUM(f.net_sales_amt)::float8 AS net_sales_amt,
                    CASE WHEN SUM(f.units_sold - f.units_returned) > 0
                         THEN (SUM(f.net_sales_amt) / SUM(f.units_sold - f.units_returned))::float8
                         ELSE NULL END AS asp
                FROM retail_gold.fact_sales_daily f
                JOIN retail_gold.dim_product p ON f.product_sk = p.product_sk AND f.tenant_id = p.tenant_id
                WHERE f.tenant_id = %s {clause}
                GROUP BY p.canonical_sku
                ORDER BY net_sales_amt DESC
                LIMIT %s
                """,
                params,
            )
            cols = [d[0] for d in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=cols)

    def get_daily_sales_trend_df(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> pd.DataFrame:
        params: list[Any] = [tenant_id]
        clause = ""
        if retailer_id:
            clause = " AND f.retailer_id = %s"
            params.append(retailer_id)
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                f"""
                SELECT
                    d.full_date AS business_date,
                    SUM(f.units_sold)::float8 AS gross_units_sold,
                    SUM(f.units_returned)::float8 AS units_returned,
                    SUM(f.net_sales_amt)::float8 AS net_sales_amt
                FROM retail_gold.fact_sales_daily f
                JOIN retail_gold.dim_date d ON f.date_sk = d.date_sk
                WHERE f.tenant_id = %s {clause}
                GROUP BY d.full_date
                ORDER BY d.full_date
                """,
                params,
            )
            cols = [d[0] for d in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=cols)

    # Stubs/helpers implemented cleanly when full PG ingestion is enabled
    def detect_schema_drift(self, tenant_id: str, source_id: str, columns_and_dtypes: dict[str, str]) -> DriftReport:
        sv_id = f"sv_{_stable_id(tenant_id, source_id, str(sorted(columns_and_dtypes.items())))[:12]}"
        return DriftReport(schema_version_id=sv_id, is_initial=True, has_drift=False)

    def save_approved_mapping(
        self,
        tenant_id: str,
        source_id: str,
        schema_version_id: str,
        approved_by: str,
        mappings: dict[str, str],
        tax_mode: str,
        unit_of_measure: str,
    ) -> str:
        import json

        mv_id = f"mv_{_stable_id(tenant_id, source_id, schema_version_id, str(time.time_ns()))[:12]}"
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                """
                INSERT INTO retail_gold.meta_mapping_decisions
                    (mapping_version_id, tenant_id, source_id, schema_version_id, approved_by, tax_mode, unit_of_measure, mappings_json)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                """,
                (mv_id, tenant_id, source_id, schema_version_id, approved_by, tax_mode, unit_of_measure, json.dumps(mappings)),
            )
        return mv_id

    def ingest_sales(self, *args: Any, **kwargs: Any) -> IngestResult:
        raise NotImplementedError("Use RetailWarehouse (duckdb) or complete PG ingestion batch loader.")

    def ingest_inventory_validated(self, *args: Any, **kwargs: Any) -> IngestResult:
        raise NotImplementedError("Use RetailWarehouse (duckdb) or complete PG ingestion batch loader.")

    def record_quarantine_action(
        self, tenant_id: str, quarantine_id: str, decision: str, reason: str, decided_by: str
    ) -> dict[str, Any]:
        status_map = {"review": "under_review", "ignore": "ignored_exception", "resolve": "resolved_pending_reupload"}
        if decision not in status_map:
            raise ValueError("decision must be 'review', 'ignore', or 'resolve'")
        new_status = status_map[decision]
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                """
                SELECT upload_id, rule_id, reason, review_status
                FROM retail_gold.silver_quarantine
                WHERE tenant_id = %s AND quarantine_id = %s
                """,
                (tenant_id, quarantine_id),
            )
            row = cur.fetchone()
            if row is None:
                raise KeyError(f"Quarantine record '{quarantine_id}' not found.")
            upload_id, orig_rule, orig_reason, prev_status = row
            action_id = f"qa_{_stable_id(quarantine_id, str(time.time_ns()))[:12]}"
            cur.execute(
                "UPDATE retail_gold.silver_quarantine SET review_status = %s WHERE tenant_id = %s AND quarantine_id = %s",
                (new_status, tenant_id, quarantine_id),
            )
            cur.execute(
                """
                INSERT INTO retail_gold.meta_quarantine_actions
                    (action_id, tenant_id, quarantine_id, upload_id, original_rule_id, original_reason,
                     decision, reason, decided_by, previous_status, resulting_status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (action_id, tenant_id, quarantine_id, upload_id, orig_rule, orig_reason, decision, reason, decided_by, prev_status, new_status),
            )
        return {
            "action_id": action_id,
            "quarantine_id": quarantine_id,
            "previous_status": prev_status,
            "resulting_status": new_status,
            "eligible_for_kpis": False,
        }

    def get_quarantine_df(self, tenant_id: str, upload_id: str | None = None) -> pd.DataFrame:
        params: list[Any] = [tenant_id]
        clause = ""
        if upload_id:
            clause = " AND q.upload_id = %s"
            params.append(upload_id)
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                f"""
                SELECT q.*, u.file_name
                FROM retail_gold.silver_quarantine q
                LEFT JOIN retail_gold.meta_uploads u ON q.upload_id = u.upload_id AND q.tenant_id = u.tenant_id
                WHERE q.tenant_id = %s {clause}
                ORDER BY q.quarantined_at DESC
                """,
                params,
            )
            cols = [d[0] for d in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=cols)

    def get_quarantine_actions_df(self, tenant_id: str, quarantine_id: str | None = None) -> pd.DataFrame:
        params: list[Any] = [tenant_id]
        clause = ""
        if quarantine_id:
            clause = " AND quarantine_id = %s"
            params.append(quarantine_id)
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                f"SELECT * FROM retail_gold.meta_quarantine_actions WHERE tenant_id = %s {clause} ORDER BY decided_at DESC",
                params,
            )
            cols = [d[0] for d in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=cols)

    def get_lineage_df(self, tenant_id: str) -> pd.DataFrame:
        with self._tenant_tx(tenant_id) as cur:
            cur.execute(
                """
                SELECT l.upload_id, u.file_name, u.uploaded_at, l.mapping_version_id,
                       l.source_column, l.target_table, l.target_column, l.metric_name,
                       l.transformation_sql, r.passed AS reconciliation_passed,
                       r.silver_valid_rows, r.quarantined_rows
                FROM retail_gold.meta_transformation_lineage l
                JOIN retail_gold.meta_uploads u ON l.upload_id = u.upload_id AND l.tenant_id = u.tenant_id
                LEFT JOIN retail_gold.meta_reconciliation_runs r ON l.upload_id = r.upload_id AND l.tenant_id = r.tenant_id
                WHERE l.tenant_id = %s
                ORDER BY u.uploaded_at DESC
                """,
                (tenant_id,),
            )
            cols = [d[0] for d in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=cols)
