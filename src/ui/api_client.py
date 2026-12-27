"""Authenticated REST client connecting the frontend to the FastAPI backend."""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.api.auth import issue_token


class PlatformAPIClient:
    """Calls FastAPI via HTTP (when RETAIL_API_URL is set) or in-process TestClient with Bearer auth."""

    def __init__(self, db_path: str = "data/warehouse.duckdb") -> None:
        self.base_url = os.getenv("RETAIL_API_URL", "").strip().rstrip("/")
        if self.base_url:
            self._http = httpx.Client(base_url=self.base_url, timeout=30.0)
            self._local = None
        else:
            self._http = None
            self._local = TestClient(create_app(db_path=db_path))

    def _headers(self, tenant_id: str, user_id: str, role: str) -> dict[str, str]:
        token = issue_token(tenant_id=tenant_id, user_id=user_id, role=role)
        return {"Authorization": f"Bearer {token}"}

    def _request(self, method: str, path: str, tenant_id: str, user_id: str, role: str, **kwargs: Any) -> dict[str, Any]:
        headers = self._headers(tenant_id, user_id, role)
        if self._http is not None:
            resp = self._http.request(method, path, headers=headers, **kwargs)
        else:
            assert self._local is not None
            resp = self._local.request(method, path, headers=headers, **kwargs)
        if resp.status_code >= 400:
            raise RuntimeError(f"API {method} {path} failed ({resp.status_code}): {resp.text}")
        return resp.json()

    def register_source(
        self, tenant_id: str, user_id: str, role: str, retailer_id: str, source_id: str, grain_type: str
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/sources/register",
            tenant_id,
            user_id,
            role,
            json={
                "retailer_id": retailer_id,
                "retailer_name": retailer_id,
                "source_id": source_id,
                "source_name": source_id,
                "grain_type": grain_type,
            },
        )

    def profile_and_propose(
        self, tenant_id: str, user_id: str, role: str, source_id: str, file_name: str, file_bytes: bytes
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/ingest/profile-and-propose",
            tenant_id,
            user_id,
            role,
            data={"source_id": source_id},
            files={"file": (file_name, file_bytes)},
        )

    def approve_and_load(
        self,
        tenant_id: str,
        user_id: str,
        role: str,
        staging_id: str,
        retailer_id: str,
        source_id: str,
        mappings: dict[str, str],
        tax_mode: str,
        unit_of_measure: str,
        grain_type: str,
        allow_drift_override: bool = True,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/ingest/approve-and-load",
            tenant_id,
            user_id,
            role,
            json={
                "staging_id": staging_id,
                "retailer_id": retailer_id,
                "source_id": source_id,
                "mappings": mappings,
                "tax_mode": tax_mode,
                "unit_of_measure": unit_of_measure,
                "grain_type": grain_type,
                "allow_drift_override": allow_drift_override,
            },
        )

    def get_quarantine(self, tenant_id: str, user_id: str, role: str) -> dict[str, Any]:
        return self._request("GET", "/data-health/quarantine", tenant_id, user_id, role)

    def get_kpis(self, tenant_id: str, user_id: str, role: str) -> dict[str, Any]:
        return self._request("GET", "/analytics/kpis", tenant_id, user_id, role)

    def get_lineage(self, tenant_id: str, user_id: str, role: str) -> dict[str, Any]:
        return self._request("GET", "/analytics/lineage", tenant_id, user_id, role)

    def ask_qa(self, tenant_id: str, user_id: str, role: str, question: str) -> dict[str, Any]:
        return self._request("POST", "/analytics/qa", tenant_id, user_id, role, json={"question": question})

    def compute_replenish(self, tenant_id: str, user_id: str, role: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/forecasting/replenish", tenant_id, user_id, role, json=payload)
