"""FastAPI service exposing token-authenticated, tenant-isolated onboarding, reconciliation, lineage, and KPIs."""

from __future__ import annotations

import hashlib
import io
import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src.analytics.kpis import compute_kpi_summary, get_daily_sales_trend, get_product_performance
from src.analytics.qa_engine import answer_business_question
from src.api.auth import AuthContext, issue_token, set_revocation_backend, verify_token
from src.forecasting.replenishment import compute_replenishment
from src.matching.canonical import CANONICAL_FIELDS
from src.matching.matchers import HybridMatcher
from src.profiler.profile import profile_dataframe
from src.warehouse.engine import RetailWarehouse
from src.warehouse.factory import create_warehouse_from_env


class RegisterSourceRequest(BaseModel):
    retailer_id: str
    retailer_name: str
    source_id: str
    source_name: str
    grain_type: str = "transaction"
    default_tax_mode: str = "unknown"
    currency: str = "INR"


class ApproveAndLoadRequest(BaseModel):
    staging_id: str
    retailer_id: str
    source_id: str
    mappings: dict[str, str]
    tax_mode: str = "unknown"
    unit_of_measure: str = "pcs"
    grain_type: str = "transaction"  # 'transaction' | 'daily' | 'inventory'
    allow_drift_override: bool = False
    # Inventory snapshot metadata (used when grain_type == 'inventory')
    snapshot_timing: str = "closing"
    location_level: str = "store"
    time_granularity: str = "daily"
    inbound_status: str = "none"


class QARequest(BaseModel):
    question: str


class QuarantineActionRequest(BaseModel):
    decision: str  # 'review' | 'ignore' | 'resolve'
    reason: str = ""


class ReplenishRequest(BaseModel):
    product_id: str
    store_id: str
    avg_daily_forecast: float | None = None
    daily_demand_std: float | None = None
    stock_on_hand: float | None = None
    inbound_qty: float | None = None
    inbound_status: str | None = None
    lead_time_days: int | None = None
    moq: int = 1
    shelf_life_days: int | None = None


class TokenRequest(BaseModel):
    tenant_id: str
    user_id: str = "business_owner"
    role: str = "analyst"


def _read_upload_bytes(filename: str, content: bytes) -> pd.DataFrame:
    low = filename.lower()
    buf = io.BytesIO(content)
    if low.endswith(".csv"):
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                buf.seek(0)
                return pd.read_csv(buf, encoding=enc)
            except UnicodeDecodeError:
                continue
        raise HTTPException(status_code=400, detail=f"Unable to decode CSV '{filename}'.")
    if low.endswith((".xlsx", ".xls")):
        return pd.read_excel(buf)
    raise HTTPException(status_code=400, detail=f"Unsupported file type for '{filename}'. Upload CSV or Excel.")


def _require_auth(authorization: str | None = Header(default=None)) -> AuthContext:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing or malformed Authorization Bearer token.")
    token = authorization.split(" ", 1)[1].strip()
    try:
        return verify_token(token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=f"Invalid authentication token: {exc}") from exc


def _require_writer(auth: AuthContext = Depends(_require_auth)) -> AuthContext:
    if auth.role not in {"admin", "analyst"}:
        raise HTTPException(status_code=403, detail="Insufficient permissions: viewer role cannot mutate warehouse data.")
    return auth


def create_app(db_path: str | Path | None = None) -> FastAPI:
    app = FastAPI(title="Retail Data Integration & Decision Intelligence API", version="0.3.0")
    cors_origins_raw = os.getenv("RETAIL_CORS_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000")
    cors_origins = [origin.strip() for origin in cors_origins_raw.split(",") if origin.strip()]
    max_upload_mb = float(os.getenv("RETAIL_MAX_UPLOAD_MB", "50"))
    max_upload_bytes = int(max_upload_mb * 1024 * 1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    wh = RetailWarehouse(db_path=db_path) if db_path is not None else create_warehouse_from_env()
    if hasattr(wh, "revoke_token") and hasattr(wh, "is_token_revoked"):
        set_revocation_backend(wh.revoke_token, wh.is_token_revoked)
    matcher = HybridMatcher(allow_auto_approve=False)  # 100% human approval initially per PRD v2
    staged_files: dict[str, dict[str, Any]] = {}

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Any:
        from fastapi.responses import Response

        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" fill="#1d4ed8"/><text x="16" y="22" text-anchor="middle" fill="#fff" font-size="18" font-family="sans-serif" font-weight="bold">M</text></svg>'
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/auth/token")
    def create_dev_token(req: TokenRequest) -> dict[str, str]:
        """Issue a signed HMAC-SHA256 bearer token for local/demo workspace sessions."""
        if os.getenv("RETAIL_DISABLE_DEV_AUTH", "0") == "1":
            raise HTTPException(status_code=403, detail="Dev token endpoint is disabled in this environment.")
        try:
            token = issue_token(tenant_id=req.tenant_id, user_id=req.user_id, role=req.role)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "access_token": token,
            "token_type": "bearer",
            "tenant_id": req.tenant_id,
            "user_id": req.user_id,
            "role": req.role,
        }

    @app.get("/canonical-fields")
    def get_canonical_fields() -> dict[str, Any]:
        return {
            "fields": [
                {"name": f.name, "label": f.label, "risk_tier": f.risk_tier, "description": f.description}
                for f in CANONICAL_FIELDS
            ]
        }

    @app.get("/benchmarks/test-evidence")
    def get_test_evidence(auth: AuthContext = Depends(_require_auth)) -> dict[str, Any]:
        """Return executed test & verification evidence with honest freshness classification."""
        import datetime as dt
        import re

        root = Path(__file__).resolve().parents[2]
        docs = root / "docs"

        latest_code_mtime = 0.0
        for folder in (root / "src", root / "tests"):
            if not folder.exists():
                continue
            for fp in folder.rglob("*"):
                if fp.is_file() and fp.suffix in {".py", ".sql", ".yml", ".yaml", ".js", ".css", ".html"}:
                    latest_code_mtime = max(latest_code_mtime, fp.stat().st_mtime)

        now_ts = dt.datetime.now(dt.UTC).timestamp()

        def _classify(path: Path) -> tuple[str, str | None]:
            if not path.exists():
                return "missing", None
            mtime = path.stat().st_mtime
            iso = dt.datetime.fromtimestamp(mtime, tz=dt.UTC).isoformat()
            if mtime < latest_code_mtime:
                return "stale", iso
            if (now_ts - mtime) <= 86400:
                return "current_run", iso
            return "previously_generated", iso

        test_path = docs / "test_output.txt"
        rls_path = docs / "postgres_rls_verification.md"
        dbt_path = docs / "dbt_build_verification.md"

        test_out = test_path.read_text(encoding="utf-8", errors="ignore") if test_path.exists() else ""
        rls_md = rls_path.read_text(encoding="utf-8", errors="ignore") if rls_path.exists() else ""
        dbt_md = dbt_path.read_text(encoding="utf-8", errors="ignore") if dbt_path.exists() else ""

        test_fresh, test_ts = _classify(test_path)
        rls_fresh, rls_ts = _classify(rls_path)
        dbt_fresh, dbt_ts = _classify(dbt_path)

        m_pass = re.search(r"(\d+)\s+passed", test_out)
        m_skip = re.search(r"(\d+)\s+skipped", test_out)
        m_fail = re.search(r"(\d+)\s+failed", test_out)
        passed_count = int(m_pass.group(1)) if m_pass else 0
        skipped_count = int(m_skip.group(1)) if m_skip else 0
        failed_count = int(m_fail.group(1)) if m_fail else 0

        rls_match = re.search(r"(\d+\s+passed(?:\s+in\s+[\d.]+s)?)", rls_md)
        rls_passed = bool(rls_match) and "failed" not in rls_md.lower()
        rls_constraints_ok = "InsufficientPrivilege" in rls_md and "UniqueViolation" in rls_md

        dbt_match = re.search(r"(PASS=\d+\s+WARN=\d+\s+ERROR=\d+)", dbt_md)
        dbt_passed = bool(dbt_match and "ERROR=0" in dbt_match.group(1))

        test_ev = (
            f"{passed_count} passed, {skipped_count} skipped, {failed_count} failed"
            if (passed_count or failed_count)
            else "Missing"
        )
        checks = [
            {
                "name": "Automated Pytest Suite",
                "evidence": test_ev,
                "source": "docs/test_output.txt",
                "freshness": test_fresh,
                "generated_at": test_ts,
                "passed": bool(passed_count > 0 and failed_count == 0),
                "verified_current": bool(passed_count > 0 and failed_count == 0 and test_fresh == "current_run"),
            },
            {
                "name": "PostgreSQL 16 RLS (non-superuser retail_app)",
                "evidence": rls_match.group(1) if rls_match else "Missing",
                "source": "docs/postgres_rls_verification.md",
                "freshness": rls_fresh,
                "generated_at": rls_ts,
                "passed": rls_passed,
                "verified_current": bool(rls_passed and rls_fresh == "current_run"),
            },
            {
                "name": "Cross-Tenant INSERT Spoof & Duplicate Constraints",
                "evidence": "InsufficientPrivilege + UniqueViolation verified" if rls_constraints_ok else "Missing",
                "source": "docs/postgres_rls_verification.md",
                "freshness": rls_fresh,
                "generated_at": rls_ts,
                "passed": rls_constraints_ok,
                "verified_current": bool(rls_constraints_ok and rls_fresh == "current_run"),
            },
            {
                "name": "Live dbt Build & Reconciliation Test",
                "evidence": dbt_match.group(1) if dbt_match else "Missing",
                "source": "docs/dbt_build_verification.md",
                "freshness": dbt_fresh,
                "generated_at": dbt_ts,
                "passed": dbt_passed,
                "verified_current": bool(dbt_passed and dbt_fresh == "current_run"),
            },
        ]
        return {
            "passed_test_count": passed_count,
            "skipped_test_count": skipped_count,
            "failed_test_count": failed_count,
            "checks": checks,
        }

    @app.get("/benchmarks/summary")
    def get_benchmarks_summary(auth: AuthContext = Depends(_require_auth)) -> dict[str, Any]:
        """Return real observed benchmark & forecasting reports from disk (never hardcoded)."""
        root = Path(__file__).resolve().parents[2]
        res_dir = root / "benchmarks" / "results"
        out: dict[str, Any] = {}
        for key, fname in (
            ("schema_matching", "latest_benchmark.json"),
            ("forecasting_simulated", "forecasting_report.json"),
            ("forecasting_freshretailnet", "freshretailnet_forecasting_report.json"),
        ):
            p = res_dir / fname
            out[key] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        return out

    @app.post("/sources/register")
    def register_source(req: RegisterSourceRequest, auth: AuthContext = Depends(_require_writer)) -> dict[str, str]:
        wh.register_retailer_and_source(
            tenant_id=auth.tenant_id,
            retailer_id=req.retailer_id,
            retailer_name=req.retailer_name,
            source_id=req.source_id,
            source_name=req.source_name,
            grain_type=req.grain_type,
            default_tax_mode=req.default_tax_mode,
            currency=req.currency,
        )
        return {"status": "registered", "tenant_id": auth.tenant_id, "source_id": req.source_id}

    @app.post("/ingest/profile-and-propose")
    async def profile_and_propose(
        file: UploadFile = File(...),
        source_id: str = Form(...),
        auth: AuthContext = Depends(_require_writer),
    ) -> dict[str, Any]:
        raw_bytes = await file.read(max_upload_bytes + 1)
        if len(raw_bytes) > max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds maximum allowed upload size of {max_upload_mb:g} MB.",
            )
        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        df = _read_upload_bytes(file.filename or "upload.csv", raw_bytes)

        profile = profile_dataframe(
            df=df,
            file_name=file.filename or "upload.csv",
            file_size_bytes=len(raw_bytes),
            sha256=sha256,
        )
        drift = wh.detect_schema_drift(auth.tenant_id, source_id, {str(c): str(df[c].dtype) for c in df.columns})
        proposals = matcher.propose(profile)

        staging_id = f"stg_{auth.tenant_id}_{sha256[:16]}"
        staged_files[staging_id] = {
            "tenant_id": auth.tenant_id,
            "source_id": source_id,
            "file_name": file.filename or "upload.csv",
            "sha256": sha256,
            "df": df,
            "schema_version_id": drift.schema_version_id,
        }

        return {
            "staging_id": staging_id,
            "profile": profile.to_dict(),
            "drift": asdict(drift),
            "proposals": [asdict(p) for p in proposals],
        }

    @app.post("/ingest/approve-and-load")
    def approve_and_load(req: ApproveAndLoadRequest, auth: AuthContext = Depends(_require_writer)) -> dict[str, Any]:
        staged = staged_files.get(req.staging_id)
        if staged is None:
            raise HTTPException(status_code=404, detail="Staged file not found.")
        if staged["tenant_id"] != auth.tenant_id:
            raise HTTPException(status_code=403, detail="Cross-tenant staged file access denied.")

        # Guard duplicate file / tax_mode before persisting a new approved mapping decision
        dup_file = wh.conn.execute(
            "SELECT upload_id FROM meta_uploads WHERE tenant_id = ? AND source_id = ? AND file_sha256 = ? AND status = 'loaded'",
            [auth.tenant_id, req.source_id, staged["sha256"]],
        ).fetchone()
        if req.grain_type != "inventory" and req.tax_mode not in {"inclusive", "exclusive"} and dup_file is None:
            return {
                "upload_id": "",
                "status": "blocked_tax_unknown",
                "bronze_rows": len(staged["df"]),
                "silver_valid_rows": 0,
                "quarantined_rows": 0,
                "source_net_total": 0.0,
                "warehouse_net_total": 0.0,
                "quarantine_net_total": 0.0,
                "reconciliation_passed": False,
                "drift_report": None,
                "message": "Blocked: tax_mode is 'unknown'. Confirm whether amounts include or exclude tax before calculating net sales.",
                "warnings": [],
                "identical_line_reviews": [],
            }
        if dup_file is not None:
            return {
                "upload_id": dup_file[0],
                "status": "duplicate_file_skipped",
                "bronze_rows": len(staged["df"]),
                "silver_valid_rows": 0,
                "quarantined_rows": 0,
                "source_net_total": 0.0,
                "warehouse_net_total": 0.0,
                "quarantine_net_total": 0.0,
                "reconciliation_passed": True,
                "drift_report": None,
                "message": f"File '{staged['file_name']}' already ingested as upload {dup_file[0]} (SHA-256 match). Skipped cleanly.",
                "warnings": [],
                "identical_line_reviews": [],
            }

        mv_id = wh.save_approved_mapping(
            tenant_id=auth.tenant_id,
            source_id=req.source_id,
            schema_version_id=staged["schema_version_id"],
            approved_by=auth.user_id,
            mappings=req.mappings,
            tax_mode=req.tax_mode if req.grain_type != "inventory" else "not_applicable",
            unit_of_measure=req.unit_of_measure,
        )
        if req.grain_type == "inventory":
            res = wh.ingest_inventory_validated(
                tenant_id=auth.tenant_id,
                retailer_id=req.retailer_id,
                source_id=req.source_id,
                file_name=staged["file_name"],
                file_sha256=staged["sha256"],
                df=staged["df"],
                col_to_canonical=req.mappings,
                mapping_version_id=mv_id,
                snapshot_timing=req.snapshot_timing,
                location_level=req.location_level,
                time_granularity=req.time_granularity,
                inbound_status=req.inbound_status,
                unit_of_measure=req.unit_of_measure,
                allow_drift_override=req.allow_drift_override,
            )
            return res.to_dict()

        res = wh.ingest_sales(
            tenant_id=auth.tenant_id,
            retailer_id=req.retailer_id,
            source_id=req.source_id,
            file_name=staged["file_name"],
            file_sha256=staged["sha256"],
            df=staged["df"],
            col_to_canonical=req.mappings,
            mapping_version_id=mv_id,
            tax_mode=req.tax_mode,
            unit_of_measure=req.unit_of_measure,
            grain_type=req.grain_type,
            allow_drift_override=req.allow_drift_override,
        )
        return res.to_dict()

    @app.get("/data-health/quarantine")
    def get_quarantine(upload_id: str | None = None, auth: AuthContext = Depends(_require_auth)) -> dict[str, Any]:
        qdf = wh.get_quarantine_df(auth.tenant_id, upload_id=upload_id)
        return {"count": len(qdf), "rows": qdf.to_dict(orient="records")}

    @app.post("/data-health/quarantine/{quarantine_id}/action")
    def act_on_quarantine(
        quarantine_id: str,
        req: QuarantineActionRequest,
        auth: AuthContext = Depends(_require_writer),
    ) -> dict[str, Any]:
        try:
            return wh.record_quarantine_action(
                tenant_id=auth.tenant_id,
                quarantine_id=quarantine_id,
                decision=req.decision,
                reason=req.reason,
                decided_by=auth.user_id,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/data-health/quarantine/actions")
    def list_quarantine_actions(
        quarantine_id: str | None = None,
        auth: AuthContext = Depends(_require_auth),
    ) -> dict[str, Any]:
        adf = wh.get_quarantine_actions_df(auth.tenant_id, quarantine_id=quarantine_id)
        return {"count": len(adf), "actions": adf.to_dict(orient="records")}

    @app.get("/analytics/kpis")
    def get_kpis(retailer_id: str | None = None, auth: AuthContext = Depends(_require_auth)) -> dict[str, Any]:
        summary = compute_kpi_summary(wh, auth.tenant_id, retailer_id=retailer_id)
        top_products = get_product_performance(wh, auth.tenant_id, retailer_id=retailer_id, limit=10)
        trend = get_daily_sales_trend(wh, auth.tenant_id, retailer_id=retailer_id)
        return {
            "summary": summary.to_dict(),
            "top_products": top_products.to_dict(orient="records"),
            "daily_trend": trend.to_dict(orient="records"),
        }

    @app.get("/analytics/lineage")
    def get_lineage(auth: AuthContext = Depends(_require_auth)) -> dict[str, Any]:
        ldf = wh.get_lineage_df(auth.tenant_id)
        return {"rows": ldf.to_dict(orient="records")}

    @app.post("/analytics/qa")
    def ask_data(req: QARequest, auth: AuthContext = Depends(_require_auth)) -> dict[str, Any]:
        return asdict(answer_business_question(wh, auth.tenant_id, req.question))

    @app.post("/forecasting/replenish")
    def replenish(req: ReplenishRequest, auth: AuthContext = Depends(_require_auth)) -> dict[str, Any]:
        rec = compute_replenishment(
            product_id=req.product_id,
            store_id=req.store_id,
            avg_daily_forecast=req.avg_daily_forecast,
            daily_demand_std=req.daily_demand_std,
            stock_on_hand=req.stock_on_hand,
            inbound_qty=req.inbound_qty,
            inbound_status=req.inbound_status,
            lead_time_days=req.lead_time_days,
            moq=req.moq,
            shelf_life_days=req.shelf_life_days,
        )
        return rec.to_dict()

    app.state.warehouse = wh

    web_dir = Path(__file__).resolve().parents[1] / "web"
    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(
                str(web_dir / "index.html"),
                headers={"Cache-Control": "no-store, max-age=0"},
            )

    return app


_DEFAULT_APP: FastAPI | None = None


def get_app() -> FastAPI:
    global _DEFAULT_APP
    if _DEFAULT_APP is None:
        _DEFAULT_APP = create_app()
    return _DEFAULT_APP


def __getattr__(name: str) -> Any:
    if name == "app":
        return get_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
