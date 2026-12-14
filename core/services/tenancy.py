"""Tenant / workspace model (issue #48, workstream A1).

The platform historically treated every caller as one global installation:
cache, spend history, audit trail and evaluation stores were shared. This module
introduces a first-class *tenant* (optionally scoped to a workspace and app) so
one deployment can serve many teams with isolation and per-tenant policy.

Config (``config/tenants.yaml``)::

    enabled: false                 # opt-in; disabled => implicit default tenant
    default_tenant: default
    tenants:
      acme:
        workspace: acme-prod
        app: support-copilot
        budget_cap_usd: 5.0      # window spend cap enforced per request
        top_k_max: 3             # retrieval depth cap
        allowed_models: [local-qwen]
        overrides:               # tenant overlay on top of global config
          retrieval:
            top_k: 2
    api_keys:                    # optional key -> tenant mapping
      "acme-key": acme

Tenant resolution (issue #223): when identity is enabled the caller is bound to
the tenant in the JWT ``tenant`` claim (or the ``api_keys`` mapping for service
accounts), and ``X-Tenant-ID`` may only cross tenant boundaries for explicitly
allowed roles/keys (``header_override``). A contradicting header is rejected
with :class:`TenantScopeError` (HTTP 403), never silently accepted. When
identity is disabled the legacy trusted-gateway order is kept: explicit
``X-Tenant-ID`` header first, then the API key mapping, then
``default_tenant``. When tenancy is disabled the resolver always returns the
implicit default tenant, so existing deployments behave exactly as before.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

DEFAULT_TENANT_ID = "default"


class UnknownTenantError(ValueError):
    """Raised when a request names a tenant that is not configured."""

    def __init__(self, tenant_id: str):
        self.tenant_id = str(tenant_id)
        super().__init__(f"Unknown tenant '{self.tenant_id}'.")


class TenantScopeError(PermissionError):
    """Raised when a caller asks for a tenant it is not entitled to select."""

    def __init__(self, requested: str, bound: str):
        self.requested = str(requested)
        self.bound = str(bound)
        super().__init__(
            f"Tenant '{self.requested}' does not match the authenticated tenant "
            f"'{self.bound}' and this caller may not override tenant scope."
        )


@dataclass(frozen=True)
class Tenant:
    """Resolved tenant identity plus optional per-tenant policy."""

    id: str = DEFAULT_TENANT_ID
    workspace: str = DEFAULT_TENANT_ID
    app: str = DEFAULT_TENANT_ID
    cost_center: str = DEFAULT_TENANT_ID
    organization_id: Optional[str] = None
    budget_cap_usd: Optional[float] = None
    top_k_max: Optional[int] = None
    allowed_models: Optional[List[str]] = None
    overrides: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "workspace": self.workspace,
            "app": self.app,
            "cost_center": self.cost_center,
            "organization_id": self.organization_id,
            "budget_cap_usd": self.budget_cap_usd,
            "top_k_max": self.top_k_max,
            "allowed_models": (
                list(self.allowed_models) if self.allowed_models is not None else None
            ),
            "overrides": dict(self.overrides),
        }


def _merge_overlay(base: Any, overlay: Any) -> Any:
    """Recursively merge ``overlay`` on top of ``base``.

    Dicts are merged key-by-key (overlay wins); any other value replaces the
    base value. The inputs are never mutated.
    """
    if isinstance(base, dict) and isinstance(overlay, dict):
        merged: Dict[str, Any] = {str(key): value for key, value in base.items()}
        for key, value in overlay.items():
            key = str(key)
            if key in merged:
                merged[key] = _merge_overlay(merged[key], value)
            else:
                merged[key] = value
        return merged
    return overlay


class TenantResolver:
    """Resolves requests to tenants and answers policy/overlay questions."""

    def __init__(
        self,
        enabled: bool = False,
        default_tenant: str = DEFAULT_TENANT_ID,
        tenants: Optional[Dict[str, Any]] = None,
        api_keys: Optional[Dict[str, str]] = None,
        header_override_roles: Optional[Iterable[str]] = None,
        header_override_api_keys: Optional[Iterable[str]] = None,
    ):
        self.enabled = bool(enabled)
        self.default_tenant = str(default_tenant or DEFAULT_TENANT_ID)
        self.tenants: Dict[str, Tenant] = {
            str(tenant_id): self._normalize_tenant(str(tenant_id), cfg)
            for tenant_id, cfg in (tenants or {}).items()
        }
        self.api_keys: Dict[str, str] = {
            str(key): str(tenant_id)
            for key, tenant_id in (api_keys or {}).items()
        }
        self.header_override_roles = {
            str(role) for role in (header_override_roles or []) if role
        }
        self.header_override_api_keys = {
            str(key) for key in (header_override_api_keys or []) if key
        }

    # -- construction -----------------------------------------------------

    @staticmethod
    def _normalize_tenant(tenant_id: str, cfg: Any) -> Tenant:
        cfg = cfg if isinstance(cfg, dict) else {}
        budget = cfg.get("budget_cap_usd")
        top_k_max = cfg.get("top_k_max")
        allowed_models = cfg.get("allowed_models")
        overrides = cfg.get("overrides")
        return Tenant(
            id=tenant_id,
            workspace=str(cfg.get("workspace") or tenant_id),
            app=str(cfg.get("app") or tenant_id),
            cost_center=str(cfg.get("cost_center") or tenant_id),
            organization_id=(
                str(cfg.get("organization_id"))
                if cfg.get("organization_id")
                else None
            ),
            budget_cap_usd=float(budget) if isinstance(budget, (int, float)) else None,
            top_k_max=int(top_k_max) if isinstance(top_k_max, int) else None,
            allowed_models=(
                [str(model) for model in allowed_models]
                if isinstance(allowed_models, list)
                else None
            ),
            overrides=dict(overrides) if isinstance(overrides, dict) else {},
        )

    @classmethod
    def from_config(cls, config: Optional[Dict[str, Any]]) -> "TenantResolver":
        config = config or {}
        override = config.get("header_override")
        override = override if isinstance(override, dict) else {}
        return cls(
            enabled=bool(config.get("enabled", False)),
            default_tenant=str(config.get("default_tenant") or DEFAULT_TENANT_ID),
            tenants=config.get("tenants"),
            api_keys=config.get("api_keys"),
            header_override_roles=override.get("roles"),
            header_override_api_keys=override.get("api_keys"),
        )

    # -- resolution -------------------------------------------------------

    def _implicit_default(self) -> Tenant:
        configured = self.tenants.get(self.default_tenant)
        if configured is not None:
            return configured
        return Tenant(id=self.default_tenant)

    def may_override(self, role: Optional[str] = None, api_key: Optional[str] = None) -> bool:
        """Whether this caller is allowed to select a different tenant header."""
        if role and str(role) in self.header_override_roles:
            return True
        return bool(api_key) and str(api_key) in self.header_override_api_keys

    def _lookup(self, tenant_id: str) -> Tenant:
        tenant = self.tenants.get(str(tenant_id))
        if tenant is None:
            raise UnknownTenantError(tenant_id)
        return tenant

    def _bound_tenant(
        self, principal_tenant: Optional[str], api_key: Optional[str]
    ) -> Tenant:
        """Tenant the authenticated caller is bound to (claim > key mapping > default)."""
        if principal_tenant:
            return self._lookup(principal_tenant)
        if api_key and api_key in self.api_keys:
            return self._lookup(self.api_keys[api_key])
        return self._implicit_default()

    def resolve(
        self,
        tenant_header: Optional[str] = None,
        api_key: Optional[str] = None,
        *,
        principal_tenant: Optional[str] = None,
        principal_role: Optional[str] = None,
        identity_enabled: bool = False,
    ) -> Tenant:
        """Resolve a request to a tenant.

        Disabled resolver => implicit default tenant (feature is opt-in).

        With ``identity_enabled`` the authenticated claim/key mapping binds the
        tenant; a differing header is only honoured for allowlisted roles or
        service-account keys, otherwise :class:`TenantScopeError` is raised.
        Without identity the legacy trusted-gateway order is preserved (header
        -> key mapping -> default) and unknown explicit tenants are errors rather
        than silent fallbacks (never leak tenant-spoofed data).
        """
        if not self.enabled:
            return self._implicit_default()

        header = str(tenant_header).strip() if tenant_header else ""

        if identity_enabled:
            bound = self._bound_tenant(principal_tenant, api_key)
            if not header:
                return bound
            if header == bound.id:
                return bound
            if not self.may_override(principal_role, api_key):
                raise TenantScopeError(header, bound.id)
            return self._lookup(header)

        if header:
            return self._lookup(header)

        if api_key and api_key in self.api_keys:
            return self._lookup(self.api_keys[api_key])

        return self._implicit_default()

    def is_known(self, tenant_id: str) -> bool:
        return str(tenant_id) in self.tenants

    def upsert(self, tenant_id: str, values: Dict[str, Any]) -> Tenant:
        """Create or update a tenant from admin-managed values.

        Used by the admin service (#316) so tenant policy updates are applied to
        the live resolver and can be persisted through the typed repositories.
        Only the fields present in ``values`` are changed; the resolver default
        still fills any omitted workspace/app/cost-center values.
        """
        tenant_id = str(tenant_id)
        current = self.tenants.get(tenant_id)
        data = current.as_dict() if current is not None else {"id": tenant_id}
        data.update({key: value for key, value in values.items() if value is not None})
        tenant = self._normalize_tenant(tenant_id, data)
        self.tenants[tenant_id] = tenant
        return tenant

    def get(self, tenant_id: str) -> Optional[Tenant]:
        return self.tenants.get(str(tenant_id))

    def tenant_ids(self) -> List[str]:
        return sorted(self.tenants)

    def overlay(self, tenant_id: str, section: str) -> Dict[str, Any]:
        """Return the tenant's override mapping for one config section."""
        tenant = self.tenants.get(str(tenant_id))
        if tenant is None:
            return {}
        section_overlay = tenant.overrides.get(section)
        return dict(section_overlay) if isinstance(section_overlay, dict) else {}

    def apply_overlay(
        self, section: str, values: Dict[str, Any], tenant_id: str
    ) -> Dict[str, Any]:
        """Merge a tenant's overlay for ``section`` on top of global values."""
        overlay = self.overlay(tenant_id, section)
        if not overlay:
            return dict(values or {})
        merged = _merge_overlay(values or {}, overlay)
        return merged if isinstance(merged, dict) else dict(values or {})

    def describe(self, tenant_id: str) -> Dict[str, Any]:
        tenant = self.tenants.get(str(tenant_id)) or Tenant(id=str(tenant_id))
        return tenant.as_dict()

    def describe_all(self) -> List[Dict[str, Any]]:
        return [self.tenants[tenant_id].as_dict() for tenant_id in self.tenant_ids()]

    def describe_header_override(
        self, role: Optional[str] = None, api_key: Optional[str] = None
    ) -> Dict[str, Any]:
        """Safe projection of the #223 header policy (keys are never echoed)."""
        return {
            "enabled": bool(self.header_override_roles)
            or bool(self.header_override_api_keys),
            "roles": sorted(self.header_override_roles),
            "key_override_allowed": bool(api_key)
            and str(api_key) in self.header_override_api_keys,
            "caller_allowed": self.may_override(role, api_key),
        }

    def tenants_for_api_key(self, api_key: Optional[str]) -> Iterable[str]:
        """Tenant ids reachable with ``api_key`` (all when unmapped/disabled)."""
        if not self.enabled:
            return []
        if api_key and api_key in self.api_keys:
            return [self.api_keys[api_key]]
        return []
