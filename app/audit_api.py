"""Audit-log read, integrity, export and retention endpoints (issues #28, #55).

The logger writes events; this module only exposes the read/compliance side:

* ``GET /v1/audit`` - filtered events (tenant/type/outcome/time window),
* ``GET /v1/audit/verify`` - hash-chain verification of the immutable store,
* ``GET /v1/audit/export`` - downloadable JSON export for a window,
* ``GET /v1/audit/evidence`` - compliance evidence pack (who/what/when,
  guardrail/governance counts, component versions, chain status),
* ``POST /v1/audit/purge`` - apply retention, exporting before deletion.
"""

import csv
import io
import time
import uuid
from typing import Any, Callable, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.schemas import (
    AuditEventsResponse,
    AuditEvidenceResponse,
    AuditPurgeRequest,
)
from app.whatif_api import describe_pipeline
from core.services.audit_store import build_evidence_pack, parse_time
from core.services.failure_classifier import FailureType
from core.services.observability import SensitiveDataRedactor

_AUDIT_CSV_COLUMNS = (
    "sequence",
    "timestamp",
    "event_id",
    "request_id",
    "tenant",
    "event_type",
    "action",
    "outcome",
    "attribution",
    "details",
    "prev_hash",
    "hash",
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value: Any, redactor: SensitiveDataRedactor) -> str:
    text = "" if value is None else str(value)
    text = redactor.redact_text(text)
    if text.startswith(_FORMULA_PREFIXES):
        text = "'" + text
    return text


def _redacted_request_summary(
    trace: Optional[Any], redactor: SensitiveDataRedactor
) -> Dict[str, Any]:
    """Curated request metadata; never query text, documents or tokens."""
    if not isinstance(trace, dict):
        return {}
    latency = trace.get("latency")
    cost = trace.get("cost")
    decisions = [
        {
            "guardrail": str(item.get("guardrail") or "unknown"),
            "decision": str(item.get("decision") or "allow"),
            "stage": str(item.get("stage") or ""),
        }
        for item in (trace.get("guardrail_decisions") or [])
        if isinstance(item, dict)
    ]
    summary = {
        "request_id": trace.get("request_id"),
        "status": trace.get("status"),
        "failed_stage": trace.get("failed_stage"),
        "failure_type": trace.get("failure_type"),
        "failure_tags": trace.get("failure_tags"),
        "tenant": trace.get("tenant"),
        "attribution": trace.get("attribution"),
        "llm_model": trace.get("llm_model"),
        "retriever": trace.get("retriever"),
        "embedding_model": trace.get("embedding_model"),
        "total_latency_ms": latency.get("total_ms")
        if isinstance(latency, dict)
        else None,
        "cost_usd": cost.get("estimated_cost_usd") if isinstance(cost, dict) else None,
        "cache_hit": trace.get("cache_hit"),
        "guardrails_enabled": trace.get("guardrails_enabled"),
        "guardrail_decisions": decisions,
        "otel": trace.get("otel"),
    }
    return redactor.redact_obj(summary)


def _safe_trace(
    trace: Optional[Any], redactor: SensitiveDataRedactor
) -> Dict[str, Any]:
    """Evidence trace view; only stage metadata plus the curated summary."""
    if not isinstance(trace, dict):
        return {}
    stages = [
        stage
        for stage in (trace.get("stages") or [])
        if isinstance(stage, dict)
    ]
    safe_stages = [
        {
            key: stage.get(key)
            for key in ("name", "start_ms", "duration_ms", "share_pct", "status", "span_id")
            if key in stage
        }
        for stage in stages
    ]
    payload = {
        "request_id": trace.get("request_id"),
        "status": trace.get("status"),
        "failed_stage": trace.get("failed_stage"),
        "stages": safe_stages,
        "summary": _redacted_request_summary(trace, redactor),
    }
    return redactor.redact_obj(payload)


def _redactor_for(audit: Any) -> SensitiveDataRedactor:
    redactor = getattr(audit, "_redactor", None)
    return redactor if isinstance(redactor, SensitiveDataRedactor) else SensitiveDataRedactor()


def register_audit_routes(
    application: FastAPI, error_envelope: Callable[..., dict]
) -> None:
    def _request_id(request: Request) -> str:
        return getattr(request.state, "request_id", None) or str(uuid.uuid4())

    def _audit(request: Request):
        return getattr(request.app.state, "audit", None)

    def _error(
        request: Request,
        status: int,
        message: str,
        failure_type: str,
        tags: Optional[list] = None,
    ):
        return JSONResponse(
            status_code=status,
            content=error_envelope(
                message, failure_type, list(tags or []), _request_id(request)
            ),
        )

    def _tenant_scope(request: Request, requested: Optional[str]):
        """Resolve the tenant filter for an audit read (issue #223/#311).

        Mirrors the ops endpoints: when tenancy is enabled a caller can only
        read its own tenant and asking for another tenant is a 403 envelope.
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
            return str(caller) if caller is not None else None, None
        return (str(requested) if requested is not None else None), None

    def _window(
        request: Request, start: Optional[str], end: Optional[str]
    ) -> tuple[Optional[float], Optional[float]] | JSONResponse:
        try:
            since = parse_time(start)
            until = parse_time(end)
        except ValueError as error:
            return _error(
                request, 400, str(error), FailureType.INVALID_REQUEST.value
            )
        if since is None:
            if until is None:
                until = time.time()
            since = float(until) - 86400
        elif until is None:
            until = time.time()
        if since > until:
            return _error(
                request,
                400,
                "'start' must be before 'end'.",
                FailureType.INVALID_REQUEST.value,
            )
        return since, until

    @application.get("/v1/audit", response_model=AuditEventsResponse)
    def audit_events(
        request: Request,
        limit: Optional[int] = None,
        event_type: Optional[str] = None,
        tenant: Optional[str] = None,
        outcome: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        request_id: Optional[str] = None,
    ):
        audit = _audit(request)
        if audit is None:
            return _error(
                request,
                503,
                "Audit log is not ready.",
                FailureType.NOT_READY.value,
            )
        try:
            since_value = parse_time(since)
            until_value = parse_time(until)
        except ValueError as error:
            return _error(
                request, 400, str(error), FailureType.INVALID_REQUEST.value
            )
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        events = audit.events(
            limit=limit,
            event_type=event_type,
            tenant=scope,
            outcome=outcome,
            since=since_value,
            until=until_value,
            request_id=request_id,
        )
        return AuditEventsResponse(
            enabled=bool(getattr(audit, "enabled", False)),
            count=len(events),
            total=audit.count(),
            events=events,
            request_id=_request_id(request),
        )

    @application.get("/v1/audit/verify")
    def audit_verify(request: Request, region: Optional[str] = None):
        audit = _audit(request)
        if audit is None:
            return _error(
                request, 503, "Audit log is not ready.", FailureType.NOT_READY.value
            )
        result = audit.verify(region)
        return JSONResponse(
            status_code=200, content={**result, "request_id": _request_id(request)}
        )

    @application.get("/v1/audit/export")
    def audit_export(
        request: Request,
        start: Optional[str] = None,
        end: Optional[str] = None,
        tenant: Optional[str] = None,
        event_type: Optional[str] = None,
        outcome: Optional[str] = None,
        request_id: Optional[str] = None,
        format: str = "json",
    ):
        audit = _audit(request)
        if audit is None:
            return _error(
                request, 503, "Audit log is not ready.", FailureType.NOT_READY.value
            )
        export_format = format.lower()
        if export_format not in {"json", "csv"}:
            return _error(
                request,
                400,
                "Unsupported audit export format.",
                FailureType.INVALID_REQUEST.value,
                ["audit_invalid_format"],
            )
        window = _window(request, start, end)
        if isinstance(window, JSONResponse):
            return window
        since, until = window
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        max_rows = int(getattr(request.app.state, "audit_export_max_rows", 1000))
        events = audit.events(
            tenant=scope,
            event_type=event_type,
            outcome=outcome,
            since=since,
            until=until,
            request_id=request_id,
        )
        if max_rows >= 0 and len(events) > max_rows:
            events = events[-max_rows:] if max_rows else []
        exported_at = time.time()
        if export_format == "csv":
            redactor = _redactor_for(audit)
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=list(_AUDIT_CSV_COLUMNS))
            writer.writeheader()
            for event in events:
                writer.writerow(
                    {
                        column: _csv_cell(event.get(column), redactor)
                        for column in _AUDIT_CSV_COLUMNS
                    }
                )
            return Response(
                content=buffer.getvalue(),
                media_type="text/csv",
                headers={
                    "Content-Disposition": 'attachment; filename="audit-export.csv"'
                },
            )
        payload = {
            "schema_version": 1,
            "exported_at": exported_at,
            "window": {"start": since, "end": until, "tenant": scope},
            "count": len(events),
            "chain": audit.verify(),
            "events": events,
        }
        filename = f"audit-export-{int(exported_at)}.json"
        return JSONResponse(
            status_code=200,
            content=payload,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @application.get("/v1/audit/evidence", response_model=AuditEvidenceResponse)
    def audit_evidence(
        request: Request,
        start: Optional[str] = None,
        end: Optional[str] = None,
        tenant: Optional[str] = None,
        request_id: Optional[str] = None,
    ):
        audit = _audit(request)
        if audit is None:
            return _error(
                request, 503, "Audit log is not ready.", FailureType.NOT_READY.value
            )
        window = _window(request, start, end)
        if isinstance(window, JSONResponse):
            return window
        since, until = window
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        events = audit.events(
            tenant=scope, since=since, until=until, request_id=request_id
        )
        history = getattr(request.app.state, "history", None)
        trace = None
        if request_id is not None:
            if history is not None:
                trace = history.trace(request_id, tenant=scope)
            if not events and trace is None:
                return _error(
                    request,
                    404,
                    f"No audit evidence recorded for request_id '{request_id}'.",
                    FailureType.UNKNOWN_FAILURE.value,
                    ["evidence_not_found"],
                )
        pipeline = getattr(request.app.state, "pipeline", None)
        context = {
            "config_revision": getattr(request.app.state, "config_revision", None),
            "components": describe_pipeline(pipeline),
        }
        chain = audit.verify()
        pack = build_evidence_pack(
            events,
            start=since,
            end=until,
            tenant=scope,
            chain=chain,
            context=context,
        )
        if request_id is not None:
            sequences = [
                int(event["sequence"])
                for event in events
                if isinstance(event.get("sequence"), (int, float))
            ]
            pack["request"] = {
                "request_id": request_id,
                "event_count": len(events),
                "first_sequence": min(sequences) if sequences else None,
                "last_sequence": max(sequences) if sequences else None,
                # Hash-chain segment for the matching records only; metadata,
                # never raw query/documents.
                "chain_segment": [
                    {
                        "sequence": event.get("sequence"),
                        "prev_hash": event.get("prev_hash"),
                        "hash": event.get("hash"),
                    }
                    for event in events
                ],
                "verification": chain,
                "config_revision": context["config_revision"],
                "summary": _redacted_request_summary(trace, _redactor_for(audit)),
                "trace": _safe_trace(trace, _redactor_for(audit)),
            }
            pack["request_id"] = _request_id(request)
            return AuditEvidenceResponse(**pack)
        return JSONResponse(status_code=200, content=pack)

    @application.post("/v1/audit/purge")
    def audit_purge(request: Request, payload: AuditPurgeRequest):
        audit = _audit(request)
        if audit is None:
            return _error(
                request, 503, "Audit log is not ready.", FailureType.NOT_READY.value
            )
        if getattr(audit, "sink", None) is None:
            return _error(
                request,
                400,
                "Immutable audit storage is not enabled.",
                FailureType.IMMUTABLE_AUDIT_DISABLED.value,
            )
        try:
            now = parse_time(payload.now)
        except ValueError as error:
            return _error(
                request, 400, str(error), FailureType.INVALID_REQUEST.value
            )
        result = audit.purge(now=now)
        return JSONResponse(
            status_code=200,
            content={**result, "request_id": _request_id(request)},
        )
