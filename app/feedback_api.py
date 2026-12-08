"""Public console feedback API (issue #319).

Submit, list and summarize bounded reviewer feedback. Records are scoped by the
caller's tenant (``X-Tenant-ID`` after #223 resolution) and owner (same
non-spoofable key as async operations, #279), redacted on write/read and never
contain raw query or document snapshots. The service is config-driven via the
``feedback`` block in ``config/api.yaml``.
"""

from __future__ import annotations

import uuid
from typing import Callable, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.operations_api import operation_owner
from app.schemas import (
    FeedbackListResponse,
    FeedbackRecord,
    FeedbackSubmitRequest,
    FeedbackSubmitResponse,
    FeedbackSummaryResponse,
)
from core.services.failure_classifier import FailureType
from core.services.feedback import FeedbackError, FeedbackService


def register_feedback_routes(
    application: FastAPI, error_envelope: Callable[..., dict]
) -> None:
    def _request_id(request: Request) -> str:
        return str(getattr(request.state, "request_id", None) or uuid.uuid4())

    def _service(request: Request) -> Optional[FeedbackService]:
        service = getattr(request.app.state, "feedback", None)
        return service if isinstance(service, FeedbackService) else None

    def _error(request: Request, message: str, *, tag: str, status: int):
        failure_type = (
            FailureType.NOT_READY if status == 503 else FailureType.INVALID_REQUEST
        )
        return JSONResponse(
            status_code=status,
            content=error_envelope(
                message, failure_type.value, [tag], _request_id(request)
            ),
            headers={"X-Request-ID": _request_id(request)},
        )

    def _scope(request: Request) -> tuple[str, str]:
        tenant = getattr(request.state, "tenant_id", None) or "default"
        return str(tenant), operation_owner(request)

    def _not_ready(request: Request):
        return _error(
            request,
            "Feedback service is not ready.",
            tag="feedback_not_ready",
            status=503,
        )

    @application.post("/v1/feedback", response_model=FeedbackSubmitResponse)
    def submit_feedback(request: Request, payload: FeedbackSubmitRequest):
        service = _service(request)
        if service is None:
            return _not_ready(request)
        tenant, owner = _scope(request)
        try:
            item = service.submit(
                category=payload.category,
                rating=payload.rating,
                screen=payload.screen,
                comment=payload.comment,
                request_id=payload.request_id,
                tenant=tenant,
                owner=owner,
            )
        except FeedbackError as exc:
            return _error(request, str(exc), tag=exc.tag, status=exc.status)
        return FeedbackSubmitResponse(
            item=FeedbackRecord(**item),
            request_id=_request_id(request),
        )

    @application.get("/v1/feedback", response_model=FeedbackListResponse)
    def list_feedback(
        request: Request,
        category: Optional[str] = None,
        screen: Optional[str] = None,
        request_id: Optional[str] = None,
        page: int = 1,
        page_size: Optional[int] = None,
    ):
        service = _service(request)
        if service is None:
            return _not_ready(request)
        tenant, owner = _scope(request)
        try:
            result = service.list(
                tenant=tenant,
                owner=owner,
                category=category,
                screen=screen,
                request_id=request_id,
                page=page,
                page_size=page_size,
            )
        except FeedbackError as exc:
            return _error(request, str(exc), tag=exc.tag, status=exc.status)
        return FeedbackListResponse(
            items=[FeedbackRecord(**item) for item in result.items],
            total=result.total,
            page=result.page,
            page_size=result.page_size,
            has_more=result.has_more,
            request_id=_request_id(request),
        )

    @application.get("/v1/feedback/summary", response_model=FeedbackSummaryResponse)
    def summarize_feedback(request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(request)
        tenant, owner = _scope(request)
        try:
            summary = service.summary(tenant=tenant, owner=owner)
        except FeedbackError as exc:
            return _error(request, str(exc), tag=exc.tag, status=exc.status)
        return FeedbackSummaryResponse(
            **summary,
            request_id=_request_id(request),
        )

