"""Executable Bronze -> Silver -> Gold warehouse engine (DuckDB local implementation)."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd


@dataclass
class DriftReport:
    schema_version_id: str
    is_initial: bool
    has_drift: bool
    new_columns: list[str] = field(default_factory=list)
    removed_columns: list[str] = field(default_factory=list)
    type_changed_columns: list[dict[str, str]] = field(default_factory=list)
    suspected_renames: list[dict[str, str]] = field(default_factory=list)


@dataclass
class IngestResult:
    upload_id: str
    status: str  # 'loaded' | 'duplicate_file_skipped' | 'blocked_tax_unknown' | 'blocked_drift'
    bronze_rows: int
    silver_valid_rows: int
    quarantined_rows: int
    source_net_total: float
    warehouse_net_total: float
    quarantine_net_total: float
    reconciliation_passed: bool
    drift_report: DriftReport | None = None
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    identical_line_reviews: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _stable_id(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]


class RetailWarehouse:
    """Tenant-scoped Bronze -> Silver -> Gold warehouse with order-independent identity & DB reconciliation."""

    def __init__(self, db_path: str | Path = "data/warehouse.duckdb") -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = duckdb.connect(self.db_path)
        self._init_schema()

    def close(self) -> None:
        self.conn.close()

    def _init_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dim_retailer (
                retailer_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                retailer_name VARCHAR NOT NULL,
                currency VARCHAR NOT NULL,
                default_return_policy VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS dim_source_system (
                source_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                retailer_id VARCHAR NOT NULL,
                source_name VARCHAR NOT NULL,
                feed_type VARCHAR NOT NULL,
                grain_type VARCHAR NOT NULL,
                default_tax_mode VARCHAR NOT NULL,
                active_schema_version_id VARCHAR
            );
            CREATE TABLE IF NOT EXISTS dim_product (
                product_sk VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                canonical_sku VARCHAR NOT NULL,
                product_name VARCHAR,
                category VARCHAR,
                unit_of_measure VARCHAR NOT NULL,
                shelf_life_days INTEGER,
                lead_time_days INTEGER
            );
            CREATE TABLE IF NOT EXISTS dim_store (
                store_sk VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                retailer_id VARCHAR NOT NULL,
                store_code VARCHAR NOT NULL,
                store_name VARCHAR
            );
            CREATE TABLE IF NOT EXISTS meta_uploads (
                upload_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                source_id VARCHAR NOT NULL,
                file_name VARCHAR NOT NULL,
                file_sha256 VARCHAR NOT NULL,
                schema_version_id VARCHAR NOT NULL,
                raw_row_count INTEGER NOT NULL,
                status VARCHAR NOT NULL,
                uploaded_at VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS meta_schema_versions (
                schema_version_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                source_id VARCHAR NOT NULL,
                columns_json VARCHAR NOT NULL,
                drift_json VARCHAR NOT NULL,
                created_at VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS meta_mapping_decisions (
                mapping_version_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                source_id VARCHAR NOT NULL,
                schema_version_id VARCHAR NOT NULL,
                approved_by VARCHAR NOT NULL,
                tax_mode VARCHAR NOT NULL,
                unit_of_measure VARCHAR NOT NULL,
                mappings_json VARCHAR NOT NULL,
                approved_at VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS bronze_raw_files (
                upload_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                source_id VARCHAR NOT NULL,
                file_name VARCHAR NOT NULL,
                payload_json VARCHAR NOT NULL,
                ingested_at VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS silver_quarantine (
                quarantine_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                upload_id VARCHAR NOT NULL,
                row_number INTEGER NOT NULL,
                rule_id VARCHAR NOT NULL,
                reason VARCHAR NOT NULL,
                net_amt_raw DOUBLE NOT NULL,
                raw_payload VARCHAR NOT NULL,
                quarantined_at VARCHAR NOT NULL,
                review_status VARCHAR DEFAULT 'quarantined'
            );
            CREATE TABLE IF NOT EXISTS meta_quarantine_actions (
                action_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                quarantine_id VARCHAR NOT NULL,
                upload_id VARCHAR NOT NULL,
                original_rule_id VARCHAR NOT NULL,
                original_reason VARCHAR NOT NULL,
                decision VARCHAR NOT NULL,
                reason VARCHAR NOT NULL,
                decided_by VARCHAR NOT NULL,
                previous_status VARCHAR NOT NULL,
                resulting_status VARCHAR NOT NULL,
                decided_at VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS meta_reconciliation_runs (
                run_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                upload_id VARCHAR NOT NULL,
                bronze_rows INTEGER NOT NULL,
                silver_valid_rows INTEGER NOT NULL,
                quarantined_rows INTEGER NOT NULL,
                source_net_total DOUBLE NOT NULL,
                warehouse_net_total DOUBLE NOT NULL,
                quarantine_net_total DOUBLE NOT NULL,
                passed BOOLEAN NOT NULL,
                checked_at VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS meta_transformation_lineage (
                lineage_id VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                upload_id VARCHAR NOT NULL,
                mapping_version_id VARCHAR NOT NULL,
                source_column VARCHAR NOT NULL,
                target_table VARCHAR NOT NULL,
                target_column VARCHAR NOT NULL,
                metric_name VARCHAR,
                transformation_sql VARCHAR NOT NULL,
                recorded_at VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS fact_sales_txn (
                sale_sk VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                retailer_id VARCHAR NOT NULL,
                source_id VARCHAR NOT NULL,
                source_txn_id VARCHAR NOT NULL,
                line_fingerprint VARCHAR NOT NULL,
                store_sk VARCHAR NOT NULL,
                product_sk VARCHAR NOT NULL,
                business_date DATE NOT NULL,
                units_sold DOUBLE NOT NULL,
                units_returned DOUBLE NOT NULL,
                gross_sales_amt DOUBLE,
                discount_amt DOUBLE NOT NULL,
                tax_amt DOUBLE NOT NULL,
                tax_mode VARCHAR NOT NULL,
                net_sales_amt DOUBLE NOT NULL,
                unit_of_measure VARCHAR NOT NULL,
                upload_id VARCHAR NOT NULL,
                mapping_version_id VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS fact_sales_daily (
                daily_sk VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                retailer_id VARCHAR NOT NULL,
                source_id VARCHAR NOT NULL,
                store_sk VARCHAR NOT NULL,
                product_sk VARCHAR NOT NULL,
                business_date DATE NOT NULL,
                units_sold DOUBLE NOT NULL,
                units_returned DOUBLE NOT NULL,
                net_sales_amt DOUBLE NOT NULL,
                unit_of_measure VARCHAR NOT NULL,
                tax_mode VARCHAR NOT NULL,
                source_grain VARCHAR NOT NULL,
                upload_id VARCHAR NOT NULL
            );
            CREATE TABLE IF NOT EXISTS fact_inventory_obs (
                inv_sk VARCHAR PRIMARY KEY,
                tenant_id VARCHAR NOT NULL,
                retailer_id VARCHAR NOT NULL,
                source_id VARCHAR NOT NULL,
                store_sk VARCHAR NOT NULL,
                product_sk VARCHAR NOT NULL,
                snapshot_ts VARCHAR NOT NULL,
                reporting_date DATE NOT NULL,
                snapshot_timing VARCHAR NOT NULL,
                location_level VARCHAR NOT NULL,
                stock_on_hand DOUBLE NOT NULL,
                inbound_qty DOUBLE NOT NULL,
                inbound_status VARCHAR NOT NULL,
                time_granularity VARCHAR NOT NULL,
                is_stockout BOOLEAN,
                stockout_hours DOUBLE,
                upload_id VARCHAR NOT NULL
            );
            """
        )
        # Lightweight forward migration for pre-v2 DuckDB files that used line_no instead of line_fingerprint
        cols = {row[1] for row in self.conn.execute("PRAGMA table_info('fact_sales_txn')").fetchall()}
        if "line_fingerprint" not in cols:
            self.conn.execute("ALTER TABLE fact_sales_txn ADD COLUMN line_fingerprint VARCHAR DEFAULT 'legacy#1';")
            if "line_no" in cols:
                self.conn.execute("UPDATE fact_sales_txn SET line_fingerprint = 'legacy#' || CAST(line_no AS VARCHAR);")
        qcols = {row[1] for row in self.conn.execute("PRAGMA table_info('silver_quarantine')").fetchall()}
        if "review_status" not in qcols:
            self.conn.execute("ALTER TABLE silver_quarantine ADD COLUMN review_status VARCHAR DEFAULT 'quarantined';")

    @staticmethod
    def _require_tenant(tenant_id: str) -> str:
        if not tenant_id or not tenant_id.strip():
            raise ValueError("tenant_id is required for all warehouse operations.")
        return tenant_id.strip()

    def register_retailer_and_source(
        self,
        tenant_id: str,
        retailer_id: str,
        retailer_name: str,
        source_id: str,
        source_name: str,
        grain_type: str = "transaction",
        feed_type: str = "sales",
        default_tax_mode: str = "unknown",
        currency: str = "INR",
    ) -> None:
        tid = self._require_tenant(tenant_id)
        self.conn.execute(
            "INSERT OR IGNORE INTO dim_retailer VALUES (?, ?, ?, ?, 'deduct_returns')",
            [retailer_id, tid, retailer_name, currency],
        )
        self.conn.execute(
            "INSERT OR IGNORE INTO dim_source_system VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            [source_id, tid, retailer_id, source_name, feed_type, grain_type, default_tax_mode],
        )

    def detect_schema_drift(
        self, tenant_id: str, source_id: str, columns_with_dtypes: dict[str, str]
    ) -> DriftReport:
        tid = self._require_tenant(tenant_id)
        prev = self.conn.execute(
            """
            SELECT schema_version_id, columns_json
            FROM meta_schema_versions
            WHERE tenant_id = ? AND source_id = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            [tid, source_id],
        ).fetchone()

        schema_version_id = f"sv_{uuid.uuid4().hex[:12]}"
        if prev is None:
            report = DriftReport(schema_version_id=schema_version_id, is_initial=True, has_drift=False)
            self.conn.execute(
                "INSERT INTO meta_schema_versions VALUES (?, ?, ?, ?, ?, ?)",
                [schema_version_id, tid, source_id, json.dumps(columns_with_dtypes), json.dumps(asdict(report)), _now_iso()],
            )
            self.conn.execute(
                "UPDATE dim_source_system SET active_schema_version_id = ? WHERE tenant_id = ? AND source_id = ?",
                [schema_version_id, tid, source_id],
            )
            return report

        prev_cols: dict[str, str] = json.loads(prev[1])
        prev_set = set(prev_cols.keys())
        curr_set = set(columns_with_dtypes.keys())
        new_cols = sorted(curr_set - prev_set)
        removed_cols = sorted(prev_set - curr_set)
        type_changed = [
            {"column": c, "old_dtype": prev_cols[c], "new_dtype": columns_with_dtypes[c]}
            for c in sorted(prev_set & curr_set)
            if prev_cols[c] != columns_with_dtypes[c]
        ]
        suspected_renames: list[dict[str, str]] = []
        if len(new_cols) == 1 and len(removed_cols) == 1 and prev_cols[removed_cols[0]] == columns_with_dtypes[new_cols[0]]:
            suspected_renames.append({"from": removed_cols[0], "to": new_cols[0]})

        has_drift = bool(new_cols or removed_cols or type_changed)
        report = DriftReport(
            schema_version_id=schema_version_id if has_drift else prev[0],
            is_initial=False,
            has_drift=has_drift,
            new_columns=new_cols,
            removed_columns=removed_cols,
            type_changed_columns=type_changed,
            suspected_renames=suspected_renames,
        )
        if has_drift:
            self.conn.execute(
                "INSERT INTO meta_schema_versions VALUES (?, ?, ?, ?, ?, ?)",
                [schema_version_id, tid, source_id, json.dumps(columns_with_dtypes), json.dumps(asdict(report)), _now_iso()],
            )
        return report

    def save_approved_mapping(
        self,
        tenant_id: str,
        source_id: str,
        schema_version_id: str,
        approved_by: str,
        mappings: dict[str, str],
        tax_mode: str,
        unit_of_measure: str = "pcs",
    ) -> str:
        tid = self._require_tenant(tenant_id)
        mapping_version_id = f"mv_{uuid.uuid4().hex[:12]}"
        self.conn.execute(
            "INSERT INTO meta_mapping_decisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [mapping_version_id, tid, source_id, schema_version_id, approved_by, tax_mode, unit_of_measure, json.dumps(mappings), _now_iso()],
        )
        self.conn.execute(
            "UPDATE dim_source_system SET active_schema_version_id = ?, default_tax_mode = ? WHERE tenant_id = ? AND source_id = ?",
            [schema_version_id, tax_mode, tid, source_id],
        )
        return mapping_version_id

    def ingest_sales(
        self,
        tenant_id: str,
        retailer_id: str,
        source_id: str,
        file_name: str,
        file_sha256: str,
        df: pd.DataFrame,
        col_to_canonical: dict[str, str],
        mapping_version_id: str,
        tax_mode: str,
        unit_of_measure: str = "pcs",
        grain_type: str = "transaction",
        allow_drift_override: bool = False,
    ) -> IngestResult:
        """Bronze -> Silver -> Gold sales ingestion with order-independent identity & independent DB reconciliation."""
        tid = self._require_tenant(tenant_id)

        # Level 1 Idempotency: exact file hash for this tenant + source
        dup_file = self.conn.execute(
            "SELECT upload_id FROM meta_uploads WHERE tenant_id = ? AND source_id = ? AND file_sha256 = ? AND status = 'loaded'",
            [tid, source_id, file_sha256],
        ).fetchone()
        if dup_file is not None:
            return IngestResult(
                upload_id=dup_file[0],
                status="duplicate_file_skipped",
                bronze_rows=len(df),
                silver_valid_rows=0,
                quarantined_rows=0,
                source_net_total=0.0,
                warehouse_net_total=0.0,
                quarantine_net_total=0.0,
                reconciliation_passed=True,
                message=f"File '{file_name}' already ingested as upload {dup_file[0]} (SHA-256 match). Skipped cleanly.",
            )

        if tax_mode not in {"inclusive", "exclusive"}:
            return IngestResult(
                upload_id="",
                status="blocked_tax_unknown",
                bronze_rows=len(df),
                silver_valid_rows=0,
                quarantined_rows=0,
                source_net_total=0.0,
                warehouse_net_total=0.0,
                quarantine_net_total=0.0,
                reconciliation_passed=False,
                message="Blocked: tax_mode is 'unknown'. Confirm whether amounts include or exclude tax before calculating net sales.",
            )

        dtypes_map = {str(c): str(df[c].dtype) for c in df.columns}
        drift = self.detect_schema_drift(tid, source_id, dtypes_map)
        if drift.has_drift and not allow_drift_override:
            return IngestResult(
                upload_id="",
                status="blocked_drift",
                bronze_rows=len(df),
                silver_valid_rows=0,
                quarantined_rows=0,
                source_net_total=0.0,
                warehouse_net_total=0.0,
                quarantine_net_total=0.0,
                reconciliation_passed=False,
                drift_report=drift,
                message="Schema drift detected. Review and approve updated column mappings before loading.",
            )

        upload_id = f"up_{uuid.uuid4().hex[:12]}"
        canon_to_src = {canon: src for src, canon in col_to_canonical.items() if canon and canon != "unmapped_ignore"}
        has_txn_col = "source_txn_id" in canon_to_src

        amt_col = canon_to_src.get("net_sales_amt") or canon_to_src.get("gross_sales_amt")
        qty_col = canon_to_src.get("units_sold")
        price_col = canon_to_src.get("unit_price")
        date_col = canon_to_src.get("business_date")
        sku_col = canon_to_src.get("product_id")
        store_col = canon_to_src.get("store_id")
        name_col = canon_to_src.get("product_name")
        cat_col = canon_to_src.get("category")
        txn_col = canon_to_src.get("source_txn_id")
        disc_col = canon_to_src.get("discount_amt")
        tax_col = canon_to_src.get("tax_amt")
        uom_col = canon_to_src.get("unit_of_measure")

        # Load existing row-order-independent identities from persisted Gold tables
        existing_txn_fps: set[tuple[str, str]] = set()
        if grain_type == "transaction" and has_txn_col:
            rows = self.conn.execute(
                "SELECT source_txn_id, line_fingerprint FROM fact_sales_txn WHERE tenant_id = ? AND source_id = ?",
                [tid, source_id],
            ).fetchall()
            existing_txn_fps = {(r[0], r[1]) for r in rows}

        existing_daily_keys: set[str] = set()
        if grain_type == "daily":
            drows = self.conn.execute(
                "SELECT daily_sk FROM fact_sales_daily WHERE tenant_id = ? AND source_id = ?",
                [tid, source_id],
            ).fetchall()
            existing_daily_keys = {r[0] for r in drows}

        seen_txn_fps: set[tuple[str, str]] = set()
        seen_composite: set[tuple[str, str, str, str]] = set()
        seen_daily_keys: set[str] = set()
        # Occurrence counter per (txn_id, content_signature) so identical lines on same invoice remain distinct
        # while shuffled row order produces the exact same fingerprints!
        content_occ_counter: dict[tuple[str, str], int] = {}

        valid_txn_rows: list[tuple[Any, ...]] = []
        valid_daily_rows: list[tuple[Any, ...]] = []
        quarantine_rows: list[tuple[Any, ...]] = []
        identical_line_reviews: list[dict[str, Any]] = []
        new_stores: dict[str, tuple[Any, ...]] = {}
        new_products: dict[str, tuple[Any, ...]] = {}

        source_net_total = 0.0

        def _q(row_num: int, rule_id: str, reason: str, amt: float, payload: str) -> None:
            quarantine_rows.append(
                (f"q_{uuid.uuid4().hex[:12]}", tid, upload_id, row_num, rule_id, reason, amt, payload, _now_iso(), "quarantined")
            )

        for idx, row in df.iterrows():
            raw_json = row.to_json(date_format="iso")
            raw_amt = 0.0
            try:
                if amt_col and pd.notna(row.get(amt_col)):
                    raw_amt = float(row[amt_col])
                elif qty_col and price_col and pd.notna(row.get(qty_col)) and pd.notna(row.get(price_col)):
                    raw_amt = float(row[qty_col]) * float(row[price_col])
            except (TypeError, ValueError):
                raw_amt = 0.0
            source_net_total += raw_amt
            row_num = int(idx) + 1

            if not date_col or pd.isna(row.get(date_col)):
                _q(row_num, "DQ_MISSING_DATE", "Missing business_date", raw_amt, raw_json)
                continue
            parsed_dt = pd.to_datetime(row.get(date_col), errors="coerce", dayfirst=False)
            if pd.isna(parsed_dt):
                parsed_dt = pd.to_datetime(row.get(date_col), errors="coerce", dayfirst=True)
            if pd.isna(parsed_dt):
                _q(row_num, "DQ_INVALID_DATE", f"Unparseable date value: '{row.get(date_col)}'", raw_amt, raw_json)
                continue
            bdate = parsed_dt.date()

            if not sku_col or pd.isna(row.get(sku_col)) or str(row.get(sku_col)).strip() == "":
                _q(row_num, "DQ_MISSING_SKU", "Missing product_id / SKU", raw_amt, raw_json)
                continue
            sku_val = str(row.get(sku_col)).strip()

            try:
                qty_raw = float(row[qty_col]) if qty_col and pd.notna(row.get(qty_col)) else None
            except (TypeError, ValueError):
                qty_raw = None
            if qty_raw is None:
                _q(row_num, "DQ_INVALID_QTY", "Missing or non-numeric quantity", raw_amt, raw_json)
                continue

            if amt_col:
                try:
                    net_amt = float(row[amt_col])
                except (TypeError, ValueError):
                    _q(row_num, "DQ_INVALID_AMOUNT", f"Non-numeric sales amount: '{row.get(amt_col)}'", raw_amt, raw_json)
                    continue
            elif qty_raw is not None and price_col and pd.notna(row.get(price_col)):
                try:
                    net_amt = qty_raw * float(row[price_col])
                except (TypeError, ValueError):
                    _q(row_num, "DQ_INVALID_PRICE", f"Non-numeric unit_price: '{row.get(price_col)}'", raw_amt, raw_json)
                    continue
            else:
                _q(row_num, "DQ_MISSING_AMOUNT", "No sales amount or unit_price available", raw_amt, raw_json)
                continue

            row_uom = str(row[uom_col]).strip().lower() if uom_col and pd.notna(row.get(uom_col)) else unit_of_measure.lower()
            if row_uom != unit_of_measure.lower():
                _q(row_num, "DQ_UNIT_MISMATCH", f"Unit '{row_uom}' conflicts with source unit '{unit_of_measure}'", raw_amt, raw_json)
                continue

            try:
                disc_val = float(row[disc_col]) if disc_col and pd.notna(row.get(disc_col)) else 0.0
            except (TypeError, ValueError):
                _q(row_num, "DQ_INVALID_DISCOUNT", f"Non-numeric discount_amt: '{row.get(disc_col)}'", raw_amt, raw_json)
                continue
            try:
                tax_val = float(row[tax_col]) if tax_col and pd.notna(row.get(tax_col)) else 0.0
            except (TypeError, ValueError):
                _q(row_num, "DQ_INVALID_TAX", f"Non-numeric tax_amt: '{row.get(tax_col)}'", raw_amt, raw_json)
                continue

            store_code = str(row[store_col]).strip() if store_col and pd.notna(row.get(store_col)) else "DEFAULT_STORE"
            store_sk = _stable_id(tid, retailer_id, store_code)
            product_sk = _stable_id(tid, sku_val)
            prod_name = str(row[name_col]).strip() if name_col and pd.notna(row.get(name_col)) else None
            cat_name = str(row[cat_col]).strip() if cat_col and pd.notna(row.get(cat_col)) else None

            new_stores[store_sk] = (store_sk, tid, retailer_id, store_code, store_code)
            new_products[product_sk] = (product_sk, tid, sku_val, prod_name, cat_name, row_uom, None, None)

            units_sold = max(0.0, qty_raw)
            units_returned = abs(qty_raw) if qty_raw < 0 else 0.0

            if grain_type == "transaction":
                if has_txn_col and pd.notna(row.get(txn_col)):
                    txn_id = str(row[txn_col]).strip()
                    # Row-order-independent content signature!
                    content_sig = _stable_id(
                        store_code,
                        sku_val,
                        str(bdate),
                        f"{units_sold:.4f}",
                        f"{units_returned:.4f}",
                        f"{net_amt:.4f}",
                        row_uom,
                    )
                    occ = content_occ_counter.get((txn_id, content_sig), 0) + 1
                    content_occ_counter[(txn_id, content_sig)] = occ
                    line_fp = f"{content_sig}#{occ}"
                    if (txn_id, line_fp) in existing_txn_fps or (txn_id, line_fp) in seen_txn_fps:
                        _q(row_num, "DQ_DUPLICATE_TXN", f"Duplicate transaction line ({txn_id}, fp={line_fp})", raw_amt, raw_json)
                        continue
                    if occ > 1:
                        identical_line_reviews.append(
                            {
                                "source_txn_id": txn_id,
                                "product_id": sku_val,
                                "store_id": store_code,
                                "business_date": str(bdate),
                                "units_sold": units_sold,
                                "net_sales_amt": net_amt,
                                "occurrence": occ,
                            }
                        )
                    seen_txn_fps.add((txn_id, line_fp))
                else:
                    comp = (store_code, sku_val, str(bdate), f"{qty_raw:.4f}:{net_amt:.4f}")
                    if comp in seen_composite:
                        _q(row_num, "DQ_SUSPECTED_DUPLICATE", "Suspected duplicate row (no source_txn_id provided)", raw_amt, raw_json)
                        continue
                    seen_composite.add(comp)
                    txn_id = f"NOID_{upload_id}_{idx}"
                    line_fp = _stable_id(store_code, sku_val, str(bdate), f"{qty_raw:.4f}", f"{net_amt:.4f}")

                sale_sk = _stable_id(tid, source_id, txn_id, line_fp)
                valid_txn_rows.append(
                    (
                        sale_sk,
                        tid,
                        retailer_id,
                        source_id,
                        txn_id,
                        line_fp,
                        store_sk,
                        product_sk,
                        bdate,
                        units_sold,
                        units_returned,
                        net_amt + disc_val,
                        disc_val,
                        tax_val,
                        tax_mode,
                        net_amt,
                        row_uom,
                        upload_id,
                        mapping_version_id,
                    )
                )
            else:
                daily_sk = _stable_id(tid, source_id, store_sk, product_sk, str(bdate))
                if daily_sk in existing_daily_keys or daily_sk in seen_daily_keys:
                    _q(row_num, "DQ_DUPLICATE_DAILY", f"Duplicate daily record for ({store_code}, {sku_val}, {bdate})", raw_amt, raw_json)
                    continue
                seen_daily_keys.add(daily_sk)
                valid_daily_rows.append(
                    (
                        daily_sk,
                        tid,
                        retailer_id,
                        source_id,
                        store_sk,
                        product_sk,
                        bdate,
                        units_sold,
                        units_returned,
                        net_amt,
                        row_uom,
                        tax_mode,
                        "daily_summary",
                        upload_id,
                    )
                )

        # Atomic DB write + Independent DB reconciliation query
        self.conn.execute("BEGIN TRANSACTION")
        try:
            self.conn.execute(
                "INSERT INTO bronze_raw_files VALUES (?, ?, ?, ?, ?, ?)",
                [upload_id, tid, source_id, file_name, df.head(5000).to_json(orient="records", date_format="iso"), _now_iso()],
            )
            if new_stores:
                self.conn.executemany("INSERT OR IGNORE INTO dim_store VALUES (?, ?, ?, ?, ?)", list(new_stores.values()))
            if new_products:
                self.conn.executemany(
                    "INSERT OR IGNORE INTO dim_product VALUES (?, ?, ?, ?, ?, ?, ?, ?)", list(new_products.values())
                )
            if quarantine_rows:
                self.conn.executemany(
                    "INSERT INTO silver_quarantine VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    quarantine_rows,
                )
            if valid_txn_rows:
                self.conn.executemany(
                    """
                    INSERT INTO fact_sales_txn (
                        sale_sk, tenant_id, retailer_id, source_id, source_txn_id, line_fingerprint,
                        store_sk, product_sk, business_date, units_sold, units_returned,
                        gross_sales_amt, discount_amt, tax_amt, tax_mode, net_sales_amt,
                        unit_of_measure, upload_id, mapping_version_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    valid_txn_rows,
                )
                self.conn.execute(
                    "DELETE FROM fact_sales_daily WHERE tenant_id = ? AND source_id = ? AND source_grain = 'aggregated_from_txn'",
                    [tid, source_id],
                )
                self.conn.execute(
                    """
                    INSERT INTO fact_sales_daily
                    SELECT
                        md5(tenant_id || '|' || source_id || '|' || store_sk || '|' || product_sk || '|' || CAST(business_date AS VARCHAR)),
                        tenant_id,
                        retailer_id,
                        source_id,
                        store_sk,
                        product_sk,
                        business_date,
                        SUM(units_sold),
                        SUM(units_returned),
                        SUM(net_sales_amt),
                        MIN(unit_of_measure),
                        MIN(tax_mode),
                        'aggregated_from_txn',
                        MAX(upload_id)
                    FROM fact_sales_txn
                    WHERE tenant_id = ? AND source_id = ?
                    GROUP BY tenant_id, retailer_id, source_id, store_sk, product_sk, business_date
                    """,
                    [tid, source_id],
                )
            if valid_daily_rows:
                self.conn.executemany(
                    "INSERT INTO fact_sales_daily VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    valid_daily_rows,
                )

            # Independent DB verification query against persisted tables for this upload_id
            if grain_type == "transaction":
                db_valid_row = self.conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(net_sales_amt), 0.0) FROM fact_sales_txn WHERE tenant_id = ? AND upload_id = ?",
                    [tid, upload_id],
                ).fetchone()
            else:
                db_valid_row = self.conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(net_sales_amt), 0.0) FROM fact_sales_daily WHERE tenant_id = ? AND upload_id = ? AND source_grain = 'daily_summary'",
                    [tid, upload_id],
                ).fetchone()

            db_quar_row = self.conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(net_amt_raw), 0.0) FROM silver_quarantine WHERE tenant_id = ? AND upload_id = ?",
                [tid, upload_id],
            ).fetchone()

            db_valid_count = int(db_valid_row[0])
            db_valid_total = float(db_valid_row[1])
            db_quar_count = int(db_quar_row[0])
            db_quar_total = float(db_quar_row[1])

            passed = (len(df) == db_valid_count + db_quar_count) and (
                abs(source_net_total - (db_valid_total + db_quar_total)) <= 0.01
            )

            self.conn.execute(
                "INSERT INTO meta_uploads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [upload_id, tid, source_id, file_name, file_sha256, drift.schema_version_id, len(df), "loaded", _now_iso()],
            )
            self.conn.execute(
                "INSERT INTO meta_reconciliation_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    f"rec_{uuid.uuid4().hex[:12]}",
                    tid,
                    upload_id,
                    len(df),
                    db_valid_count,
                    db_quar_count,
                    round(source_net_total, 4),
                    round(db_valid_total, 4),
                    round(db_quar_total, 4),
                    passed,
                    _now_iso(),
                ],
            )

            target_tbl = "fact_sales_txn" if grain_type == "transaction" else "fact_sales_daily"
            for src_c, canon_c in col_to_canonical.items():
                if canon_c == "unmapped_ignore":
                    continue
                metric_name = {
                    "net_sales_amt": "Net Sales & ASP",
                    "gross_sales_amt": "Gross Sales",
                    "units_sold": "Units Sold & ASP",
                }.get(canon_c)
                self.conn.execute(
                    "INSERT INTO meta_transformation_lineage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        f"lin_{uuid.uuid4().hex[:12]}",
                        tid,
                        upload_id,
                        mapping_version_id,
                        src_c,
                        target_tbl,
                        canon_c,
                        metric_name,
                        f"CAST({src_c} AS canonical.{canon_c}) WHERE tax_mode='{tax_mode}'",
                        _now_iso(),
                    ],
                )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

        warnings: list[str] = []
        if identical_line_reviews:
            warnings.append(
                f"{len(identical_line_reviews)} identical receipt line(s) were preserved within this upload for review "
                "(re-uploading the same file later is still deduplicated)."
            )

        return IngestResult(
            upload_id=upload_id,
            status="loaded",
            bronze_rows=len(df),
            silver_valid_rows=db_valid_count,
            quarantined_rows=db_quar_count,
            source_net_total=round(source_net_total, 4),
            warehouse_net_total=round(db_valid_total, 4),
            quarantine_net_total=round(db_quar_total, 4),
            reconciliation_passed=passed,
            drift_report=drift,
            message="Loaded & independently reconciled against persisted DB rows." if passed else "Reconciliation mismatch detected.",
            warnings=warnings,
            identical_line_reviews=identical_line_reviews,
        )

    def ingest_inventory_validated(
        self,
        tenant_id: str,
        retailer_id: str,
        source_id: str,
        file_name: str,
        file_sha256: str,
        df: pd.DataFrame,
        col_to_canonical: dict[str, str],
        mapping_version_id: str,
        snapshot_timing: str,
        location_level: str,
        time_granularity: str,
        inbound_status: str = "none",
        unit_of_measure: str = "pcs",
        allow_drift_override: bool = False,
    ) -> IngestResult:
        """Validated Bronze -> Silver -> Gold inventory snapshot ingestion with 2-level idempotency & reconciliation."""
        tid = self._require_tenant(tenant_id)
        if snapshot_timing not in {"opening", "closing", "intraday"}:
            raise ValueError("snapshot_timing must be 'opening', 'closing', or 'intraday'")
        if location_level not in {"store", "warehouse"}:
            raise ValueError("location_level must be 'store' or 'warehouse'")
        if time_granularity not in {"hourly", "daily", "snapshot_only"}:
            raise ValueError("time_granularity must be 'hourly', 'daily', or 'snapshot_only'")

        # Level 1 idempotency: exact file hash for this tenant + source
        dup_file = self.conn.execute(
            "SELECT upload_id FROM meta_uploads WHERE tenant_id = ? AND source_id = ? AND file_sha256 = ? AND status = 'loaded'",
            [tid, source_id, file_sha256],
        ).fetchone()
        if dup_file is not None:
            return IngestResult(
                upload_id=dup_file[0],
                status="duplicate_file_skipped",
                bronze_rows=len(df),
                silver_valid_rows=0,
                quarantined_rows=0,
                source_net_total=0.0,
                warehouse_net_total=0.0,
                quarantine_net_total=0.0,
                reconciliation_passed=True,
                message=f"Inventory file '{file_name}' already ingested as upload {dup_file[0]} (SHA-256 match). Skipped cleanly.",
            )

        dtypes_map = {str(c): str(df[c].dtype) for c in df.columns}
        drift = self.detect_schema_drift(tid, source_id, dtypes_map)
        if drift.has_drift and not allow_drift_override:
            return IngestResult(
                upload_id="",
                status="blocked_drift",
                bronze_rows=len(df),
                silver_valid_rows=0,
                quarantined_rows=0,
                source_net_total=0.0,
                warehouse_net_total=0.0,
                quarantine_net_total=0.0,
                reconciliation_passed=False,
                drift_report=drift,
                message="Schema drift detected on inventory feed. Review and approve updated column mappings.",
            )

        canon_to_src = {canon: src for src, canon in col_to_canonical.items() if canon and canon != "unmapped_ignore"}
        sku_col = canon_to_src.get("product_id")
        store_col = canon_to_src.get("store_id")
        date_col = canon_to_src.get("business_date")
        soh_col = canon_to_src.get("stock_on_hand")
        inb_col = canon_to_src.get("inbound_qty")
        oos_col = canon_to_src.get("is_stockout")
        uom_col = canon_to_src.get("unit_of_measure")

        existing_keys = {
            r[0]
            for r in self.conn.execute(
                "SELECT inv_sk FROM fact_inventory_obs WHERE tenant_id = ? AND source_id = ?",
                [tid, source_id],
            ).fetchall()
        }
        seen_keys: set[str] = set()
        upload_id = f"inv_{uuid.uuid4().hex[:12]}"
        valid_rows: list[tuple[Any, ...]] = []
        quarantine_rows: list[tuple[Any, ...]] = []
        new_stores: dict[str, tuple[Any, ...]] = {}
        new_products: dict[str, tuple[Any, ...]] = {}
        source_soh_total = 0.0

        def _q_inv(row_num: int, rule_id: str, reason: str, soh_val: float, payload: str) -> None:
            quarantine_rows.append(
                (f"q_{uuid.uuid4().hex[:12]}", tid, upload_id, row_num, rule_id, reason, soh_val, payload, _now_iso(), "quarantined")
            )

        for idx, row in df.iterrows():
            raw_json = row.to_json(date_format="iso")
            raw_soh = 0.0
            try:
                if soh_col and pd.notna(row.get(soh_col)):
                    raw_soh = float(row[soh_col])
            except (TypeError, ValueError):
                raw_soh = 0.0
            source_soh_total += raw_soh
            row_num = int(idx) + 1

            if not sku_col or pd.isna(row.get(sku_col)) or str(row.get(sku_col)).strip() == "":
                _q_inv(row_num, "DQ_MISSING_SKU", "Missing product_id / SKU", raw_soh, raw_json)
                continue
            sku_val = str(row[sku_col]).strip()

            if not date_col or pd.isna(row.get(date_col)):
                _q_inv(row_num, "DQ_MISSING_DATE", "Missing snapshot timestamp / date", raw_soh, raw_json)
                continue
            dt_val = pd.to_datetime(row.get(date_col), errors="coerce")
            if pd.isna(dt_val):
                dt_val = pd.to_datetime(row.get(date_col), errors="coerce", dayfirst=True)
            if pd.isna(dt_val):
                _q_inv(row_num, "DQ_INVALID_DATE", f"Unparseable snapshot timestamp: '{row.get(date_col)}'", raw_soh, raw_json)
                continue

            # Missing stock MUST NOT be interpreted as zero!
            if not soh_col or pd.isna(row.get(soh_col)) or str(row.get(soh_col)).strip() == "":
                _q_inv(row_num, "DQ_MISSING_STOCK", "Missing stock_on_hand (never coerced to 0)", raw_soh, raw_json)
                continue
            try:
                soh = float(row[soh_col])
            except (TypeError, ValueError):
                _q_inv(row_num, "DQ_INVALID_STOCK", f"Non-numeric stock_on_hand: '{row.get(soh_col)}'", raw_soh, raw_json)
                continue
            if soh < 0:
                _q_inv(row_num, "DQ_NEGATIVE_STOCK", f"Negative stock_on_hand ({soh}) requires adjustment review", raw_soh, raw_json)
                continue

            row_uom = str(row[uom_col]).strip().lower() if uom_col and pd.notna(row.get(uom_col)) else unit_of_measure.lower()
            if row_uom != unit_of_measure.lower():
                _q_inv(row_num, "DQ_UNIT_MISMATCH", f"Inventory unit '{row_uom}' conflicts with source unit '{unit_of_measure}'", raw_soh, raw_json)
                continue

            store_code = str(row[store_col]).strip() if store_col and pd.notna(row.get(store_col)) else "DEFAULT_STORE"
            store_sk = _stable_id(tid, retailer_id, store_code)
            product_sk = _stable_id(tid, sku_val)
            snap_ts = dt_val.isoformat()

            inv_sk = _stable_id(tid, source_id, store_sk, product_sk, snap_ts, location_level, snapshot_timing)
            if inv_sk in seen_keys:
                _q_inv(row_num, "DQ_DUPLICATE_INVENTORY", f"Ambiguous intra-file duplicate snapshot ({store_code}, {sku_val}, {snap_ts}, {location_level}, {snapshot_timing})", raw_soh, raw_json)
                continue
            if inv_sk in existing_keys:
                _q_inv(row_num, "DQ_DUPLICATE_INVENTORY", f"Duplicate inventory snapshot already stored ({store_code}, {sku_val}, {snap_ts}, {location_level}, {snapshot_timing})", raw_soh, raw_json)
                continue
            seen_keys.add(inv_sk)

            inbound = 0.0
            if inb_col and pd.notna(row.get(inb_col)):
                try:
                    inbound = float(row[inb_col])
                except (TypeError, ValueError):
                    inbound = 0.0
            is_oos = bool(int(row[oos_col])) if oos_col and pd.notna(row.get(oos_col)) else (soh <= 0)
            stockout_hrs = float(row["stockout_hours"]) if time_granularity == "hourly" and "stockout_hours" in df.columns and pd.notna(row.get("stockout_hours")) else None

            new_stores[store_sk] = (store_sk, tid, retailer_id, store_code, store_code)
            new_products[product_sk] = (product_sk, tid, sku_val, None, None, row_uom, None, None)
            valid_rows.append(
                (
                    inv_sk,
                    tid,
                    retailer_id,
                    source_id,
                    store_sk,
                    product_sk,
                    snap_ts,
                    dt_val.date(),
                    snapshot_timing,
                    location_level,
                    soh,
                    inbound,
                    inbound_status,
                    time_granularity,
                    is_oos,
                    stockout_hrs,
                    upload_id,
                )
            )

        self.conn.execute("BEGIN TRANSACTION")
        try:
            self.conn.execute(
                "INSERT INTO bronze_raw_files VALUES (?, ?, ?, ?, ?, ?)",
                [upload_id, tid, source_id, file_name, df.head(5000).to_json(orient="records", date_format="iso"), _now_iso()],
            )
            if new_stores:
                self.conn.executemany("INSERT OR IGNORE INTO dim_store VALUES (?, ?, ?, ?, ?)", list(new_stores.values()))
            if new_products:
                self.conn.executemany(
                    "INSERT OR IGNORE INTO dim_product VALUES (?, ?, ?, ?, ?, ?, ?, ?)", list(new_products.values())
                )
            if quarantine_rows:
                self.conn.executemany(
                    "INSERT INTO silver_quarantine VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", quarantine_rows
                )
            if valid_rows:
                self.conn.executemany(
                    "INSERT INTO fact_inventory_obs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    valid_rows,
                )

            db_valid = self.conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(stock_on_hand), 0.0) FROM fact_inventory_obs WHERE tenant_id = ? AND upload_id = ?",
                [tid, upload_id],
            ).fetchone()
            db_quar = self.conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(net_amt_raw), 0.0) FROM silver_quarantine WHERE tenant_id = ? AND upload_id = ?",
                [tid, upload_id],
            ).fetchone()

            v_cnt, v_tot = int(db_valid[0]), float(db_valid[1])
            q_cnt, q_tot = int(db_quar[0]), float(db_quar[1])
            passed = (len(df) == v_cnt + q_cnt) and (abs(source_soh_total - (v_tot + q_tot)) <= 0.01)

            self.conn.execute(
                "INSERT INTO meta_uploads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [upload_id, tid, source_id, file_name, file_sha256, drift.schema_version_id, len(df), "loaded", _now_iso()],
            )
            self.conn.execute(
                "INSERT INTO meta_reconciliation_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [f"rec_{uuid.uuid4().hex[:12]}", tid, upload_id, len(df), v_cnt, q_cnt, round(source_soh_total, 4), round(v_tot, 4), round(q_tot, 4), passed, _now_iso()],
            )
            for src_c, canon_c in col_to_canonical.items():
                if canon_c == "unmapped_ignore":
                    continue
                self.conn.execute(
                    "INSERT INTO meta_transformation_lineage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        f"lin_{uuid.uuid4().hex[:12]}",
                        tid,
                        upload_id,
                        mapping_version_id,
                        src_c,
                        "fact_inventory_obs",
                        canon_c,
                        "Stock Availability & Stockout Rate" if canon_c in {"stock_on_hand", "is_stockout"} else None,
                        f"CAST({src_c} AS inventory.{canon_c}) [{location_level}/{snapshot_timing}/{time_granularity}]",
                        _now_iso(),
                    ],
                )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

        return IngestResult(
            upload_id=upload_id,
            status="loaded",
            bronze_rows=len(df),
            silver_valid_rows=v_cnt,
            quarantined_rows=q_cnt,
            source_net_total=round(source_soh_total, 4),
            warehouse_net_total=round(v_tot, 4),
            quarantine_net_total=round(q_tot, 4),
            reconciliation_passed=passed,
            drift_report=drift,
            message="Inventory snapshot loaded & independently reconciled against persisted DB rows." if passed else "Inventory reconciliation mismatch.",
        )

    def ingest_inventory(
        self,
        tenant_id: str,
        retailer_id: str,
        source_id: str,
        df: pd.DataFrame,
        col_to_canonical: dict[str, str],
        snapshot_timing: str,
        location_level: str,
        time_granularity: str,
        inbound_status: str = "none",
    ) -> int:
        tid = self._require_tenant(tenant_id)
        if snapshot_timing not in {"opening", "closing", "intraday"}:
            raise ValueError("snapshot_timing must be 'opening', 'closing', or 'intraday'")
        if location_level not in {"store", "warehouse"}:
            raise ValueError("location_level must be 'store' or 'warehouse'")
        if time_granularity not in {"hourly", "daily", "snapshot_only"}:
            raise ValueError("time_granularity must be 'hourly', 'daily', or 'snapshot_only'")

        canon_to_src = {v: k for k, v in col_to_canonical.items() if v}
        upload_id = f"inv_{uuid.uuid4().hex[:12]}"
        rows_to_insert: list[tuple[Any, ...]] = []

        for idx, row in df.iterrows():
            sku = str(row[canon_to_src["product_id"]]).strip()
            store_code = str(row[canon_to_src["store_id"]]).strip() if "store_id" in canon_to_src else "DEFAULT_STORE"
            dt_val = pd.to_datetime(row[canon_to_src["business_date"]], errors="coerce")
            if pd.isna(dt_val):
                continue
            soh = float(row[canon_to_src["stock_on_hand"]])
            inbound = float(row[canon_to_src["inbound_qty"]]) if "inbound_qty" in canon_to_src and pd.notna(row.get(canon_to_src["inbound_qty"])) else 0.0
            is_oos = bool(int(row[canon_to_src["is_stockout"]])) if "is_stockout" in canon_to_src and pd.notna(row.get(canon_to_src["is_stockout"])) else (soh <= 0)
            stockout_hrs = float(row["stockout_hours"]) if time_granularity == "hourly" and "stockout_hours" in df.columns else None

            store_sk = _stable_id(tid, retailer_id, store_code)
            product_sk = _stable_id(tid, sku)
            self.conn.execute("INSERT OR IGNORE INTO dim_store VALUES (?, ?, ?, ?, ?)", [store_sk, tid, retailer_id, store_code, store_code])
            self.conn.execute("INSERT OR IGNORE INTO dim_product VALUES (?, ?, ?, NULL, NULL, 'pcs', NULL, NULL)", [product_sk, tid, sku])

            inv_sk = _stable_id(tid, source_id, store_sk, product_sk, str(dt_val), str(idx))
            rows_to_insert.append(
                (
                    inv_sk,
                    tid,
                    retailer_id,
                    source_id,
                    store_sk,
                    product_sk,
                    dt_val.isoformat(),
                    dt_val.date(),
                    snapshot_timing,
                    location_level,
                    soh,
                    inbound,
                    inbound_status,
                    time_granularity,
                    is_oos,
                    stockout_hrs,
                    upload_id,
                )
            )

        if rows_to_insert:
            self.conn.executemany(
                "INSERT OR REPLACE INTO fact_inventory_obs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows_to_insert,
            )
        return len(rows_to_insert)

    def record_quarantine_action(
        self,
        tenant_id: str,
        quarantine_id: str,
        decision: str,
        reason: str,
        decided_by: str,
    ) -> dict[str, Any]:
        """Record an auditable Data Health decision without deleting or promoting invalid records into KPIs."""
        tid = self._require_tenant(tenant_id)
        decision = decision.strip().lower()
        status_map = {
            "review": "under_review",
            "ignore": "ignored_exception",
            "resolve": "resolved_pending_reupload",
        }
        if decision not in status_map:
            raise ValueError("decision must be 'review', 'ignore', or 'resolve'")
        clean_reason = reason.strip()
        if decision in {"ignore", "resolve"} and not clean_reason:
            raise ValueError(f"A non-empty reason is required for '{decision}' actions.")

        row = self.conn.execute(
            """
            SELECT quarantine_id, upload_id, rule_id, reason, COALESCE(review_status, 'quarantined')
            FROM silver_quarantine
            WHERE tenant_id = ? AND quarantine_id = ?
            """,
            [tid, quarantine_id],
        ).fetchone()
        if row is None:
            raise KeyError(f"Quarantine record '{quarantine_id}' not found for tenant '{tid}'.")

        _, upload_id, orig_rule, orig_reason, prev_status = row
        new_status = status_map[decision]
        action_id = f"qa_{uuid.uuid4().hex[:12]}"
        decided_at = _now_iso()

        self.conn.execute("BEGIN TRANSACTION")
        try:
            self.conn.execute(
                "UPDATE silver_quarantine SET review_status = ? WHERE tenant_id = ? AND quarantine_id = ?",
                [new_status, tid, quarantine_id],
            )
            self.conn.execute(
                """
                INSERT INTO meta_quarantine_actions (
                    action_id, tenant_id, quarantine_id, upload_id, original_rule_id, original_reason,
                    decision, reason, decided_by, previous_status, resulting_status, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [action_id, tid, quarantine_id, upload_id, orig_rule, orig_reason, decision, clean_reason or "Kept under review", decided_by, prev_status, new_status, decided_at],
            )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

        return {
            "action_id": action_id,
            "quarantine_id": quarantine_id,
            "upload_id": upload_id,
            "original_rule_id": orig_rule,
            "original_reason": orig_reason,
            "decision": decision,
            "reason": clean_reason or "Kept under review",
            "decided_by": decided_by,
            "previous_status": prev_status,
            "resulting_status": new_status,
            "decided_at": decided_at,
            "eligible_for_kpis": False,
        }

    def get_quarantine_actions_df(self, tenant_id: str, quarantine_id: str | None = None) -> pd.DataFrame:
        tid = self._require_tenant(tenant_id)
        if quarantine_id:
            return self.conn.execute(
                "SELECT * FROM meta_quarantine_actions WHERE tenant_id = ? AND quarantine_id = ? ORDER BY decided_at DESC",
                [tid, quarantine_id],
            ).df()
        return self.conn.execute(
            "SELECT * FROM meta_quarantine_actions WHERE tenant_id = ? ORDER BY decided_at DESC",
            [tid],
        ).df()

    def get_quarantine_df(self, tenant_id: str, upload_id: str | None = None) -> pd.DataFrame:
        tid = self._require_tenant(tenant_id)
        if upload_id:
            return self.conn.execute(
                """
                SELECT q.*, u.file_name
                FROM silver_quarantine q
                LEFT JOIN meta_uploads u ON q.upload_id = u.upload_id AND q.tenant_id = u.tenant_id
                WHERE q.tenant_id = ? AND q.upload_id = ?
                ORDER BY q.row_number
                """,
                [tid, upload_id],
            ).df()
        return self.conn.execute(
            """
            SELECT q.*, u.file_name
            FROM silver_quarantine q
            LEFT JOIN meta_uploads u ON q.upload_id = u.upload_id AND q.tenant_id = u.tenant_id
            WHERE q.tenant_id = ?
            ORDER BY q.quarantined_at DESC
            """,
            [tid],
        ).df()

    def get_lineage_df(self, tenant_id: str) -> pd.DataFrame:
        tid = self._require_tenant(tenant_id)
        return self.conn.execute(
            """
            SELECT l.upload_id, u.file_name, u.uploaded_at, l.mapping_version_id,
                   l.source_column, l.target_table, l.target_column, l.metric_name,
                   l.transformation_sql, r.passed AS reconciliation_passed,
                   r.silver_valid_rows, r.quarantined_rows
            FROM meta_transformation_lineage l
            JOIN meta_uploads u ON l.upload_id = u.upload_id AND l.tenant_id = u.tenant_id
            LEFT JOIN meta_reconciliation_runs r ON l.upload_id = r.upload_id AND l.tenant_id = r.tenant_id
            WHERE l.tenant_id = ?
            ORDER BY u.uploaded_at DESC
            """,
            [tid],
        ).df()

    def get_retailer_currency(self, tenant_id: str, retailer_id: str | None = None) -> str:
        tid = self._require_tenant(tenant_id)
        if retailer_id:
            row = self.conn.execute(
                "SELECT currency FROM dim_retailer WHERE tenant_id = ? AND retailer_id = ?",
                [tid, retailer_id],
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT currency FROM dim_retailer WHERE tenant_id = ? LIMIT 1",
                [tid],
            ).fetchone()
        return str(row[0]) if row and row[0] else "INR"

    def get_sales_meta(self, tenant_id: str, retailer_id: str | None = None) -> list[tuple[str, str]]:
        tid = self._require_tenant(tenant_id)
        params: list[Any] = [tid]
        ret_filter = ""
        if retailer_id:
            ret_filter = " AND retailer_id = ?"
            params.append(retailer_id)
        rows = self.conn.execute(
            f"SELECT DISTINCT tax_mode, unit_of_measure FROM fact_sales_daily WHERE tenant_id = ? {ret_filter}",
            params,
        ).fetchall()
        return [(str(r[0]), str(r[1])) for r in rows]

    def get_reconciliation_stats(self, tenant_id: str) -> tuple[int, int]:
        tid = self._require_tenant(tenant_id)
        row = self.conn.execute(
            "SELECT COUNT(*), SUM(CASE WHEN passed THEN 0 ELSE 1 END) FROM meta_reconciliation_runs WHERE tenant_id = ?",
            [tid],
        ).fetchone()
        return int(row[0] or 0), int(row[1] or 0)

    def get_grain_overlap_count(self, tenant_id: str, retailer_id: str | None = None) -> int:
        tid = self._require_tenant(tenant_id)
        params: list[Any] = [tid]
        ret_filter = ""
        if retailer_id:
            ret_filter = " AND retailer_id = ?"
            params.append(retailer_id)
        row = self.conn.execute(
            f"""
            SELECT COUNT(*) FROM (
                SELECT retailer_id, business_date
                FROM fact_sales_daily
                WHERE tenant_id = ? {ret_filter}
                GROUP BY retailer_id, business_date
                HAVING COUNT(DISTINCT source_grain) > 1
            )
            """,
            params,
        ).fetchone()
        return int(row[0] or 0)

    def get_sales_totals(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> tuple[float, float, float, float]:
        tid = self._require_tenant(tenant_id)
        params: list[Any] = [tid]
        ret_filter = ""
        if retailer_id:
            ret_filter = " AND retailer_id = ?"
            params.append(retailer_id)
        row = self.conn.execute(
            f"""
            SELECT
                COALESCE(SUM(units_sold), 0.0),
                COALESCE(SUM(units_returned), 0.0),
                COALESCE(SUM(units_sold - units_returned), 0.0),
                COALESCE(SUM(net_sales_amt), 0.0)
            FROM fact_sales_daily
            WHERE tenant_id = ? {ret_filter}
            """,
            params,
        ).fetchone()
        return (float(row[0]), float(row[1]), float(row[2]), float(row[3]))

    def get_inventory_meta(self, tenant_id: str, retailer_id: str | None = None) -> list[tuple[str, str]]:
        tid = self._require_tenant(tenant_id)
        params: list[Any] = [tid]
        ret_filter = ""
        if retailer_id:
            ret_filter = " AND retailer_id = ?"
            params.append(retailer_id)
        rows = self.conn.execute(
            f"SELECT DISTINCT snapshot_timing, location_level FROM fact_inventory_obs WHERE tenant_id = ? {ret_filter}",
            params,
        ).fetchall()
        return [(str(r[0]), str(r[1])) for r in rows]

    def get_inventory_stockout_stats(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> tuple[int, int]:
        tid = self._require_tenant(tenant_id)
        params: list[Any] = [tid]
        ret_filter = ""
        if retailer_id:
            ret_filter = " AND retailer_id = ?"
            params.append(retailer_id)
        row = self.conn.execute(
            f"""
            SELECT COUNT(*), SUM(CASE WHEN is_stockout THEN 1 ELSE 0 END)
            FROM fact_inventory_obs
            WHERE tenant_id = ? {ret_filter} AND is_stockout IS NOT NULL
            """,
            params,
        ).fetchone()
        return int(row[0] or 0), int(row[1] or 0)

    def get_product_performance_df(
        self, tenant_id: str, retailer_id: str | None = None, limit: int = 15
    ) -> pd.DataFrame:
        tid = self._require_tenant(tenant_id)
        params: list[Any] = [tid]
        ret_filter = ""
        if retailer_id:
            ret_filter = " AND f.retailer_id = ?"
            params.append(retailer_id)
        params.append(limit)
        return self.conn.execute(
            f"""
            SELECT
                p.canonical_sku,
                COALESCE(MAX(p.product_name), p.canonical_sku) AS product_name,
                COALESCE(MAX(p.category), 'Uncategorized') AS category,
                SUM(f.units_sold) AS gross_units_sold,
                SUM(f.units_returned) AS units_returned,
                SUM(f.units_sold - f.units_returned) AS net_units,
                SUM(f.net_sales_amt) AS net_sales_amt,
                CASE WHEN SUM(f.units_sold - f.units_returned) > 0 THEN SUM(f.net_sales_amt) / SUM(f.units_sold - f.units_returned) ELSE NULL END AS asp
            FROM fact_sales_daily f
            JOIN dim_product p ON f.product_sk = p.product_sk AND f.tenant_id = p.tenant_id
            WHERE f.tenant_id = ? {ret_filter}
            GROUP BY p.canonical_sku
            ORDER BY net_sales_amt DESC
            LIMIT ?
            """,
            params,
        ).df()

    def get_daily_sales_trend_df(
        self, tenant_id: str, retailer_id: str | None = None
    ) -> pd.DataFrame:
        tid = self._require_tenant(tenant_id)
        params: list[Any] = [tid]
        ret_filter = ""
        if retailer_id:
            ret_filter = " AND retailer_id = ?"
            params.append(retailer_id)
        return self.conn.execute(
            f"""
            SELECT
                business_date,
                SUM(units_sold) AS gross_units_sold,
                SUM(units_returned) AS units_returned,
                SUM(net_sales_amt) AS net_sales_amt
            FROM fact_sales_daily
            WHERE tenant_id = ? {ret_filter}
            GROUP BY business_date
            ORDER BY business_date
            """,
            params,
        ).df()
