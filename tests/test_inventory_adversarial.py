"""Adversarial edge-case tests for validated inventory snapshot ingestion."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from src.warehouse.engine import RetailWarehouse


def _make_wh(tmp_path: Path, name: str = "inv_adv.duckdb") -> tuple[RetailWarehouse, str]:
    wh = RetailWarehouse(tmp_path / name)
    wh.register_retailer_and_source("t_adv", "r1", "Mart", "inv_s", "Stock Feed", "snapshot", feed_type="inventory")
    return wh, "inv_s"


def _approve(wh: RetailWarehouse, source_id: str, df: pd.DataFrame, mapping: dict[str, str], uom: str = "pcs") -> str:
    drift = wh.detect_schema_drift("t_adv", source_id, {c: str(df[c].dtype) for c in df.columns})
    return wh.save_approved_mapping("t_adv", source_id, drift.schema_version_id, "owner", mapping, "not_applicable", uom)


BASE_MAP = {
    "store_id": "store_id",
    "product_id": "product_id",
    "snapshot_ts": "business_date",
    "stock_on_hand": "stock_on_hand",
}


def test_same_file_twice_and_reordered_rows_no_duplicates(tmp_path: Path) -> None:
    wh, sid = _make_wh(tmp_path)
    df1 = pd.DataFrame(
        {
            "store_id": ["S1", "S1", "S2"],
            "product_id": ["P1", "P2", "P1"],
            "snapshot_ts": ["2026-11-01 22:00:00"] * 3,
            "stock_on_hand": [10.0, 20.0, 30.0],
        }
    )
    mv = _approve(wh, sid, df1, BASE_MAP)
    r1 = wh.ingest_inventory_validated("t_adv", "r1", sid, "a.csv", "sha_a", df1, BASE_MAP, mv, "closing", "store", "daily")
    assert r1.status == "loaded"
    assert r1.silver_valid_rows == 3
    assert r1.reconciliation_passed is True

    # Exact same file hash -> skipped cleanly
    r_same = wh.ingest_inventory_validated("t_adv", "r1", sid, "a.csv", "sha_a", df1, BASE_MAP, mv, "closing", "store", "daily")
    assert r_same.status == "duplicate_file_skipped"

    # Reordered rows with a new file hash -> all 3 detected as duplicates, 0 extra rows stored
    df_reord = df1.iloc[[2, 0, 1]].reset_index(drop=True)
    r_reord = wh.ingest_inventory_validated(
        "t_adv", "r1", sid, "a_reord.csv", "sha_a2", df_reord, BASE_MAP, mv, "closing", "store", "daily"
    )
    assert r_reord.silver_valid_rows == 0
    assert r_reord.quarantined_rows == 3
    assert r_reord.reconciliation_passed is True
    cnt = wh.conn.execute("SELECT COUNT(*) FROM fact_inventory_obs WHERE tenant_id = 't_adv'").fetchone()[0]
    assert cnt == 3
    wh.close()


def test_preserve_different_timestamps_stores_timing_and_location(tmp_path: Path) -> None:
    wh, sid = _make_wh(tmp_path)
    df = pd.DataFrame(
        {
            "store_id": ["S1", "S1", "S2"],
            "product_id": ["P1", "P1", "P1"],
            "snapshot_ts": ["2026-11-01 08:00:00", "2026-11-01 20:00:00", "2026-11-01 08:00:00"],
            "stock_on_hand": [50.0, 42.0, 18.0],
        }
    )
    mv = _approve(wh, sid, df, BASE_MAP)
    r1 = wh.ingest_inventory_validated("t_adv", "r1", sid, "s1.csv", "h1", df, BASE_MAP, mv, "opening", "store", "daily")
    assert r1.silver_valid_rows == 3

    # Same SKU/store/timestamp but CLOSING timing -> MUST be preserved distinctly
    df_close = pd.DataFrame(
        {
            "store_id": ["S1"],
            "product_id": ["P1"],
            "snapshot_ts": ["2026-11-01 08:00:00"],
            "stock_on_hand": [48.0],
        }
    )
    r2 = wh.ingest_inventory_validated(
        "t_adv", "r1", sid, "s2.csv", "h2", df_close, BASE_MAP, mv, "closing", "store", "daily"
    )
    assert r2.silver_valid_rows == 1

    # Same SKU/store/timestamp/closing but WAREHOUSE location -> MUST be preserved distinctly
    r3 = wh.ingest_inventory_validated(
        "t_adv", "r1", sid, "s3.csv", "h3", df_close, BASE_MAP, mv, "closing", "warehouse", "daily"
    )
    assert r3.silver_valid_rows == 1

    rows = wh.conn.execute(
        "SELECT snapshot_timing, location_level, COUNT(*) FROM fact_inventory_obs WHERE tenant_id = 't_adv' GROUP BY 1, 2"
    ).fetchall()
    assert {("opening", "store"): 3, ("closing", "store"): 1, ("closing", "warehouse"): 1} == {
        (r[0], r[1]): r[2] for r in rows
    }
    wh.close()


def test_missing_negative_intrafile_dup_and_uom_mismatch_quarantined(tmp_path: Path) -> None:
    wh, sid = _make_wh(tmp_path)
    df = pd.DataFrame(
        {
            "store_id": ["S1", "S1", "S1", "S1", "S1"],
            "product_id": ["P1", "P1", "P2", "P3", "P4"],
            "snapshot_ts": ["2026-11-01 22:00:00"] * 5,
            "stock_on_hand": [12.0, 12.0, None, -3.0, 5.0],
            "uom": ["pcs", "pcs", "pcs", "pcs", "kg"],
        }
    )
    umap = dict(BASE_MAP, uom="unit_of_measure")
    mv = _approve(wh, sid, df, umap, uom="pcs")
    res = wh.ingest_inventory_validated("t_adv", "r1", sid, "mix.csv", "hmix", df, umap, mv, "closing", "store", "daily")
    assert res.silver_valid_rows == 1
    assert res.quarantined_rows == 4
    assert res.reconciliation_passed is True

    rules = set(wh.get_quarantine_df("t_adv", res.upload_id)["rule_id"].tolist())
    assert rules == {"DQ_DUPLICATE_INVENTORY", "DQ_MISSING_STOCK", "DQ_NEGATIVE_STOCK", "DQ_UNIT_MISMATCH"}
    wh.close()


def test_partial_upload_failure_rolls_back_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wh, sid = _make_wh(tmp_path)
    df = pd.DataFrame(
        {
            "store_id": ["S1", "S1"],
            "product_id": ["P1", "P2"],
            "snapshot_ts": ["2026-11-01 22:00:00", "2026-11-01 22:00:00"],
            "stock_on_hand": [15.0, 25.0],
        }
    )
    mv = _approve(wh, sid, df, BASE_MAP)

    # Inject failure AFTER valid rows are written inside the transaction
    real_conn = wh.conn
    orig_execute = real_conn.execute

    class _ProxyConn:
        def __getattr__(self, name: str):
            return getattr(real_conn, name)

        def execute(self, sql: str, *args, **kwargs):
            if "INSERT INTO meta_reconciliation_runs" in sql:
                raise RuntimeError("Simulated mid-transaction DB failure")
            return orig_execute(sql, *args, **kwargs)

    wh.conn = _ProxyConn()  # type: ignore[assignment]
    with pytest.raises(RuntimeError, match="Simulated mid-transaction DB failure"):
        wh.ingest_inventory_validated("t_adv", "r1", sid, "boom.csv", "hboom", df, BASE_MAP, mv, "closing", "store", "daily")

    # Restore real connection and verify ZERO partial rows remain
    wh.conn = real_conn
    assert wh.conn.execute("SELECT COUNT(*) FROM fact_inventory_obs WHERE tenant_id = 't_adv'").fetchone()[0] == 0
    assert wh.conn.execute("SELECT COUNT(*) FROM meta_uploads WHERE tenant_id = 't_adv'").fetchone()[0] == 0
    assert wh.conn.execute("SELECT COUNT(*) FROM bronze_raw_files WHERE tenant_id = 't_adv'").fetchone()[0] == 0
    wh.close()
