"""Admin API for the config-driven auth provider registry (issue #299)."""

from __future__ import annotations

from typing import Any, Callable, Dict

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.schemas import (
    AdminAuthProviderInfo,
    AdminAuthProvidersResponse,
    AuthProviderCreateRequest,
    AuthProviderTestResponse,
    AuthProviderUpdateRequest,
)
from core.services.auth_providers import AuthProviderError, AuthProviderRegistry
from core.services.failure_classifier import FailureType


def _error(
    error_envelope: Callable[..., Dict[str, Any]],
    request: Request,
    message: str,
    failure_type: str,
    tags: list[str],
    status: int,
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content=error_envelope(
            message,
            failure_type,
            tags,
            getattr(request.state, "request_id", ""),
        ),
        headers={"X-Request-ID": getattr(request.state, "request_id", "")},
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
        or controller.has_capability(role, "auth_provider_manage")
    )


def _info(provider: Dict[str, Any]) -> AdminAuthProviderInfo:
    scim = provider.get("scim") or {}
    return AdminAuthProviderInfo(
        id=str(provider.get("id") or ""),
        type=str(provider.get("type") or "oidc"),
        preset=provider.get("preset"),
        enabled=bool(provider.get("enabled", True)),
        priority=int(provider.get("priority") or 0),
        tenant_scope=list(provider.get("tenant_scope") or []),
        description=provider.get("description"),
        issuer=provider.get("issuer"),
        audience=provider.get("audience"),
        jwks_uri=provider.get("jwks_uri"),
        algorithms=list(provider.get("algorithms") or []),
        claims=dict(provider.get("claims") or {}),
        group_role_map=dict(provider.get("group_role_map") or {}),
        default_role=provider.get("default_role"),
        allow_anonymous=bool(provider.get("allow_anonymous", False)),
        allow_api_keys=bool(provider.get("allow_api_keys", True)),
        scim_enabled=bool(scim.get("enabled")) if isinstance(scim, dict) else False,
    )


def register_auth_provider_routes(
    application: FastAPI, error_envelope: Callable[..., Dict[str, Any]]
) -> None:
    def registry(request: Request) -> AuthProviderRegistry:
        value = getattr(request.app.state, "auth_providers", None)
        if not isinstance(value, AuthProviderRegistry):
            raise RuntimeError("Auth provider registry is not initialised.")
        return value

    @application.get(
        "/v1/admin/auth-providers", response_model=AdminAuthProvidersResponse
    )
    def list_providers(request: Request):
        if not _authorized(request):
            return _error(
                error_envelope,
                request,
                "Admin capability required.",
                FailureType.FORBIDDEN.value,
                ["forbidden", "admin_required"],
                403,
            )
        reg = registry(request)
        return AdminAuthProvidersResponse(
            enabled=reg.enabled,
            default_provider=reg.default_provider,
            providers=[_info(item) for item in reg.list_providers()],
            request_id=getattr(request.state, "request_id", None),
        )

    @application.post(
        "/v1/admin/auth-providers", response_model=AdminAuthProvidersResponse
    )
    async def create_provider(payload: AuthProviderCreateRequest, request: Request):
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
            registry(request).upsert_provider(payload.provider_id, payload.config)
        except AuthProviderError as exc:
            return _error(
                error_envelope,
                request,
                str(exc),
                FailureType.INVALID_REQUEST.value,
                list(exc.failure_tags),
                400,
            )
        reg = registry(request)
        return AdminAuthProvidersResponse(
            enabled=reg.enabled,
            default_provider=reg.default_provider,
            providers=[_info(item) for item in reg.list_providers()],
            request_id=getattr(request.state, "request_id", None),
        )

    @application.post(
        "/v1/admin/auth-providers/{provider_id}:test",
        response_model=AuthProviderTestResponse,
    )
    def test_provider(provider_id: str, request: Request):
        if not _authorized(request):
            return _error(
                error_envelope,
                request,
                "Admin capability required.",
                FailureType.FORBIDDEN.value,
                ["forbidden", "admin_required"],
                403,
            )
        result = registry(request).validate(provider_id)
        return AuthProviderTestResponse(
            ok=bool(result["ok"]),
            provider_id=result.get("provider_id"),
            type=result.get("type"),
            errors=list(result.get("errors") or []),
            tags=list(result.get("tags") or []),
            request_id=getattr(request.state, "request_id", None),
        )

    @application.get(
        "/v1/admin/auth-providers/{provider_id}", response_model=AdminAuthProviderInfo
    )
    def get_provider(provider_id: str, request: Request):
        if not _authorized(request):
            return _error(
                error_envelope,
                request,
                "Admin capability required.",
                FailureType.FORBIDDEN.value,
                ["forbidden", "admin_required"],
                403,
            )
        for item in registry(request).list_providers():
            if str(item.get("id")) == provider_id:
                return _info(item)
        return _error(
            error_envelope,
            request,
            f"Auth provider '{provider_id}' was not found.",
            FailureType.INVALID_REQUEST.value,
            ["auth_provider_not_found"],
            404,
        )

    @application.patch(
        "/v1/admin/auth-providers/{provider_id}", response_model=AdminAuthProviderInfo
    )
    async def update_provider(provider_id: str, payload: AuthProviderUpdateRequest, request: Request):
        if not _authorized(request):
            return _error(
                error_envelope,
                request,
                "Admin capability required.",
                FailureType.FORBIDDEN.value,
                ["forbidden", "admin_required"],
                403,
            )
        available = {str(item.get("id")) for item in registry(request).list_providers()}
        if provider_id not in available:
            return _error(
                error_envelope,
                request,
                f"Auth provider '{provider_id}' was not found.",
                FailureType.INVALID_REQUEST.value,
                ["auth_provider_not_found"],
                404,
            )
        try:
            updated = registry(request).upsert_provider(provider_id, payload.config)
        except AuthProviderError as exc:
            return _error(
                error_envelope,
                request,
                str(exc),
                FailureType.INVALID_REQUEST.value,
                list(exc.failure_tags),
                400,
            )
        return _info(updated)

    @application.delete("/v1/admin/auth-providers/{provider_id}")
    def delete_provider(provider_id: str, request: Request):
        if not _authorized(request):
            return _error(
                error_envelope,
                request,
                "Admin capability required.",
                FailureType.FORBIDDEN.value,
                ["forbidden", "admin_required"],
                403,
            )
        if not registry(request).delete_provider(provider_id):
            return _error(
                error_envelope,
                request,
                f"Auth provider '{provider_id}' was not found.",
                FailureType.INVALID_REQUEST.value,
                ["auth_provider_not_found"],
                404,
            )
        return {"deleted": provider_id, "request_id": getattr(request.state, "request_id", None)}
