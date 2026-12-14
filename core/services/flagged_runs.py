from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional

from core.repositories.base import TypedRepository


def _digest(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class FlaggedRunService:
    """Persist metadata-only records for user-flagged query runs (issue #310)."""

    def __init__(self, repository: Optional[TypedRepository]):
        self.repository = repository

    @staticmethod
    def _tenant(tenant: Optional[str]) -> str:
        return str(tenant) if tenant is not None else "default"

    @staticmethod
    def key(request_id: str, tenant: Optional[str], owner: Optional[str]) -> str:
        return f"{FlaggedRunService._tenant(tenant)}|{owner or 'anonymous'}|{request_id}"

    def record(
        self,
        *,
        request_id: str,
        query: str,
        result: Dict[str, Any],
        tenant: Optional[str] = None,
        owner: Optional[str] = None,
        workspace: Optional[str] = None,
        app: Optional[str] = None,
        rerank_override: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        if self.repository is None:
            return None
        cost = result.get("cost") or {}
        latency = result.get("latency") or {}
        override = "auto" if rerank_override is None else ("on" if rerank_override else "off")
        tenant_id = self._tenant(tenant)
        data = {
            "kind": "flagged_run",
            "status": "flagged",
            "request_id": request_id,
            "tenant": tenant_id,
            "owner": owner or "anonymous",
            "rerank_override": override,
            "rerank_applied": bool(result.get("rerank_applied", False)),
            "query_sha256": _digest(query),
            "query_length": len(query),
            "response_sha256": _digest(result.get("response")),
            "trace_sha256": _digest(result.get("observability") or {}),
            "retrieved_document_count": len(result.get("retrieved_docs") or []),
            "failure_type": result.get("failure_type"),
            "failure_tags": list(result.get("failure_tags") or []),
            "cost_usd": float(cost.get("estimated_cost_usd") or 0.0),
            "latency_ms": float(latency.get("total_ms") or 0.0),
        }
        return self.repository.put(
            self.key(request_id, tenant, owner),
            data,
            tenant=tenant_id,
            owner=owner,
            workspace=workspace,
            app=app,
        )

    def get(
        self,
        request_id: str,
        *,
        tenant: Optional[str] = None,
        owner: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        if self.repository is None:
            return None
        tenant_id = self._tenant(tenant)
        return self.repository.get(
            self.key(request_id, tenant, owner),
            tenant=tenant_id,
            owner=owner,
        )
