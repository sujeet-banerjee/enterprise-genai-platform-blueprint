"""Org/tenant RBAC administration (issue #301).

This service is the single backend for the admin API:
roles, tenant users, per-user role assignment, superusers and organizations.
It is config-driven and disabled-safe: when RBAC is off the access controller
is inert, so every capability check passes and the service still returns
in-memory projections (useful for local/dev and tests).

Persistence is delegated to the typed repositories (issue #297). When a
repository is unavailable the service keeps a bounded in-process projection so
existing single-process deployments keep working. Mutations are audited (issue
#28) with redacted details only; raw claims, tokens and key material never
leave this module.

Design rules (from #301):

* a tenant admin may only manage its own tenant;
* an org admin may manage tenants inside its organization;
* a global superuser may manage everything (seeded from config/env);
* nobody may grant a privilege they do not hold (superusers excepted);
* reserved hierarchy roles cannot be deleted or modified.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

from core.services.access_control import (
    CAPABILITY_GLOBAL_SUPERUSER,
    CAPABILITY_IDENTITY_READ,
    CAPABILITY_IDENTITY_WRITE,
    CAPABILITY_ROLE_READ,
    CAPABILITY_ROLE_WRITE,
    CAPABILITY_TENANT_ADMIN,
    PRIVILEGED_CAPABILITIES,
    RESERVED_ROLES,
    AccessController,
    role_rank,
    unknown_capabilities,
)

SUPERUSER_ENV = "GENAI_SUPERUSERS"


class AdminError(ValueError):
    """A rejected admin request with a failure tag for the API envelope."""

    def __init__(self, message: str, *, tag: str = "admin_invalid", status: int = 400):
        super().__init__(message)
        self.tag = str(tag)
        self.status = int(status)


@dataclass(frozen=True)
class AdminActor:
    role: str
    subject: Optional[str] = None
    tenant: Optional[str] = None
    organization: Optional[str] = None


def _dedupe(values: Iterable[Any]) -> List[str]:
    seen: set[str] = set()
    result: List[str] = []
    for value in values:
        text = str(value)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item).strip()]
    return []


class AdminService:
    def __init__(
        self,
        access: AccessController,
        *,
        repositories: Any = None,
        identity: Any = None,
        tenancy: Any = None,
        audit: Any = None,
        redactor: Any = None,
        superusers: Optional[Iterable[str]] = None,
        organizations: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.access = access
        self.repositories = repositories
        self.identity = identity
        self.tenancy = tenancy
        self.audit = audit
        self.redactor = redactor
        self.roles_repo = getattr(repositories, "rbac_roles", None)
        self.users_repo = getattr(repositories, "identity_users", None)
        self.superusers_repo = getattr(repositories, "superusers", None)
        self.organizations_repo = getattr(repositories, "organizations", None)
        self.tenants_repo = getattr(repositories, "tenants", None)
        self._users: Dict[str, Dict[str, Any]] = {}
        self._superusers: List[str] = []
        self._organizations: Dict[str, Dict[str, Any]] = {}
        self._load_persisted()
        self._seed_superusers(superusers)
        self._seed_organizations(organizations)

    # -- startup / persistence -------------------------------------------

    def _load_persisted(self) -> None:
        for record in self._records(self.roles_repo):
            data = record.get("data") or {}
            name = str(data.get("name") or record.get("id") or "")
            capabilities = _as_list(data.get("capabilities"))
            if not name or not capabilities:
                continue
            if name == "global_superuser":
                continue
            try:
                self.access.upsert_role(
                    name,
                    capabilities,
                    top_k_max=data.get("top_k_max"),
                    allowed_models=_as_list(data.get("allowed_models")),
                )
            except ValueError:
                continue
        for record in self._records(self.users_repo):
            data = record.get("data") or {}
            tenant = str(record.get("tenant") or data.get("tenant") or "default")
            user_id = str(data.get("user_id") or record.get("id") or "")
            if not user_id:
                continue
            self._users[self._user_key(tenant, user_id)] = self._user_projection(
                tenant, user_id, data
            )
        if self.tenancy is not None:
            for record in self._records(self.tenants_repo):
                data = record.get("data") or {}
                tenant_id = str(data.get("id") or record.get("id") or "").strip()
                if not tenant_id:
                    continue
                try:
                    self.tenancy.upsert(tenant_id, data)
                except Exception:
                    continue
        for record in self._records(self.superusers_repo):
            data = record.get("data") or {}
            subject = str(data.get("subject") or record.get("id") or "").strip()
            if subject:
                self._superusers.append(subject)
        for record in self._records(self.organizations_repo):
            data = record.get("data") or {}
            org_id = str(data.get("id") or record.get("id") or "").strip()
            if org_id:
                self._organizations[org_id] = self._organization_projection(
                    org_id, data
                )
        self._superusers = _dedupe(self._superusers)

    @staticmethod
    def _records(repository: Any) -> List[Dict[str, Any]]:
        if repository is None:
            return []
        try:
            return list(repository.list(page_size=500).items)
        except Exception:
            return []

    def _seed_superusers(self, configured: Optional[Iterable[str]]) -> None:
        seeded = list(configured or [])
        env_value = os.environ.get(SUPERUSER_ENV, "")
        seeded.extend(part for part in env_value.split(",") if part.strip())
        for subject in _dedupe(seeded):
            if subject not in self._superusers:
                self._superusers.append(subject)
                if self.superusers_repo is not None:
                    try:
                        self.superusers_repo.put(
                            subject,
                            {"subject": subject, "source": "config"},
                        )
                    except Exception:
                        pass

    def _seed_organizations(self, configured: Optional[Dict[str, Any]]) -> None:
        for org_id, value in (configured or {}).items():
            org = value if isinstance(value, dict) else {}
            self._organizations.setdefault(
                str(org_id),
                self._organization_projection(str(org_id), org),
            )

    # -- helpers ---------------------------------------------------------

    @staticmethod
    def _user_key(tenant: str, user_id: str) -> str:
        return f"{tenant}:{user_id}"

    @staticmethod
    def _organization_projection(org_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": str(org_id),
            "name": str(data.get("name") or org_id),
            "description": data.get("description"),
            "tenant_ids": _dedupe(data.get("tenant_ids") or []),
        }

    def _user_projection(
        self, tenant: str, user_id: str, data: Dict[str, Any]
    ) -> Dict[str, Any]:
        return {
            "tenant": str(tenant),
            "user_id": str(user_id),
            "user_name": str(data.get("user_name") or user_id),
            "display_name": data.get("display_name"),
            "active": bool(data.get("active", True)),
            "roles": _dedupe(data.get("roles") or []),
            "groups": _dedupe(data.get("groups") or []),
            "organization_id": data.get("organization_id"),
            "cost_center": data.get("cost_center"),
        }

    def _directory_user_projection(
        self, tenant: str, scim_user: Any, directory: Any = None
    ) -> Dict[str, Any]:
        directory = directory or getattr(self.identity, "directory", None)
        groups: Iterable[Any] = []
        if directory is not None:
            try:
                groups = directory.groups_for(scim_user.id)
            except Exception:
                groups = getattr(scim_user, "groups", []) or []
        return {
            "tenant": str(tenant),
            "user_id": scim_user.id,
            "user_name": scim_user.user_name,
            "display_name": scim_user.display_name,
            "active": bool(scim_user.active),
            "roles": list(getattr(scim_user, "roles", []) or []),
            "groups": list(groups),
            "organization_id": self._organization_for_tenant(tenant),
            "cost_center": None,
        }

    def _safe(self, value: Any) -> Any:
        if self.redactor is None or value is None:
            return value
        try:
            return self.redactor.redact_obj(value)
        except Exception:
            return value

    def _record(
        self,
        actor: AdminActor,
        action: str,
        outcome: str,
        details: Dict[str, Any],
        request_id: Optional[str] = None,
    ) -> None:
        if self.audit is None:
            return
        safe_details = dict(details)
        safe_details["actor_role"] = actor.role
        safe_details["actor_subject"] = actor.subject
        try:
            self.audit.record(
                event_type="rbac",
                action=action,
                outcome=outcome,
                details=self._safe(safe_details),
                request_id=request_id,
                tenant=actor.tenant,
            )
        except Exception:
            pass

    def _require(self, actor: AdminActor, capability: str) -> None:
        if self.is_superuser(actor):
            return
        if not self.access.has_capability(actor.role, capability):
            raise AdminError(
                f"Role '{actor.role}' is not permitted to perform '{capability}'.",
                tag=f"forbidden_{capability}",
                status=403,
            )

    def is_superuser(self, actor: AdminActor) -> bool:
        if actor.role == "global_superuser":
            return True
        if self.access.has_capability(actor.role, CAPABILITY_GLOBAL_SUPERUSER):
            return True
        subject = str(actor.subject or "").strip()
        return bool(subject) and subject in self._superusers

    def _require_superuser(self, actor: AdminActor) -> None:
        if not self.is_superuser(actor):
            raise AdminError(
                "Global superuser capability required.",
                tag="forbidden_global_superuser",
                status=403,
            )

    def _organization_for_tenant(self, tenant: str) -> Optional[str]:
        if self.tenancy is None:
            return None
        try:
            record = self.tenancy.get(tenant)
        except Exception:
            record = None
        return getattr(record, "organization_id", None) if record is not None else None

    def _tenant_allowed(self, actor: AdminActor, tenant: str) -> bool:
        if self.is_superuser(actor):
            return True
        if not self.access.enabled:
            return True
        tenant = str(tenant)
        caller = str(actor.tenant or "")
        if actor.role == "org_admin":
            org = actor.organization or self._organization_for_tenant(caller)
            return bool(org) and self._organization_for_tenant(tenant) == org
        return bool(caller) and caller == tenant

    def _require_tenant(self, actor: AdminActor, tenant: str) -> None:
        if not self._tenant_allowed(actor, tenant):
            raise AdminError(
                f"Caller may not manage tenant '{tenant}'.",
                tag="forbidden_tenant_scope",
                status=403,
            )

    def _require_roles_assignable(
        self, actor: AdminActor, roles: Iterable[str]
    ) -> List[str]:
        roles = _dedupe(roles)
        for name in roles:
            if name not in self.access.roles and not self.access.is_builtin_role(name):
                raise AdminError(
                    f"Unknown role '{name}'.", tag="admin_unknown_role", status=400
                )
            if self.is_superuser(actor):
                continue
            if role_rank(name) >= role_rank(actor.role) or not (
                self.access.has_all_capabilities(
                    actor.role, self.access.capabilities(name)
                )
            ):
                raise AdminError(
                    f"Role '{actor.role}' cannot assign role '{name}'.",
                    tag="forbidden_role_escalation",
                    status=403,
                )
        return roles

    # -- roles -----------------------------------------------------------

    def list_roles(self, actor: AdminActor) -> List[Dict[str, Any]]:
        self._require(actor, CAPABILITY_ROLE_READ)
        return [self._safe(role) for role in self.access.list_roles()]

    def get_role(self, actor: AdminActor, name: str) -> Dict[str, Any]:
        self._require(actor, CAPABILITY_ROLE_READ)
        for role in self.access.list_roles():
            if role["role"] == name:
                return self._safe(role)
        raise AdminError(f"Unknown role '{name}'.", tag="admin_unknown_role", status=404)

    def upsert_role(
        self,
        actor: AdminActor,
        name: str,
        capabilities: Iterable[str],
        *,
        top_k_max: Optional[int] = None,
        allowed_models: Optional[Iterable[str]] = None,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._require(actor, CAPABILITY_ROLE_WRITE)
        name = str(name).strip()
        if name in RESERVED_ROLES and name != "global_superuser":
            raise AdminError(
                f"Role '{name}' is reserved and cannot be modified.",
                tag="admin_reserved_role",
                status=400,
            )
        if name == "global_superuser":
            raise AdminError(
                "Role 'global_superuser' is reserved and cannot be modified.",
                tag="admin_reserved_role",
                status=400,
            )
        capabilities = _dedupe(capabilities)
        invalid = unknown_capabilities(capabilities)
        if invalid:
            raise AdminError(
                f"Unknown capabilities: {', '.join(invalid)}.",
                tag="admin_unknown_capability",
                status=400,
            )
        if not self.is_superuser(actor):
            privileged = sorted(set(capabilities) & PRIVILEGED_CAPABILITIES)
            if privileged:
                raise AdminError(
                    "Cannot grant privileged capabilities: "
                    + ", ".join(privileged)
                    + ".",
                    tag="forbidden_capability_grant",
                    status=403,
                )
            if not self.access.has_all_capabilities(actor.role, capabilities):
                raise AdminError(
                    "Cannot grant capabilities the caller does not hold.",
                    tag="forbidden_capability_grant",
                    status=403,
                )
        record = self.access.upsert_role(
            name,
            capabilities,
            top_k_max=top_k_max,
            allowed_models=allowed_models,
        )
        if self.roles_repo is not None:
            self.roles_repo.put(
                name,
                {
                    "name": name,
                    "capabilities": capabilities,
                    "top_k_max": top_k_max,
                    "allowed_models": list(allowed_models) if allowed_models else None,
                    "builtin": self.access.is_builtin_role(name),
                },
            )
        self._record(
            actor,
            "role_upsert",
            "success",
            {"role": name, "capabilities": capabilities},
            request_id=request_id,
        )
        return self._safe(record)

    def delete_role(
        self, actor: AdminActor, name: str, *, request_id: Optional[str] = None
    ) -> None:
        self._require(actor, CAPABILITY_ROLE_WRITE)
        if name in RESERVED_ROLES:
            raise AdminError(
                f"Role '{name}' is reserved and cannot be deleted.",
                tag="admin_reserved_role",
                status=400,
            )
        if name not in self.access.roles:
            raise AdminError(
                f"Unknown role '{name}'.", tag="admin_unknown_role", status=404
            )
        self.access.delete_role(name)
        if self.roles_repo is not None:
            self.roles_repo.delete(name)
        self._record(actor, "role_delete", "success", {"role": name}, request_id)

    # -- tenants ---------------------------------------------------------

    def list_tenants(self, actor: AdminActor) -> List[Dict[str, Any]]:
        self._require(actor, CAPABILITY_TENANT_ADMIN)
        if self.tenancy is None:
            return []
        tenants: List[Dict[str, Any]] = []
        for value in self.tenancy.describe_all():
            tenant = dict(value)
            tenant_id = str(tenant.get("id") or "")
            if not tenant_id or not self._tenant_allowed(actor, tenant_id):
                continue
            tenants.append(self._safe(tenant))
        return tenants

    def update_tenant(
        self,
        actor: AdminActor,
        tenant_id: str,
        updates: Dict[str, Any],
        *,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._require(actor, CAPABILITY_TENANT_ADMIN)
        tenant_id = str(tenant_id)
        self._require_tenant(actor, tenant_id)
        if self.tenancy is None:
            raise AdminError(
                "Tenant support is not configured.",
                tag="admin_tenants_unavailable",
                status=400,
            )
        current = self.tenancy.get(tenant_id)
        if current is None:
            raise AdminError(
                f"Unknown tenant '{tenant_id}'.",
                tag="admin_unknown_tenant",
                status=404,
            )
        allowed = {
            "budget_cap_usd",
            "top_k_max",
            "allowed_models",
            "overrides",
            "workspace",
            "app",
            "cost_center",
            "organization_id",
        }
        unknown = sorted(set(updates) - allowed)
        if unknown:
            raise AdminError(
                f"Unsupported tenant fields: {', '.join(unknown)}.",
                tag="admin_invalid",
                status=400,
            )
        values = {key: value for key, value in updates.items() if value is not None}
        if not values:
            raise AdminError(
                "No tenant changes supplied.",
                tag="admin_invalid",
                status=400,
            )
        if "organization_id" in values and not self.is_superuser(actor):
            raise AdminError(
                "Only a global superuser may move a tenant between organizations.",
                tag="forbidden_organization_scope",
                status=403,
            )
        updated = self.tenancy.upsert(tenant_id, values)
        data = updated.as_dict()
        if self.tenants_repo is not None:
            self.tenants_repo.put(
                tenant_id,
                data,
                tenant=tenant_id,
                org=updated.organization_id,
            )
        self._record(
            actor,
            "tenant_update",
            "success",
            {"tenant": tenant_id, "fields": sorted(values)},
            request_id,
        )
        return self._safe(dict(data))

    # -- users -----------------------------------------------------------

    def list_users(
        self, actor: AdminActor, tenant: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        self._require(actor, CAPABILITY_IDENTITY_READ)
        tenant = str(tenant or actor.tenant or "default")
        self._require_tenant(actor, tenant)
        users = [
            dict(entry)
            for entry in self._users.values()
            if entry.get("tenant") == tenant
        ]
        directory = getattr(self.identity, "directory", None)
        known = {user["user_id"] for user in users}
        if directory is not None and self.is_superuser(actor):
            for scim_user in directory.users():
                if scim_user.id in known:
                    continue
                users.append(
                    self._directory_user_projection(tenant, scim_user, directory)
                )
        return [self._safe(user) for user in sorted(users, key=lambda row: row["user_id"])]

    def _lookup_user(
        self, actor: AdminActor, tenant: str, user_id: str
    ) -> Dict[str, Any]:
        key = self._user_key(tenant, str(user_id))
        current = self._users.get(key)
        if current is not None:
            return dict(current)
        directory = getattr(self.identity, "directory", None)
        if directory is not None and self.is_superuser(actor):
            try:
                scim_user = directory.get_user(str(user_id))
            except Exception:
                scim_user = None
            if scim_user is not None:
                return self._directory_user_projection(tenant, scim_user, directory)
        raise AdminError(
            f"Unknown user '{user_id}' in tenant '{tenant}'.",
            tag="admin_unknown_user",
            status=404,
        )

    def get_user(
        self, actor: AdminActor, tenant: str, user_id: str
    ) -> Dict[str, Any]:
        self._require(actor, CAPABILITY_IDENTITY_READ)
        tenant = str(tenant)
        self._require_tenant(actor, tenant)
        return self._safe(self._lookup_user(actor, tenant, user_id))

    def update_user(
        self,
        actor: AdminActor,
        tenant: str,
        user_id: str,
        updates: Dict[str, Any],
        *,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._require(actor, CAPABILITY_IDENTITY_WRITE)
        tenant = str(tenant)
        self._require_tenant(actor, tenant)
        allowed = {"active", "roles", "groups", "cost_center", "display_name", "user_name"}
        unknown = sorted(set(updates) - allowed)
        if unknown:
            raise AdminError(
                f"Unsupported user fields: {', '.join(unknown)}.",
                tag="admin_invalid",
                status=400,
            )
        if not updates:
            raise AdminError(
                "No user changes supplied.",
                tag="admin_invalid",
                status=400,
            )
        updated = self._lookup_user(actor, tenant, user_id)
        if "active" in updates:
            if updates["active"] is None:
                raise AdminError(
                    "active must be a boolean.",
                    tag="admin_invalid",
                    status=400,
                )
            updated["active"] = bool(updates["active"])
        if "roles" in updates:
            if updates["roles"] is None:
                raise AdminError(
                    "roles must be a list.",
                    tag="admin_invalid",
                    status=400,
                )
            updated["roles"] = self._require_roles_assignable(
                actor, updates["roles"] or []
            )
        if "groups" in updates:
            if updates["groups"] is None:
                raise AdminError(
                    "groups must be a list.",
                    tag="admin_invalid",
                    status=400,
                )
            updated["groups"] = _dedupe(updates["groups"] or [])
        if "cost_center" in updates:
            value = updates["cost_center"]
            updated["cost_center"] = str(value).strip() if value not in (None, "") else None
        if "display_name" in updates:
            value = updates["display_name"]
            updated["display_name"] = str(value) if value is not None else None
        if "user_name" in updates:
            value = updates["user_name"]
            if value is None or not str(value).strip():
                raise AdminError(
                    "user_name must not be empty.",
                    tag="admin_invalid",
                    status=400,
                )
            updated["user_name"] = str(value).strip()
        key = self._user_key(tenant, str(user_id))
        self._users[key] = dict(updated)
        if self.users_repo is not None:
            self.users_repo.put(
                key,
                updated,
                tenant=tenant,
                org=updated.get("organization_id"),
            )
        self._sync_directory(actor, updated)
        self._record(
            actor,
            "user_update",
            "success",
            {
                "tenant": tenant,
                "user_id": str(user_id),
                "fields": sorted(updates),
                "roles": updated.get("roles") or [],
                "active": updated.get("active", True),
            },
            request_id,
        )
        return self._safe(dict(updated))

    def create_user(
        self,
        actor: AdminActor,
        tenant: str,
        user_id: str,
        *,
        user_name: Optional[str] = None,
        display_name: Optional[str] = None,
        active: bool = True,
        roles: Optional[Iterable[str]] = None,
        groups: Optional[Iterable[str]] = None,
        cost_center: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._require(actor, CAPABILITY_IDENTITY_WRITE)
        tenant = str(tenant)
        self._require_tenant(actor, tenant)
        user_id = str(user_id).strip()
        if not user_id:
            raise AdminError("user_id is required.", tag="admin_invalid", status=400)
        roles = self._require_roles_assignable(actor, roles or [])
        groups = _dedupe(groups or [])
        data = {
            "tenant": tenant,
            "user_id": user_id,
            "user_name": str(user_name or user_id),
            "display_name": display_name,
            "active": bool(active),
            "roles": roles,
            "groups": groups,
            "organization_id": self._organization_for_tenant(tenant),
            "cost_center": cost_center,
        }
        self._users[self._user_key(tenant, user_id)] = dict(data)
        if self.users_repo is not None:
            self.users_repo.put(
                self._user_key(tenant, user_id),
                data,
                tenant=tenant,
                org=data["organization_id"],
            )
        self._sync_directory(actor, data)
        self._record(
            actor,
            "user_create",
            "success",
            {"tenant": tenant, "user_id": user_id, "roles": roles},
            request_id,
        )
        return self._safe(dict(data))

    def delete_user(
        self,
        actor: AdminActor,
        tenant: str,
        user_id: str,
        *,
        request_id: Optional[str] = None,
    ) -> None:
        self._require(actor, CAPABILITY_IDENTITY_WRITE)
        tenant = str(tenant)
        self._require_tenant(actor, tenant)
        key = self._user_key(tenant, str(user_id))
        if key not in self._users and not self._directory_has(str(user_id)):
            raise AdminError(
                f"Unknown user '{user_id}' in tenant '{tenant}'.",
                tag="admin_unknown_user",
                status=404,
            )
        self._users.pop(key, None)
        if self.users_repo is not None:
            self.users_repo.delete(key, tenant=tenant)
        directory = getattr(self.identity, "directory", None)
        if directory is not None and self.is_superuser(actor):
            try:
                directory.delete_user(str(user_id))
            except Exception:
                pass
        self._record(
            actor,
            "user_delete",
            "success",
            {"tenant": tenant, "user_id": user_id},
            request_id,
        )

    def assign_roles(
        self,
        actor: AdminActor,
        tenant: str,
        user_id: str,
        roles: Iterable[str],
        *,
        groups: Optional[Iterable[str]] = None,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._require(actor, CAPABILITY_ROLE_WRITE)
        tenant = str(tenant)
        self._require_tenant(actor, tenant)
        roles = self._require_roles_assignable(actor, roles)
        key = self._user_key(tenant, str(user_id))
        current = self._users.get(key)
        directory = getattr(self.identity, "directory", None)
        if current is None:
            directory_user = None
            if directory is not None:
                try:
                    directory_user = directory.get_user(str(user_id))
                except Exception:
                    directory_user = None
            if directory_user is None:
                raise AdminError(
                    f"Unknown user '{user_id}' in tenant '{tenant}'.",
                    tag="admin_unknown_user",
                    status=404,
                )
            current = self._directory_user_projection(
                tenant, directory_user, directory
            )
        updated = dict(current)
        updated["roles"] = roles
        if groups is not None:
            updated["groups"] = _dedupe(groups)
        self._users[key] = updated
        if self.users_repo is not None:
            self.users_repo.put(
                key,
                updated,
                tenant=tenant,
                org=updated.get("organization_id"),
            )
        self._sync_directory(actor, updated)
        self._record(
            actor,
            "user_roles",
            "success",
            {"tenant": tenant, "user_id": user_id, "roles": roles},
            request_id,
        )
        return self._safe(dict(updated))

    def _directory_has(self, user_id: str) -> bool:
        directory = getattr(self.identity, "directory", None)
        if directory is None:
            return False
        try:
            return directory.get_user(user_id) is not None
        except Exception:
            return False

    def _sync_directory(self, actor: AdminActor, user: Dict[str, Any]) -> None:
        # The SCIM directory is global to the deployment, not tenant-scoped.
        # Only superusers may mutate it; tenant admins keep tenant-local records.
        if not self.is_superuser(actor):
            return
        directory = getattr(self.identity, "directory", None)
        if directory is None:
            return
        try:
            directory.upsert_user(
                user["user_id"],
                user["user_name"],
                active=user.get("active", True),
                display_name=user.get("display_name"),
                roles=user.get("roles") or [],
            )
        except Exception:
            pass

    # -- superusers ------------------------------------------------------

    def list_superusers(self, actor: AdminActor) -> List[Dict[str, Any]]:
        self._require(actor, CAPABILITY_ROLE_READ)
        if not self.is_superuser(actor):
            raise AdminError(
                "Global superuser capability required.",
                tag="forbidden_global_superuser",
                status=403,
            )
        return [
            self._safe({"subject": subject, "seeded": False})
            for subject in sorted(self._superusers)
        ]

    def add_superuser(
        self, actor: AdminActor, subject: str, *, request_id: Optional[str] = None
    ) -> Dict[str, Any]:
        self._require_superuser(actor)
        subject = str(subject).strip()
        if not subject:
            raise AdminError("subject is required.", tag="admin_invalid", status=400)
        if subject not in self._superusers:
            self._superusers.append(subject)
            self._superusers = _dedupe(self._superusers)
            if self.superusers_repo is not None:
                self.superusers_repo.put(
                    subject, {"subject": subject, "source": "admin"}
                )
            self._record(
                actor, "superuser_add", "success", {"subject": subject}, request_id
            )
        return self._safe({"subject": subject})

    def remove_superuser(
        self, actor: AdminActor, subject: str, *, request_id: Optional[str] = None
    ) -> None:
        self._require_superuser(actor)
        subject = str(subject).strip()
        if subject not in self._superusers:
            raise AdminError(
                f"Unknown superuser '{subject}'.",
                tag="admin_unknown_superuser",
                status=404,
            )
        remaining = [item for item in self._superusers if item != subject]
        if not remaining:
            raise AdminError(
                "Cannot remove the last superuser.",
                tag="admin_last_superuser",
                status=400,
            )
        self._superusers = remaining
        if self.superusers_repo is not None:
            self.superusers_repo.delete(subject)
        self._record(
            actor, "superuser_remove", "success", {"subject": subject}, request_id
        )

    # -- organizations ---------------------------------------------------

    def list_organizations(self, actor: AdminActor) -> List[Dict[str, Any]]:
        self._require(actor, CAPABILITY_IDENTITY_READ)
        organizations: Dict[str, Dict[str, Any]] = {
            key: dict(value) for key, value in self._organizations.items()
        }
        if self.tenancy is not None:
            for tenant in self.tenancy.describe_all():
                org_id = tenant.get("organization_id")
                if not org_id:
                    continue
                org = organizations.setdefault(
                    str(org_id),
                    {
                        "id": str(org_id),
                        "name": str(org_id),
                        "description": None,
                        "tenant_ids": [],
                    },
                )
                org["tenant_ids"] = _dedupe(
                    list(org.get("tenant_ids") or []) + [tenant.get("id")]
                )
        rows = list(organizations.values())
        if not self.is_superuser(actor) and actor.role == "org_admin":
            org_scope = actor.organization or self._organization_for_tenant(
                str(actor.tenant or "")
            )
            rows = [row for row in rows if row["id"] == org_scope]
        elif not self.is_superuser(actor) and actor.role not in ("org_admin",):
            org_scope = actor.organization or self._organization_for_tenant(
                str(actor.tenant or "")
            )
            if org_scope:
                rows = [row for row in rows if row["id"] == org_scope]
        return [self._safe(row) for row in sorted(rows, key=lambda row: row["id"])]
