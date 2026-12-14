"""Async operations API for long-running query work (issue #279)."""

from __future__ import annotations

import uuid
from typing import Any, Callable, Dict, Literal, Optional

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from app.schemas import (
    OperationEvent,
    OperationEventsResponse,
    OperationListResponse,
    OperationStatusResponse,
    OperationSubmitResponse,
    QueryRequest,
    RebuildAndRunRequest,
    RebuildRequest,
)
from app.whatif_api import (
    REBUILD_RUN_STAGE_PROGRESS,
    GovernanceOverrideError,
    RebuildNotAllowedError,
    RebuildValidationError,
    apply_pipeline_swap,
)
from core.services.failure_classifier import FailureType
from core.services.operation_jobs import (
    STATUS_QUEUED,
    OperationJobsService,
    OperationQueueFullError,
)

MAX_RECENT_WINDOW_SECONDS = 7 * 24 * 3600


class RebuildRunError(RuntimeError):
    """Raised by the rebuild-and-run runner to carry failure taxonomy (#317)."""

    def __init__(
        self,
        message: str,
        *,
        failure_type: str = FailureType.UNKNOWN_FAILURE.value,
        failure_tags: Optional[list[str]] = None,
    ):
        super().__init__(message)
        self.failure_type = failure_type
        self.failure_tags = list(failure_tags or [])


def operation_owner(request: Request) -> str:
    """Resolve a stable, non-spoofable owner key for an async operation.

    An authenticated subject always wins. The `X-Client-Session` fallback is a
    possession token for anonymous/UI sessions and is tenant-qualified; callers
    still cannot enumerate another owner's operations.
    """
    subject = getattr(request.state, "subject", None)
    tenant = getattr(request.state, "tenant_id", None) or "default"
    if subject:
        return f"subject:{subject}"
    session = str(request.headers.get("X-Client-Session") or "").strip()
    if session:
        return f"session:{tenant}:{session}"
    return f"tenant:{tenant}:anonymous"


def _public_operation(entry: Dict[str, Any]) -> OperationStatusResponse:
    fields = OperationStatusResponse.model_fields.keys()
    return OperationStatusResponse(**{key: entry.get(key) for key in fields if key in entry})


def _public_event(event: Dict[str, Any]) -> OperationEvent:
    fields = OperationEvent.model_fields.keys()
    clean = dict(event)
    return OperationEvent(**{key: clean.get(key) for key in fields if key in clean})


def _operation_visible(entry: Dict[str, Any], request: Request) -> bool:
    caller_tenant = getattr(request.state, "tenant_id", None)
    resolver = getattr(request.app.state, "tenants", None)
    if resolver is not None and getattr(resolver, "enabled", False):
        if entry.get("tenant") not in (None, caller_tenant):
            return False
    return str(entry.get("owner") or "") == operation_owner(request)


def register_operations_routes(
    application: FastAPI,
    *,
    error_envelope: Callable[..., dict],
    execute_query: Callable[[Request, QueryRequest, str], tuple[dict, int]],
    on_complete: Optional[Callable[[Request, Dict[str, Any]], None]] = None,
) -> None:
    def _request_id(request: Request) -> str:
        return str(getattr(request.state, "request_id", None) or uuid.uuid4())

    def _error(
        request: Request,
        message: str,
        failure_type: FailureType,
        tags: list[str],
        status_code: int,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status_code,
            content=error_envelope(
                message, failure_type.value, tags, _request_id(request)
            ),
            headers={"X-Request-ID": _request_id(request)},
        )

    def _service(request: Request) -> tuple[Optional[OperationJobsService], Optional[JSONResponse]]:
        service = getattr(request.app.state, "operations", None)
        if service is None or not getattr(service, "enabled", True):
            return None, _error(
                request,
                "Operations service is not ready.",
                FailureType.NOT_READY,
                ["operations_not_ready"],
                503,
            )
        return service, None

    def _experiment_operation(request: Request, op_id: str) -> Optional[Dict[str, Any]]:
        service = getattr(request.app.state, "evaluate", None)
        if service is None:
            return None
        entry = service.get_experiment(op_id)
        if entry is None:
            return None
        return OperationJobsService.experiment_as_operation(entry)

    @application.post(
        "/v1/operations/query",
        response_model=OperationSubmitResponse,
        status_code=202,
    )
    def submit_query_operation(request: Request, payload: QueryRequest):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        request_id = _request_id(request)
        tenant = getattr(request.state, "tenant_id", None)
        tenant_obj = getattr(request.state, "tenant", None)

        def _runner() -> Dict[str, Any]:
            body, _status = execute_query(request, payload, request_id)
            return body

        def _complete(final: Dict[str, Any]) -> None:
            if on_complete is not None:
                on_complete(request, final)

        try:
            entry = service.submit_query(
                request_id=request_id,
                kind="query",
                owner=operation_owner(request),
                tenant=tenant,
                workspace=getattr(tenant_obj, "workspace", None),
                app=getattr(tenant_obj, "app", None),
                payload=payload.model_dump(),
                runner=_runner,
                on_complete=_complete,
            )
        except OperationQueueFullError as exc:
            return _error(
                request,
                str(exc),
                FailureType.RATE_LIMITED,
                ["rate_limited", "operation_queue_full"],
                429,
            )
        return _public_operation(entry)

    @application.post(
        "/v1/operations:rebuild-and-run",
        response_model=OperationSubmitResponse,
        status_code=202,
    )
    def rebuild_and_run_operation(request: Request, payload: RebuildAndRunRequest):
        """Swap to a rebuilt pipeline, then run one query as an async op (#317).

        Cheap gates (operations ready, rebuild enabled, governance opt-in) are
        evaluated synchronously so the caller gets an immediate 403/400/503;
        the materialise -> build -> swap -> query work runs in the bounded
        worker pool with deterministic stage progress.
        """
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        rebuild = getattr(request.app.state, "rebuild", None)
        if rebuild is None:
            return _error(
                request,
                "Rebuild service is not ready.",
                FailureType.NOT_READY,
                ["rebuild_not_ready"],
                503,
            )

        request_id = _request_id(request)
        tenant = getattr(request.state, "tenant_id", None)
        tenant_obj = getattr(request.state, "tenant", None)
        audit = getattr(request.app.state, "audit", None)

        def _audit(outcome: str, details: dict) -> None:
            if audit is not None and getattr(audit, "enabled", False):
                audit.record(
                    "config",
                    "rebuild_and_run",
                    outcome,
                    details=details,
                    request_id=request_id,
                    tenant=tenant,
                )

        if not getattr(rebuild, "allow_rebuild", False):
            _audit("denied", {"reason": "rebuild_disabled"})
            return _error(
                request,
                "Runtime pipeline rebuild is disabled; set api.allow_rebuild: true to enable it.",
                FailureType.UNKNOWN_FAILURE,
                ["rebuild_disabled"],
                403,
            )
        if payload.governance and not payload.allow_governance_override:
            _audit("denied", {"reason": "governance_override_requires_opt_in"})
            return _error(
                request,
                "Governance overrides require allow_governance_override=true.",
                FailureType.UNKNOWN_FAILURE,
                ["governance_override_requires_opt_in"],
                400,
            )

        rebuild_request = RebuildRequest(
            overrides=payload.overrides,
            governance=payload.governance,
            allow_governance_override=payload.allow_governance_override,
        )
        query_request = QueryRequest(
            query=payload.query,
            top_k=payload.top_k,
            include_trace=payload.include_trace,
            rerank=payload.rerank,
            flag_run=payload.flag_run,
        )

        def _progress(stage: str, percent: int) -> None:
            service.update_progress(request_id, stage=stage, percent=percent)

        def _runner() -> Dict[str, Any]:
            try:
                rebuild_result = rebuild.rebuild(
                    rebuild_request,
                    lambda pipeline, introspection: apply_pipeline_swap(
                        request.app, pipeline, introspection
                    ),
                    on_stage=_progress,
                )
            except RebuildNotAllowedError as exc:
                _audit("denied", {"reason": "rebuild_disabled"})
                raise RebuildRunError(
                    str(exc), failure_tags=["rebuild_disabled"]
                ) from exc
            except GovernanceOverrideError as exc:
                _audit(
                    "denied",
                    {"reason": "governance_override_requires_opt_in"},
                )
                raise RebuildRunError(
                    str(exc),
                    failure_tags=["governance_override_requires_opt_in"],
                ) from exc
            except RebuildValidationError as exc:
                _audit("failure", {"reason": "invalid_rebuild_config"})
                raise RebuildRunError(
                    str(exc), failure_tags=["invalid_rebuild_config"]
                ) from exc

            revision = int(getattr(request.app.state, "config_revision", 0))
            body, status_code = execute_query(request, query_request, request_id)
            _progress("query", REBUILD_RUN_STAGE_PROGRESS["query"])
            failed = bool(body.get("error") or body.get("failure_type"))
            _audit(
                "degraded" if failed else "success",
                {
                    "config_revision": revision,
                    "applied_overrides": rebuild_result.get("applied_overrides"),
                    "query_status": status_code,
                },
            )
            return {
                "config_revision": revision,
                "components": rebuild_result.get("components", {}),
                "applied_overrides": rebuild_result.get("applied_overrides", {}),
                "governance_overrides_applied": bool(
                    rebuild_result.get("governance_overrides_applied")
                ),
                "query": body,
                "query_status": status_code,
                "error": body.get("error"),
                "failure_type": body.get("failure_type"),
                "failure_tags": list(body.get("failure_tags") or []),
            }

        def _complete(final: Dict[str, Any]) -> None:
            if on_complete is not None:
                on_complete(request, final)

        try:
            entry = service.submit_query(
                request_id=request_id,
                kind="rebuild_and_run",
                owner=operation_owner(request),
                tenant=tenant,
                workspace=getattr(tenant_obj, "workspace", None),
                app=getattr(tenant_obj, "app", None),
                payload=payload.model_dump(),
                runner=_runner,
                on_complete=_complete,
            )
        except OperationQueueFullError as exc:
            return _error(
                request,
                str(exc),
                FailureType.RATE_LIMITED,
                ["rate_limited", "operation_queue_full"],
                429,
            )
        return _public_operation(entry)

    @application.post(
        "/v1/operations/{op_id}:cancel",
        response_model=OperationStatusResponse,
    )
    def cancel_operation(request: Request, op_id: str):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        entry = service.get(op_id)
        if entry is None or not _operation_visible(entry, request):
            return _error(
                request,
                f"Operation '{op_id}' was not found.",
                FailureType.UNKNOWN_FAILURE,
                ["operation_not_found"],
                404,
            )
        if entry.get("kind") == "experiment" or str(entry.get("status") or "") != STATUS_QUEUED:
            return _error(
                request,
                "Only queued query operations can be cancelled.",
                FailureType.INVALID_REQUEST,
                ["operation_cancel_conflict", "invalid_operation_state"],
                409,
            )
        cancelled = service.cancel(
            op_id,
            owner=operation_owner(request),
            tenant=getattr(request.state, "tenant_id", None),
        )
        if cancelled is None:
            return _error(
                request,
                "Only queued query operations can be cancelled.",
                FailureType.INVALID_REQUEST,
                ["operation_cancel_conflict", "invalid_operation_state"],
                409,
            )
        return _public_operation(cancelled)

    @application.get(
        "/v1/operations/{op_id}:events",
        response_model=OperationEventsResponse,
    )
    def get_operation_events(request: Request, op_id: str):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        entry = service.get(op_id)
        if entry is not None:
            if not _operation_visible(entry, request):
                return _error(
                    request,
                    f"Operation '{op_id}' was not found.",
                    FailureType.UNKNOWN_FAILURE,
                    ["operation_not_found"],
                    404,
                )
            events = service.get_events(
                op_id,
                owner=operation_owner(request),
                tenant=getattr(request.state, "tenant_id", None),
            ) or []
        else:
            entry = _experiment_operation(request, op_id)
            if entry is None or not _operation_visible(entry, request):
                return _error(
                    request,
                    f"Operation '{op_id}' was not found.",
                    FailureType.UNKNOWN_FAILURE,
                    ["operation_not_found"],
                    404,
                )
            events = OperationJobsService.events_for_entry(entry)
        public_events = [
            _public_event(event) for event in events if isinstance(event, dict)
        ]
        return OperationEventsResponse(
            events=public_events,
            count=len(public_events),
            request_id=_request_id(request),
        )

    @application.get("/v1/operations/{op_id}", response_model=OperationStatusResponse)
    def get_operation(request: Request, op_id: str):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        entry = service.get(op_id) or _experiment_operation(request, op_id)
        if entry is None or not _operation_visible(entry, request):
            return _error(
                request,
                f"Operation '{op_id}' was not found.",
                FailureType.UNKNOWN_FAILURE,
                ["operation_not_found"],
                404,
            )
        return _public_operation(entry)

    @application.get("/v1/operations", response_model=OperationListResponse)
    def list_operations(
        request: Request,
        status: Optional[str] = None,
        kind: Optional[str] = None,
        mine: bool = True,
        owner: Optional[str] = None,
        tenant: Optional[str] = None,
        created_after: Optional[float] = Query(None, ge=0),
        sort_by: Literal[
            "created_at", "updated_at", "status", "kind", "owner", "id"
        ] = "updated_at",
        order: Literal["asc", "desc"] = "desc",
        page: int = Query(1, ge=1),
        page_size: Optional[int] = Query(None, ge=1),
        recent_window_seconds: Optional[int] = Query(
            None, ge=1, le=MAX_RECENT_WINDOW_SECONDS
        ),
        limit: Optional[int] = Query(None, ge=1),
    ):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        if not mine and "governance" not in set(
            getattr(request.state, "capabilities", None) or []
        ):
            return _error(
                request,
                "Cross-owner operation listing requires the governance capability.",
                FailureType.FORBIDDEN,
                ["forbidden_operation_scope"],
                403,
            )
        caller_owner = operation_owner(request)
        caller_tenant = getattr(request.state, "tenant_id", None)
        if tenant is not None and tenant != caller_tenant:
            return _error(
                request,
                "Cross-tenant operation listing is not permitted.",
                FailureType.FORBIDDEN,
                ["forbidden_operation_scope"],
                403,
            )
        if owner is not None and mine and owner != caller_owner:
            return _error(
                request,
                "Cross-owner operation listing requires the governance capability.",
                FailureType.FORBIDDEN,
                ["forbidden_operation_scope"],
                403,
            )
        default_limit = int(getattr(request.app.state, "operations_list_limit_default", 100))
        max_limit = int(getattr(request.app.state, "operations_list_limit_max", 500))
        eff_page_size = min(
            int(page_size or limit or default_limit), max(1, max_limit)
        )
        eff_recent = recent_window_seconds or int(
            getattr(service, "recent_window_seconds", 3600)
        )
        eval_service = getattr(request.app.state, "evaluate", None)
        experiment_entries = (
            eval_service.list_experiments(limit=max(1, max_limit))
            if eval_service is not None and hasattr(eval_service, "list_experiments")
            else []
        )
        items, total = service.query_operations(
            owner=caller_owner,
            tenant=caller_tenant,
            status=status,
            kind=kind,
            mine=mine,
            owner_filter=owner,
            tenant_filter=tenant,
            created_after=created_after,
            sort_by=sort_by,
            order=order,
            page=page,
            page_size=eff_page_size,
            recent_window_seconds=eff_recent,
            experiment_entries=experiment_entries,
        )
        public_items = [_public_operation(item) for item in items]
        return OperationListResponse(
            operations=public_items,
            count=len(public_items),
            total=total,
            page=page,
            page_size=eff_page_size,
            has_more=page * eff_page_size < total,
            request_id=_request_id(request),
        )
