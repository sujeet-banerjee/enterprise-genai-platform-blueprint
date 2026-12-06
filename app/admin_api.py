"""Admin RBAC APIs: roles, tenant users, superusers, organizations (#301)."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.schemas import (
    AdminMutationResponse,
    AdminTenantListResponse,
    AdminUserCreateRequest,
    AdminUserRecord,
    AdminUsersResponse,
    AdminUserUpdateRequest,
    OrganizationInfo,
    OrganizationsResponse,
    RoleInfo,
    RoleResponse,
    RolesResponse,
    RoleUpsertRequest,
    SuperuserCreateRequest,
    SuperuserInfo,
    SuperusersResponse,
    TenantUpdateRequest,
    UserRolesRequest,
)
from core.services.admin import AdminActor, AdminError, AdminService
from core.services.failure_classifier import FailureType


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "") or "")


def _error(
    error_envelope: Callable[..., Dict[str, Any]],
    request: Request,
    exc: AdminError,
) -> JSONResponse:
    failure_type = {
        400: FailureType.INVALID_REQUEST.value,
        403: FailureType.FORBIDDEN.value,
        404: FailureType.UNKNOWN_FAILURE.value,
    }.get(exc.status, FailureType.UNKNOWN_FAILURE.value)
    request_id = _request_id(request)
    return JSONResponse(
        status_code=exc.status,
        content=error_envelope(
            str(exc), failure_type, [exc.tag], request_id
        ),
        headers={"X-Request-ID": request_id},
    )


def _service(request: Request) -> Optional[AdminService]:
    service = getattr(request.app.state, "admin", None)
    return service if isinstance(service, AdminService) else None


def _not_ready(
    error_envelope: Callable[..., Dict[str, Any]], request: Request
) -> JSONResponse:
    request_id = _request_id(request)
    return JSONResponse(
        status_code=503,
        content=error_envelope(
            "Admin service is not ready.",
            FailureType.NOT_READY.value,
            ["admin_not_ready"],
            request_id,
        ),
        headers={"X-Request-ID": request_id},
    )


def _actor(request: Request) -> AdminActor:
    tenant = getattr(request.state, "tenant", None)
    tenant_id = getattr(tenant, "id", None) or getattr(
        request.state, "tenant_id", None
    )
    return AdminActor(
        role=str(getattr(request.state, "role", "admin") or "admin"),
        subject=getattr(request.state, "subject", None),
        tenant=str(tenant_id) if tenant_id else None,
        organization=getattr(tenant, "organization_id", None),
    )


def register_admin_routes(
    application: FastAPI, error_envelope: Callable[..., Dict[str, Any]]
) -> None:
    def enabled(request: Request) -> bool:
        service = _service(request)
        return bool(service is not None and service.access.enabled)

    @application.get("/v1/admin/roles", response_model=RolesResponse)
    def list_roles(request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            roles = [RoleInfo(**row) for row in service.list_roles(_actor(request))]
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return RolesResponse(
            enabled=enabled(request),
            roles=roles,
            request_id=_request_id(request),
        )

    @application.post("/v1/admin/roles", response_model=RoleResponse)
    def create_role(payload: RoleUpsertRequest, request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            role = service.upsert_role(
                _actor(request),
                payload.name,
                payload.capabilities,
                top_k_max=payload.top_k_max,
                allowed_models=payload.allowed_models,
                request_id=_request_id(request),
            )
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return RoleResponse(
            role=RoleInfo(**role), request_id=_request_id(request)
        )

    @application.patch("/v1/admin/roles", response_model=RoleResponse)
    def update_role(payload: RoleUpsertRequest, request: Request):
        return create_role(payload, request)

    @application.delete("/v1/admin/roles", response_model=AdminMutationResponse)
    def delete_role(name: str, request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            service.delete_role(
                _actor(request), name, request_id=_request_id(request)
            )
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return AdminMutationResponse(request_id=_request_id(request))

    @application.post(
        "/v1/admin/tenants/{tenant_id}", response_model=AdminTenantListResponse
    )
    def update_tenant(
        tenant_id: str, payload: TenantUpdateRequest, request: Request
    ):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            service.update_tenant(
                _actor(request),
                tenant_id,
                payload.model_dump(exclude_none=True),
                request_id=_request_id(request),
            )
            tenants = service.list_tenants(_actor(request))
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return AdminTenantListResponse(
            enabled=bool(getattr(service.tenancy, "enabled", False)),
            tenants=tenants,
            request_id=_request_id(request),
        )

    @application.get(
        "/v1/admin/tenants/{tenant_id}/users", response_model=AdminUsersResponse
    )
    def list_users(tenant_id: str, request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            users = [
                AdminUserRecord(**row)
                for row in service.list_users(_actor(request), tenant_id)
            ]
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return AdminUsersResponse(
            enabled=enabled(request),
            tenant=tenant_id,
            users=users,
            request_id=_request_id(request),
        )

    @application.get("/v1/admin/users/{user_id}", response_model=AdminUserRecord)
    def get_user(
        user_id: str, request: Request, tenant: Optional[str] = None
    ):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        actor = _actor(request)
        try:
            user = service.get_user(
                actor, str(tenant or actor.tenant or "default"), user_id
            )
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return AdminUserRecord(**user)

    @application.patch("/v1/admin/users/{user_id}", response_model=AdminUserRecord)
    def update_user(
        user_id: str,
        payload: AdminUserUpdateRequest,
        request: Request,
        tenant: Optional[str] = None,
    ):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        actor = _actor(request)
        try:
            user = service.update_user(
                actor,
                str(tenant or actor.tenant or "default"),
                user_id,
                payload.model_dump(exclude_unset=True),
                request_id=_request_id(request),
            )
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return AdminUserRecord(**user)

    @application.post(
        "/v1/admin/tenants/{tenant_id}/users", response_model=AdminUserRecord
    )
    def create_user(
        tenant_id: str, payload: AdminUserCreateRequest, request: Request
    ):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            user = service.create_user(
                _actor(request),
                tenant_id,
                payload.user_id,
                user_name=payload.user_name,
                display_name=payload.display_name,
                active=payload.active,
                roles=payload.roles,
                groups=payload.groups,
                cost_center=payload.cost_center,
                request_id=_request_id(request),
            )
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return AdminUserRecord(**user)

    @application.delete(
        "/v1/admin/tenants/{tenant_id}/users/{user_id}",
        response_model=AdminMutationResponse,
    )
    def delete_user(tenant_id: str, user_id: str, request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            service.delete_user(
                _actor(request),
                tenant_id,
                user_id,
                request_id=_request_id(request),
            )
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return AdminMutationResponse(request_id=_request_id(request))

    @application.post(
        "/v1/admin/tenants/{tenant_id}/users/{user_id}/roles",
        response_model=AdminUserRecord,
    )
    def assign_user_roles(
        tenant_id: str, user_id: str, payload: UserRolesRequest, request: Request
    ):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            user = service.assign_roles(
                _actor(request),
                tenant_id,
                user_id,
                payload.roles,
                groups=payload.groups,
                request_id=_request_id(request),
            )
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return AdminUserRecord(**user)

    @application.get("/v1/admin/superusers", response_model=SuperusersResponse)
    def list_superusers(request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            superusers = [
                SuperuserInfo(**row) for row in service.list_superusers(_actor(request))
            ]
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return SuperusersResponse(
            enabled=enabled(request),
            superusers=superusers,
            request_id=_request_id(request),
        )

    @application.post("/v1/admin/superusers", response_model=SuperuserInfo)
    def add_superuser(payload: SuperuserCreateRequest, request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            row = service.add_superuser(
                _actor(request), payload.subject, request_id=_request_id(request)
            )
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return SuperuserInfo(**row)

    @application.delete(
        "/v1/admin/superusers", response_model=AdminMutationResponse
    )
    def remove_superuser(subject: str, request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            service.remove_superuser(
                _actor(request), subject, request_id=_request_id(request)
            )
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return AdminMutationResponse(request_id=_request_id(request))

    @application.get(
        "/v1/admin/organizations", response_model=OrganizationsResponse
    )
    def list_organizations(request: Request):
        service = _service(request)
        if service is None:
            return _not_ready(error_envelope, request)
        try:
            organizations = [
                OrganizationInfo(**row)
                for row in service.list_organizations(_actor(request))
            ]
        except AdminError as exc:
            return _error(error_envelope, request, exc)
        return OrganizationsResponse(
            enabled=enabled(request),
            organizations=organizations,
            request_id=_request_id(request),
        )
