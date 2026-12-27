"""Explicit backend factory — never silently falls back from PostgreSQL to DuckDB."""

from __future__ import annotations

import os
from pathlib import Path

from src.warehouse.engine import RetailWarehouse
from src.warehouse.repository import WarehouseRepository


def create_warehouse_from_env(db_path: str | Path | None = None) -> WarehouseRepository:
    """Create the configured warehouse backend based on RETAIL_WAREHOUSE_BACKEND."""
    backend = os.getenv("RETAIL_WAREHOUSE_BACKEND", "").strip().lower()
    env = os.getenv("RETAIL_ENV", "development").strip().lower()

    if not backend:
        backend = "postgres" if env == "production" else "duckdb"

    if backend == "postgres":
        from src.warehouse.postgres_adapter import PostgresWarehouse

        return PostgresWarehouse()

    if backend == "duckdb":
        return RetailWarehouse(db_path=db_path or "data/warehouse.duckdb")

    raise ValueError(
        f"Unsupported RETAIL_WAREHOUSE_BACKEND='{backend}'. Expected 'postgres' or 'duckdb'."
    )
