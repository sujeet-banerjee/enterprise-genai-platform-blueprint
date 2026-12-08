"""Canonical repository namespaces and key conventions (issue #297)."""

from __future__ import annotations

from typing import Dict, Optional

DEFAULT_NAMESPACES: Dict[str, str] = {
    "operations": "operations",
    "experiments": "experiments",
    "eval_trends": "eval_trends:point",
    "runs": "runs:run",
    "traces": "runs:trace",
    "flagged_runs": "flagged:run",
    "approvals": "approvals",
    "identity_users": "identity:user",
    "identity_groups": "identity:group",
    "identity_memberships": "identity:membership",
    "rbac_roles": "rbac:role",
    "rbac_api_keys": "rbac:apikey",
    "tenants": "tenant",
    "tenant_api_keys": "tenant:apikey",
    "organizations": "organization",
    "auth_providers": "authprovider",
    "superusers": "superuser",
    "feedback": "feedback",
}


def repository_key(namespace: str, identifier: object) -> str:
    return f"{namespace}:{identifier}"


def resolve_namespaces(
    overrides: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    resolved = dict(DEFAULT_NAMESPACES)
    if not overrides:
        return resolved
    for name, namespace in overrides.items():
        if name not in DEFAULT_NAMESPACES:
            raise ValueError(f"Unknown repository namespace: {name}")
        if not isinstance(namespace, str) or not namespace.strip():
            raise ValueError(f"Invalid repository namespace for {name}")
        resolved[name] = namespace.strip()
    return resolved
