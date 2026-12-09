"""Local demo-mode API adapter (issue #157).

``DemoApi`` subclasses the real HTTP client but overrides the single request
seam, so every console screen keeps working against built-in fixtures. No
``requests`` call is ever issued while demo mode is active, which is what makes
the demo safe: it cannot read or write production tenant data.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from ui.client import ApiClient, ApiResult
from ui.journeys import DEMO_REQUEST_ID, DEMO_TENANT, DEMO_TIMESTAMP, demo_fixture


class DemoApi(ApiClient):
    """Serve the console from local fixtures instead of the backend."""

    def __init__(self, role: str = "architect") -> None:
        super().__init__(base_url="demo://local", api_key="", timeout=1.0)
        self.role = role

    def _request(self, method: str, path: str, **kwargs) -> ApiResult:
        payload: Optional[Dict[str, Any]] = kwargs.get("json")
        params: Dict[str, Any] = kwargs.get("params") or {}
        data = demo_fixture(path, method=method, payload=payload)
        if path == "/v1/access":
            data = {**data, "role": self.role}
        if path == "/v1/audit/export" and params.get("format") == "csv":
            header = "timestamp,event_type,action,outcome,request_id,tenant"
            row = ",".join(
                [DEMO_TIMESTAMP, "config", "demo_seed", "success", DEMO_REQUEST_ID, DEMO_TENANT]
            )
            data = {"raw": header + "\n" + row + "\n"}
        if path == "/v1/feedback" and method == "POST":
            submitted = dict(payload or {})
            submitted.setdefault("id", "demo-feedback")
            submitted.setdefault("created_at", DEMO_TIMESTAMP)
            submitted.setdefault("tenant", DEMO_TENANT)
            submitted.setdefault("owner", "demo-user")
            data = {"item": submitted, "request_id": DEMO_REQUEST_ID}
        return ApiResult(ok=True, status_code=200, data=data, request_id=None)
