"""Admin API for per-tenant API keys (issue #300)."""

from __future__ import annotations

from typing import Any, Callable, Dict

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.schemas import (
    ApiKeyCreateRequest,
    ApiKeyInfo,
    ApiKeyMutationResponse,
    ApiKeyRotateRequest,
    TenantApiKeysResponse,
)
from core.services.api_keys import ApiKeyError, TenantApiKeyService
from core.services.failure_classifier import FailureType


def _error(
    error_envelope: Callable[..., Dict[str, Any]],
    request: Request,
    message: str,
    failure_type: str,
    tags: list[str],
    status: int,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    return JSONResponse(
        status_code=status,
        content=error_envelope(message, failure_type, tags, request_id),
        headers={"X-Request-ID": request_id},
    )


def _authorized(request: Request) -> bool:
    from core.services.access_control import AccessController

    role = str(getattr(request.state, "role", "") or "")
    controller: Any = getattr(request.app.state, "access", None)
    if not isinstance(controller, AccessController):
        return True
    return (
        controller.has_capability(role, "rebuild")
        or controller.has_capability(role, "admin")
        or controller.has_capability(role, "api_key_manage")
    )


def _info(record: Dict[str, Any]) -> ApiKeyInfo:
    return ApiKeyInfo(**record)


def register_api_key_routes(
    application: FastAPI, error_envelope: Callable[..., Dict[str, Any]]
) -> None:
    def service(request: Request) -> TenantApiKeyService:
        value = getattr(request.app.state, "api_keys", None)
        if not isinstance(value, TenantApiKeyService) or not value.enabled:
            raise RuntimeError("Tenant API keys are not ready.")
        return value

    def tenant_ok(request: Request, tenant_id: str) -> bool:
        resolver = getattr(request.app.state, "tenants", None)
        if resolver is None or not getattr(resolver, "enabled", False):
            return True
        return bool(getattr(resolver, "is_known", lambda _: False)(tenant_id))

    def scoped(request: Request, tenant_id: str) -> bool:
        resolver = getattr(request.app.state, "tenants", None)
        current = getattr(request.state, "tenant_id", None)
        if resolver is None or not getattr(resolver, "enabled", False) or not current:
            return True
        if current == tenant_id:
            return True
        role = getattr(request.state, "role", None)
        raw_key = request.headers.get("X-API-Key")
        return bool(getattr(resolver, "may_override", lambda **_: False)(
            role=role, api_key=raw_key
        ))

    def audit(
        request: Request,
        tenant_id: str,
        action: str,
        outcome: str,
        details: Dict[str, Any],
    ) -> None:
        logger = getattr(request.app.state, "audit", None)
        if logger is None:
            return
        logger.record(
            event_type="api_key",
            action=action,
            outcome=outcome,
            details=details,
            request_id=getattr(request.state, "request_id", None),
            tenant=tenant_id,
            attribution=getattr(request.state, "attribution", None),
        )

    def guard(request: Request, tenant_id: str) -> JSONResponse | None:
        if not _authorized(request):
            return _error(
                error_envelope,
                request,
                "Admin capability required.",
                FailureType.FORBIDDEN.value,
                ["forbidden", "admin_required"],
                403,
            )
        try:
            service(request)
        except RuntimeError:
            return _error(
                error_envelope,
                request,
                "Tenant API keys are not enabled.",
                FailureType.NOT_READY.value,
                ["api_keys_disabled"],
                503,
            )
        if not tenant_ok(request, tenant_id):
            return _error(
                error_envelope,
                request,
                "Unknown tenant.",
                FailureType.UNKNOWN_TENANT.value,
                ["unknown_tenant"],
                400,
            )
        if not scoped(request, tenant_id):
            return _error(
                error_envelope,
                request,
                "Tenant scope mismatch.",
                FailureType.FORBIDDEN.value,
                ["forbidden_tenant_scope"],
                403,
            )
        return None

    @application.get(
        "/v1/admin/tenants/{tenant_id}/api-keys", response_model=TenantApiKeysResponse
    )
    def list_keys(tenant_id: str, request: Request):
        denied = guard(request, tenant_id)
        if denied is not None:
            return denied
        keys = service(request).list(tenant_id)
        audit(request, tenant_id, "list", "success", {"count": len(keys)})
        return TenantApiKeysResponse(
            enabled=True,
            tenant_id=tenant_id,
            keys=[_info(item) for item in keys],
            request_id=getattr(request.state, "request_id", None),
        )

    @application.post(
        "/v1/admin/tenants/{tenant_id}/api-keys", response_model=ApiKeyMutationResponse
    )
    def create_key(tenant_id: str, payload: ApiKeyCreateRequest, request: Request):
        denied = guard(request, tenant_id)
        if denied is not None:
            return denied
        try:
            record, raw = service(request).create(
                tenant_id,
                payload.name,
                roles=payload.roles,
                capabilities=payload.capabilities,
                org=payload.org,
                workspace=payload.workspace,
                app=payload.app,
                expires_at=payload.expires_at,
                created_by=getattr(request.state, "subject", None),
                created_by_role=str(getattr(request.state, "role", "admin") or "admin"),
                metadata=payload.metadata,
            )
        except ApiKeyError as exc:
            return _error(
                error_envelope,
                request,
                str(exc),
                FailureType.INVALID_REQUEST.value,
                list(exc.failure_tags),
                400,
            )
        except ValueError as exc:
            return _error(
                error_envelope,
                request,
                str(exc),
                FailureType.INVALID_REQUEST.value,
                ["api_key_invalid"],
                400,
            )
        audit(
            request,
            tenant_id,
            "create",
            "success",
            {
                "key_id": record.get("key_id"),
                "visible_prefix": record.get("visible_prefix"),
                "roles": record.get("roles") or [],
                "capabilities": record.get("capabilities") or [],
            },
        )
        response = ApiKeyMutationResponse(
            key=_info(record),
            api_key=raw,
            request_id=getattr(request.state, "request_id", None),
        )
        return JSONResponse(status_code=201, content=response.model_dump())

    @application.post(
        "/v1/admin/tenants/{tenant_id}/api-keys/{key_id}:rotate",
        response_model=ApiKeyMutationResponse,
    )
    def rotate_key(
        tenant_id: str, key_id: str, payload: ApiKeyRotateRequest, request: Request
    ):
        denied = guard(request, tenant_id)
        if denied is not None:
            return denied
        try:
            record, raw = service(request).rotate(
                tenant_id,
                key_id,
                roles=payload.roles,
                capabilities=payload.capabilities,
                expires_at=payload.expires_at,
                rotated_by=getattr(request.state, "subject", None),
                rotated_by_role=str(getattr(request.state, "role", "admin") or "admin"),
            )
        except ApiKeyError as exc:
            status = 404 if exc.code == "not_found" else 400
            return _error(
                error_envelope,
                request,
                str(exc),
                FailureType.INVALID_REQUEST.value
                if status == 400
                else FailureType.UNKNOWN_FAILURE.value,
                list(exc.failure_tags),
                status,
            )
        except ValueError as exc:
            return _error(
                error_envelope,
                request,
                str(exc),
                FailureType.INVALID_REQUEST.value,
                ["api_key_invalid"],
                400,
            )
        audit(
            request,
            tenant_id,
            "rotate",
            "success",
            {"key_id": record.get("key_id"), "visible_prefix": record.get("visible_prefix")},
        )
        return ApiKeyMutationResponse(
            key=_info(record),
            api_key=raw,
            request_id=getattr(request.state, "request_id", None),
        )

    @application.delete(
        "/v1/admin/tenants/{tenant_id}/api-keys/{key_id}",
        response_model=ApiKeyMutationResponse,
    )
    def revoke_key(tenant_id: str, key_id: str, request: Request):
        denied = guard(request, tenant_id)
        if denied is not None:
            return denied
        try:
            record = service(request).revoke(
                tenant_id,
                key_id,
                revoked_by=getattr(request.state, "subject", None),
            )
        except ApiKeyError as exc:
            status = 404 if exc.code == "not_found" else 400
            return _error(
                error_envelope,
                request,
                str(exc),
                FailureType.INVALID_REQUEST.value
                if status == 400
                else FailureType.UNKNOWN_FAILURE.value,
                list(exc.failure_tags),
                status,
            )
        audit(
            request,
            tenant_id,
            "revoke",
            "success",
            {"key_id": record.get("key_id"), "visible_prefix": record.get("visible_prefix")},
        )
        return ApiKeyMutationResponse(
            key=_info(record),
            request_id=getattr(request.state, "request_id", None),
        )
