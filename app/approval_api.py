"""HITL approval workflow endpoints (#123, #175, #314)."""

import uuid
from dataclasses import asdict
from typing import Any, Callable, List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.schemas import (
    ApprovalBulkDecisionRequest,
    ApprovalBulkDecisionResponse,
    ApprovalBulkDecisionResult,
    ApprovalDecisionRecord,
    ApprovalDecisionRequest,
    ApprovalEvidence,
    ApprovalHistoryResponse,
    ApprovalListResponse,
    ApprovalRequestResponse,
)
from core.services.approval import DEFAULT_PAGE_SIZE
from core.services.failure_classifier import FailureType

_EVIDENCE_KEYS = (
    ("trace_id", "Trace", ("trace_id", "trace_ids")),
    ("audit_request", "Audit request", ("audit_request", "audit_request_id", "audit_request_ids")),
    ("run_id", "Run", ("run_id", "run_ids")),
)
MAX_EVIDENCE = 50


def register_approval_routes(application: FastAPI, error_envelope: Callable[..., dict]) -> None:
    def _request_id(request: Request) -> str:
        return getattr(request.state, "request_id", None) or str(uuid.uuid4())

    def _svc(request: Request):
        return getattr(request.app.state, "approvals", None)

    def _error(
        request: Request,
        status: int,
        message: str,
        failure_type: str,
        tags: Optional[list] = None,
    ):
        return JSONResponse(
            status_code=status,
            content=error_envelope(message, failure_type, list(tags or []), _request_id(request)),
        )

    def _max_page_size(request: Request) -> int:
        return int(getattr(request.app.state, "approvals_page_size_max", 100))

    def _max_bulk(request: Request) -> int:
        return int(getattr(request.app.state, "approvals_bulk_max", 25))

    def _redact(request: Request, value: Any) -> Optional[str]:
        if value is None:
            return None
        redactor = getattr(getattr(request.app.state, "history", None), "redactor", None)
        if redactor is not None:
            try:
                return redactor.redact_text(str(value))
            except Exception:
                return "[REDACTED]"
        return str(value)

    def _evidence(request: Request, req) -> List[ApprovalEvidence]:
        context = req.context if isinstance(req.context, dict) else {}
        found: List[ApprovalEvidence] = []
        seen = set()
        for kind, label, keys in _EVIDENCE_KEYS:
            for key in keys:
                value = context.get(key)
                values = value if isinstance(value, (list, tuple)) else [value]
                for ref in values:
                    if ref is None or isinstance(ref, (dict, list, tuple, bool)):
                        continue
                    text = str(ref).strip()
                    if not text or (kind, text) in seen:
                        continue
                    seen.add((kind, text))
                    found.append(
                        ApprovalEvidence(kind=kind, ref=_redact(request, text) or text, label=label)
                    )
                    if len(found) >= MAX_EVIDENCE:
                        return found
        return found

    def _response(request: Request, svc, req) -> ApprovalRequestResponse:
        return ApprovalRequestResponse(
            **asdict(req),
            sla=svc.sla_for(req),
            evidence=_evidence(request, req),
        )

    def _tenant_id(request: Request, req=None) -> Optional[str]:
        tenant = getattr(getattr(request.state, "tenant", None), "id", None)
        if tenant is not None:
            return str(tenant)
        return getattr(req, "tenant", None)

    def _tenant_scope(request: Request, requested: Optional[str]):
        """Resolve the tenant filter for a queue read (issue #175).

        With tenancy enabled a caller can only read its own tenant; asking for a
        different tenant yields a 403 envelope (query params cannot widen the
        scope). Disabled tenancy keeps the legacy behaviour.
        """
        resolver = getattr(request.app.state, "tenants", None)
        caller = getattr(request.state, "tenant_id", None)
        if resolver is not None and getattr(resolver, "enabled", False):
            if requested is not None and str(requested) != str(caller):
                return None, _error(
                    request,
                    403,
                    f"Tenant scope '{requested}' is not permitted.",
                    FailureType.FORBIDDEN.value,
                    ["forbidden_tenant_scope"],
                )
            return (str(caller) if caller is not None else None), None
        return (str(requested) if requested is not None else None), None

    def _request_visible(request: Request, req) -> bool:
        resolver = getattr(request.app.state, "tenants", None)
        if resolver is None or not getattr(resolver, "enabled", False):
            return True
        return req.tenant == getattr(request.state, "tenant_id", None)

    @application.get("/v1/approvals", response_model=ApprovalListResponse)
    def list_approvals(
        request: Request,
        status: Optional[str] = None,
        action: Optional[str] = None,
        policy: Optional[str] = None,
        requester: Optional[str] = None,
        tenant: Optional[str] = None,
        created_after: Optional[float] = None,
        created_before: Optional[float] = None,
        updated_after: Optional[float] = None,
        updated_before: Optional[float] = None,
        sort_by: str = "created_at",
        order: str = "desc",
        page: int = 1,
        page_size: int = DEFAULT_PAGE_SIZE,
    ):
        svc = _svc(request)
        if svc is None:
            return _error(request, 503, "Approval service is not ready.", FailureType.NOT_READY.value)
        scoped_tenant, error = _tenant_scope(request, tenant)
        if error is not None:
            return error
        try:
            items, total = svc.query_requests(
                status=status,
                action=action,
                policy=policy,
                requester=requester,
                tenant=scoped_tenant,
                created_after=created_after,
                created_before=created_before,
                updated_after=updated_after,
                updated_before=updated_before,
                sort_by=sort_by,
                order=order,
                page=page,
                page_size=page_size,
                max_page_size=_max_page_size(request),
            )
        except ValueError as exc:
            return _error(request, 400, str(exc), FailureType.APPROVAL_INVALID.value)
        responses = [_response(request, svc, r) for r in items]
        pages = (total + page_size - 1) // page_size if page_size else 0
        return ApprovalListResponse(
            enabled=svc.enabled(),
            count=len(responses),
            total=total,
            page=page,
            page_size=page_size,
            pages=pages,
            sort_by=sort_by,
            order=order,
            requests=responses,
            request_id=_request_id(request),
        )

    @application.get("/v1/approvals/{request_id}", response_model=ApprovalRequestResponse)
    def get_approval(request: Request, request_id: str):
        svc = _svc(request)
        if svc is None:
            return _error(request, 503, "Approval service is not ready.", FailureType.NOT_READY.value)
        req = svc.get(request_id)
        if req is None or not _request_visible(request, req):
            return _error(request, 404, "Approval request not found.", FailureType.APPROVAL_NOT_FOUND.value)
        return _response(request, svc, req)

    @application.get("/v1/approvals/{request_id}/history", response_model=ApprovalHistoryResponse)
    def approval_history(request: Request, request_id: str):
        svc = _svc(request)
        if svc is None:
            return _error(request, 503, "Approval service is not ready.", FailureType.NOT_READY.value)
        req = svc.get(request_id)
        if req is None or not _request_visible(request, req):
            return _error(request, 404, "Approval request not found.", FailureType.APPROVAL_NOT_FOUND.value)
        decisions = [
            ApprovalDecisionRecord(
                request_id=str(item.get("request_id") or request_id),
                decision=str(item.get("decision") or ""),
                decided_by=_redact(request, item.get("decided_by")),
                note=_redact(request, item.get("note")),
                decided_at=item.get("decided_at"),
            )
            for item in svc.decision_history(request_id)
        ]
        return ApprovalHistoryResponse(
            request_id=request_id,
            count=len(decisions),
            decisions=decisions,
        )

    @application.post("/v1/approvals/{request_id}/decision", response_model=ApprovalRequestResponse)
    def decide_approval(request: Request, request_id: str, payload: ApprovalDecisionRequest):
        svc = _svc(request)
        if svc is None:
            return _error(request, 503, "Approval service is not ready.", FailureType.NOT_READY.value)
        existing = svc.get(request_id)
        if existing is None:
            return _error(request, 404, "Approval request not found.", FailureType.APPROVAL_NOT_FOUND.value)
        if not _request_visible(request, existing):
            return _error(
                request,
                403,
                "Approval request belongs to another tenant.",
                FailureType.FORBIDDEN.value,
                ["forbidden_tenant_scope"],
            )
        audit = getattr(request.app.state, "audit", None)
        tenant = _tenant_id(request, existing)
        try:
            req = svc.decide(request_id, payload.decision, decided_by=payload.decided_by, note=payload.note)
        except KeyError:
            return _error(request, 404, "Approval request not found.", FailureType.APPROVAL_NOT_FOUND.value)
        except ValueError as exc:
            return _error(request, 400, str(exc), FailureType.APPROVAL_INVALID.value)
        if audit is not None and getattr(audit, "enabled", False):
            audit.record(
                "policy",
                "approval_decision",
                payload.decision,
                details={"approval_request_id": request_id, "action": req.action, "decided_by": payload.decided_by},
                request_id=_request_id(request),
                tenant=tenant,
            )
        return _response(request, svc, req)

    @application.post("/v1/approvals:bulk-decision", response_model=ApprovalBulkDecisionResponse)
    def bulk_decide_approvals(request: Request, payload: ApprovalBulkDecisionRequest):
        svc = _svc(request)
        if svc is None:
            return _error(request, 503, "Approval service is not ready.", FailureType.NOT_READY.value)
        unique_ids = list(dict.fromkeys(payload.request_ids))
        if len(unique_ids) > _max_bulk(request):
            return _error(
                request,
                400,
                f"At most {_max_bulk(request)} approval requests can be decided at once.",
                FailureType.APPROVAL_INVALID.value,
                ["approval_bulk_too_large"],
            )
        # Tenant isolation is a pre-flight check: a caller must never be able to
        # probe another tenant's requests through a partial-failure response.
        for request_id in unique_ids:
            existing = svc.get(request_id)
            if existing is not None and not _request_visible(request, existing):
                return _error(
                    request,
                    403,
                    "Approval request belongs to another tenant.",
                    FailureType.FORBIDDEN.value,
                    ["forbidden_tenant_scope"],
                )
        audit = getattr(request.app.state, "audit", None)
        results: List[ApprovalBulkDecisionResult] = []
        applied = skipped = failed = 0
        for request_id in unique_ids:
            existing = svc.get(request_id)
            if existing is None:
                failed += 1
                results.append(
                    ApprovalBulkDecisionResult(
                        request_id=request_id,
                        status="not_found",
                        failure_type=FailureType.APPROVAL_NOT_FOUND.value,
                        message="Approval request not found.",
                    )
                )
                continue
            if existing.status != "pending":
                skipped += 1
                results.append(
                    ApprovalBulkDecisionResult(
                        request_id=request_id,
                        status=existing.status,
                        message="Approval request is not pending.",
                    )
                )
                continue
            try:
                req = svc.decide(
                    request_id,
                    payload.decision,
                    decided_by=payload.decided_by,
                    note=payload.reason,
                )
            except KeyError:
                failed += 1
                results.append(
                    ApprovalBulkDecisionResult(
                        request_id=request_id,
                        status="not_found",
                        failure_type=FailureType.APPROVAL_NOT_FOUND.value,
                        message="Approval request not found.",
                    )
                )
                continue
            except ValueError as exc:
                failed += 1
                results.append(
                    ApprovalBulkDecisionResult(
                        request_id=request_id,
                        status="invalid",
                        failure_type=FailureType.APPROVAL_INVALID.value,
                        message=str(exc),
                    )
                )
                continue
            applied += 1
            results.append(
                ApprovalBulkDecisionResult(
                    request_id=request_id,
                    status=req.status,
                    applied=True,
                )
            )
            if audit is not None and getattr(audit, "enabled", False):
                audit.record(
                    "policy",
                    "approval_decision",
                    payload.decision,
                    details={
                        "approval_request_id": request_id,
                        "action": req.action,
                        "decided_by": payload.decided_by,
                    },
                    request_id=_request_id(request),
                    tenant=_tenant_id(request, req),
                )
        return ApprovalBulkDecisionResponse(
            decision=payload.decision,
            total=len(unique_ids),
            applied=applied,
            skipped=skipped,
            failed=failed,
            results=results,
            request_id=_request_id(request),
        )
