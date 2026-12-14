"""Lightweight, config-driven RBAC / persona layer (issues #29, #301).

The platform previously had a single global API-key stub and no authorization.
This module adds a small role model: an API key maps to a *role*, and each role
carries a set of *capabilities* plus optional request caps (``top_k_max``) and
model allow-lists. It is deliberately dependency-free and off by default.

Config (``config/access_control.yaml``)::

    enabled: false
    default_role: admin
    roles:
      admin:
        capabilities: ["query", "batch", "rebuild", "audit", ...]
      analyst:
        capabilities: ["query", "batch", "evaluate"]
        top_k_max: 5
        allowed_models: ["local-qwen"]
    api_keys:
      "analyst-key": analyst

When ``enabled`` is false the controller is inert: every caller resolves to the
default role with all capabilities, so existing deployments are unaffected.

Issue #301 adds a first-class admin model on top of the original persona
layer: built-in hierarchical roles (``viewer`` < ``operator`` <
``tenant_admin`` < ``org_admin`` < ``global_superuser``), admin capabilities,
and mutable role records persisted by the admin API.
"""

from typing import Any, Dict, Iterable, List, Optional, Sequence

CAPABILITY_QUERY = "query"
CAPABILITY_BATCH = "batch"
CAPABILITY_EVALUATE = "evaluate"
CAPABILITY_EXPERIMENT = "experiment"
CAPABILITY_REBUILD = "rebuild"
CAPABILITY_INTROSPECT = "introspect"
CAPABILITY_GOVERNANCE = "governance"
CAPABILITY_AUDIT = "audit"
CAPABILITY_APPROVE = "approve"
# -- admin capabilities (issue #301) -------------------------------------
CAPABILITY_IDENTITY_READ = "identity_read"
CAPABILITY_IDENTITY_WRITE = "identity_write"
CAPABILITY_ROLE_READ = "role_read"
CAPABILITY_ROLE_WRITE = "role_write"
CAPABILITY_API_KEY_MANAGE = "api_key_manage"
CAPABILITY_AUTH_PROVIDER_MANAGE = "auth_provider_manage"
CAPABILITY_OPERATIONS_READ = "operations_read"
CAPABILITY_OPERATIONS_CANCEL = "operations_cancel"
CAPABILITY_TENANT_ADMIN = "tenant_admin"
CAPABILITY_ORG_ADMIN = "org_admin"
CAPABILITY_GLOBAL_SUPERUSER = "global_superuser"

LEGACY_CAPABILITIES: Sequence[str] = (
    CAPABILITY_QUERY,
    CAPABILITY_BATCH,
    CAPABILITY_EVALUATE,
    CAPABILITY_EXPERIMENT,
    CAPABILITY_REBUILD,
    CAPABILITY_INTROSPECT,
    CAPABILITY_GOVERNANCE,
    CAPABILITY_AUDIT,
    CAPABILITY_APPROVE,
)

ADMIN_CAPABILITIES: Sequence[str] = (
    CAPABILITY_IDENTITY_READ,
    CAPABILITY_IDENTITY_WRITE,
    CAPABILITY_ROLE_READ,
    CAPABILITY_ROLE_WRITE,
    CAPABILITY_API_KEY_MANAGE,
    CAPABILITY_AUTH_PROVIDER_MANAGE,
    CAPABILITY_OPERATIONS_READ,
    CAPABILITY_OPERATIONS_CANCEL,
    CAPABILITY_TENANT_ADMIN,
    CAPABILITY_ORG_ADMIN,
    CAPABILITY_GLOBAL_SUPERUSER,
)

ALL_CAPABILITIES: Sequence[str] = tuple(LEGACY_CAPABILITIES) + tuple(ADMIN_CAPABILITIES)
ALL_CAPABILITY_SET = frozenset(ALL_CAPABILITIES)

#: Built-in roles and their *own* capabilities. Inheritance is applied on top
#: (see :data:`ROLE_INHERITANCE`); the resolved set is cumulative.
BUILTIN_ROLE_CAPABILITIES: Dict[str, Sequence[str]] = {
    "service_account": (
        CAPABILITY_QUERY,
        CAPABILITY_BATCH,
        CAPABILITY_INTROSPECT,
    ),
    "viewer": (
        CAPABILITY_QUERY,
        CAPABILITY_INTROSPECT,
    ),
    "operator": (
        CAPABILITY_BATCH,
        CAPABILITY_EVALUATE,
        CAPABILITY_EXPERIMENT,
        CAPABILITY_APPROVE,
        CAPABILITY_GOVERNANCE,
        CAPABILITY_OPERATIONS_READ,
    ),
    "tenant_admin": (
        CAPABILITY_IDENTITY_READ,
        CAPABILITY_IDENTITY_WRITE,
        CAPABILITY_ROLE_READ,
        CAPABILITY_ROLE_WRITE,
        CAPABILITY_API_KEY_MANAGE,
        CAPABILITY_OPERATIONS_CANCEL,
        CAPABILITY_TENANT_ADMIN,
    ),
    "org_admin": (
        CAPABILITY_AUTH_PROVIDER_MANAGE,
        CAPABILITY_ORG_ADMIN,
    ),
    "global_superuser": tuple(ALL_CAPABILITIES),
}

#: Each role inherits the resolved capabilities of the roles listed here.
ROLE_INHERITANCE: Dict[str, Sequence[str]] = {
    "service_account": (),
    "viewer": (),
    "operator": ("viewer",),
    "tenant_admin": ("operator",),
    "org_admin": ("tenant_admin",),
    "global_superuser": ("org_admin",),
}

#: Reserved names cannot be deleted through the admin API (they are seeded).
RESERVED_ROLES = frozenset(ROLE_INHERITANCE)

#: Roles whose capabilities are administrator-level; only a superuser may grant
#: them to another role or user.
PRIVILEGED_CAPABILITIES = frozenset(
    {
        CAPABILITY_GLOBAL_SUPERUSER,
        CAPABILITY_ORG_ADMIN,
        CAPABILITY_TENANT_ADMIN,
        CAPABILITY_ROLE_WRITE,
        CAPABILITY_IDENTITY_WRITE,
        CAPABILITY_AUTH_PROVIDER_MANAGE,
        CAPABILITY_API_KEY_MANAGE,
    }
)

ROLE_RANK: Dict[str, int] = {
    "viewer": 10,
    "service_account": 10,
    "operator": 20,
    "tenant_admin": 30,
    "org_admin": 40,
    "global_superuser": 50,
}


def role_rank(role: str) -> int:
    return int(ROLE_RANK.get(str(role), 0))


def unknown_capabilities(capabilities: Iterable[str]) -> List[str]:
    return sorted(
        {str(capability) for capability in capabilities if str(capability) not in ALL_CAPABILITY_SET}
    )


def _dedupe(values: Iterable[str]) -> List[str]:
    seen: set[str] = set()
    ordered: List[str] = []
    for value in values:
        item = str(value)
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


class AccessController:
    """Resolves API keys to roles and answers capability/cap questions."""

    def __init__(
        self,
        enabled: bool = True,
        roles: Optional[Dict[str, Any]] = None,
        api_keys: Optional[Dict[str, str]] = None,
        default_role: str = "admin",
    ):
        self.enabled = bool(enabled)
        self.roles: Dict[str, Dict[str, Any]] = {
            str(name): self._normalize_role(cfg)
            for name, cfg in (roles or {}).items()
        }
        self.api_keys: Dict[str, str] = {
            str(key): str(role) for key, role in (api_keys or {}).items()
        }
        self.default_role = str(default_role)

    @staticmethod
    def _normalize_role(cfg: Any) -> Dict[str, Any]:
        cfg = cfg if isinstance(cfg, dict) else {}
        capabilities = cfg.get("capabilities")
        if not isinstance(capabilities, list):
            capabilities = []
        top_k_max = cfg.get("top_k_max")
        allowed_models = cfg.get("allowed_models")
        return {
            "capabilities": [str(c) for c in capabilities],
            "top_k_max": int(top_k_max) if isinstance(top_k_max, int) else None,
            "allowed_models": (
                [str(m) for m in allowed_models]
                if isinstance(allowed_models, list)
                else None
            ),
        }

    # -- resolution -------------------------------------------------------

    def resolve_role(self, api_key: Optional[str]) -> str:
        """Return the role for an API key.

        Disabled controller => default role (which carries all capabilities).
        When enabled, an unknown/absent key maps to ``default_role`` unless a
        matching key is configured.
        """
        if not self.enabled:
            return self.default_role
        if api_key is not None and api_key in self.api_keys:
            return self.api_keys[api_key]
        return self.default_role

    # -- authorization ----------------------------------------------------

    def _inherited_capabilities(self, role: str, seen: Optional[set[str]] = None) -> List[str]:
        role = str(role)
        seen = set() if seen is None else seen
        if role in seen:
            return []
        seen.add(role)
        capabilities: List[str] = list(BUILTIN_ROLE_CAPABILITIES.get(role, ()))
        for parent in ROLE_INHERITANCE.get(role, ()):
            capabilities.extend(self._inherited_capabilities(parent, seen))
        return capabilities

    def _resolved_capabilities(self, role: str) -> List[str]:
        configured = self.roles.get(str(role))
        if configured is not None:
            capabilities = list(configured.get("capabilities") or [])
        else:
            capabilities = list(BUILTIN_ROLE_CAPABILITIES.get(str(role), ()))
        capabilities.extend(self._inherited_capabilities(role))
        return _dedupe(capabilities)

    def capabilities(self, role: str) -> List[str]:
        if not self.enabled:
            return list(ALL_CAPABILITIES)
        return self._resolved_capabilities(role)

    def preview_capabilities(self, role: str) -> List[str]:
        """Resolved capabilities ignoring the global on/off switch (#301)."""
        return self._resolved_capabilities(role)

    def has_capability(self, role: str, capability: str) -> bool:
        if not self.enabled:
            return True
        return capability in self.capabilities(role)

    def has_all_capabilities(self, role: str, capabilities: Iterable[str]) -> bool:
        if not self.enabled:
            return True
        held = set(self.capabilities(role))
        return all(str(capability) in held for capability in capabilities)

    def top_k_max(self, role: str) -> Optional[int]:
        if not self.enabled:
            return None
        return self.roles.get(role, {}).get("top_k_max")

    def allowed_models(self, role: str) -> Optional[List[str]]:
        if not self.enabled:
            return None
        return self.roles.get(role, {}).get("allowed_models")

    def describe(self, role: str) -> Dict[str, Any]:
        return {
            "role": role,
            "capabilities": self.capabilities(role),
            "top_k_max": self.top_k_max(role),
            "allowed_models": self.allowed_models(role),
        }

    # -- role registry (issue #301) --------------------------------------

    def is_builtin_role(self, role: str) -> bool:
        return str(role) in RESERVED_ROLES

    def list_roles(self) -> List[Dict[str, Any]]:
        names = set(BUILTIN_ROLE_CAPABILITIES) | set(self.roles)
        return [
            {
                "role": name,
                "capabilities": self.preview_capabilities(name),
                "top_k_max": self.top_k_max(name),
                "allowed_models": self.allowed_models(name),
                "builtin": self.is_builtin_role(name),
            }
            for name in sorted(names)
        ]

    def upsert_role(
        self,
        role: str,
        capabilities: Iterable[str],
        *,
        top_k_max: Optional[int] = None,
        allowed_models: Optional[Iterable[str]] = None,
    ) -> Dict[str, Any]:
        role = str(role).strip()
        if not role:
            raise ValueError("role name cannot be empty")
        invalid = unknown_capabilities(capabilities)
        if invalid:
            raise ValueError(f"Unknown capabilities: {', '.join(invalid)}")
        if role == "global_superuser":
            raise ValueError(f"Role '{role}' is reserved and cannot be modified")
        self.roles[role] = self._normalize_role(
            {
                "capabilities": [str(capability) for capability in capabilities],
                "top_k_max": top_k_max,
                "allowed_models": list(allowed_models) if allowed_models else None,
            }
        )
        return self.describe(role)

    def delete_role(self, role: str) -> bool:
        role = str(role)
        if role in RESERVED_ROLES:
            raise ValueError(f"Role '{role}' is reserved and cannot be deleted")
        return self.roles.pop(role, None) is not None

    # -- config -----------------------------------------------------------

    @classmethod
    def from_config(cls, config: Optional[Dict[str, Any]]) -> "AccessController":
        config = config or {}
        return cls(
            enabled=bool(config.get("enabled", False)),
            roles=config.get("roles"),
            api_keys=config.get("api_keys"),
            default_role=str(config.get("default_role", "admin")),
        )
