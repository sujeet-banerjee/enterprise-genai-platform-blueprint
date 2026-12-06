"""Admin operations console view models (issue #304).

Pure helpers for the console's Admin operations panels: auth providers,
roles, tenant users/RBAC, API keys, superusers and organizations. No
Streamlit or backend imports. Every user-controlled string is escaped and
secret-bearing values are never rendered (only redacted metadata/prefixes).
"""

from __future__ import annotations

from html import escape
from typing import Any, Dict, Iterable, List, Mapping, Sequence

from ui.components import badge_model, kpi_strip, redact_payload

_MAX_TEXT = 120

ADMIN_CONSOLE_TITLE = "Admin operations - identity, access and keys"
ADMIN_CONSOLE_HINT = "HTTP-only console - redacted metadata only"
NO_RAW_KEY_NOTE = (
    "Raw API keys are never displayed in the console; only the visible prefix "
    "and lifecycle metadata are shown."
)
CONFIRM_HINT = "Sensitive changes require the confirmation checkbox before submitting."

PROVIDER_SECTION = "Auth providers"
ROLES_SECTION = "Roles and capabilities"
USERS_SECTION = "Tenant users and RBAC"
API_KEYS_SECTION = "Tenant API keys"
SUPERUSERS_SECTION = "Global superusers"
ORGANIZATIONS_SECTION = "Organizations"

DESTRUCTIVE_ACTIONS = (
    "delete role",
    "deactivate user",
    "assign user roles",
    "revoke API key",
    "rotate API key",
    "remove superuser",
    "delete auth provider",
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    return str(value).strip()


def _short(value: Any, limit: int = _MAX_TEXT) -> str:
    text = _text(value)
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _list(value: Any, limit: int = 80) -> List[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    return [item for item in (_short(entry, limit) for entry in value) if item]


def _cell(value: Any, raw: bool = False) -> str:
    text = _short(value) or "-"
    return text if raw else escape(text)


def _badge_cell(badge: Mapping[str, Any]) -> str:
    tone = _text(badge.get("tone")).lower() or "neutral"
    label = escape(_text(badge.get("label")) or "unknown")
    return f'<span class="genai-chip genai-chip-{tone}">{label}</span>'


def has_capability(capabilities: Iterable[Any], required: Any) -> bool:
    """Return whether the effective capabilities satisfy a requirement.

    ``rebuild`` and ``admin`` are treated as full-capability roles because the
    backend gates every ``/v1/admin/*`` route with one of them. A tuple of
    requirements is satisfied when the caller has any one of them.
    """
    caps = {str(item) for item in capabilities or []}
    if caps & {"rebuild", "admin"}:
        return True
    if isinstance(required, str):
        return required in caps
    return any(str(item) in caps for item in required or ())


def _table_markdown(
    headers: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    empty: str,
    class_name: str = "genai-admin-console-table",
) -> str:
    if not rows:
        return f'<div class="genai-card genai-muted">{escape(empty)}</div>'
    head = "".join(f"<th>{escape(header)}</th>" for header in headers)
    body = "".join(
        "<tr>" + "".join(str(cell) for cell in row.get("cells") or []) + "</tr>"
        for row in rows
    )
    return (
        f'<table class="{class_name}"><thead><tr>{head}</tr></thead>'
        f"<tbody>{body}</tbody></table>"
    )


def provider_rows(data: Any) -> List[Dict[str, Any]]:
    """Resolve auth providers to escaped rows; secrets are never included."""
    payload = _mapping(data)
    default_provider = _text(payload.get("default_provider"))
    rows: List[Dict[str, Any]] = []
    for raw in payload.get("providers") or []:
        provider = _mapping(raw)
        if not provider:
            continue
        provider_id = _short(provider.get("id")) or "-"
        enabled = bool(provider.get("enabled", True))
        is_default = provider_id == default_provider
        status = "Enabled" if enabled else "Disabled"
        badge = badge_model("success" if enabled else "neutral", status)
        rows.append(
            {
                "id": provider_id,
                "type": _short(provider.get("type")) or "oidc",
                "status": status,
                "enabled": enabled,
                "default": is_default,
                "priority": _short(provider.get("priority")) or "0",
                "tenant_scope": ", ".join(_list(provider.get("tenant_scope")))
                or "all tenants",
                "issuer": _short(redact_payload(provider.get("issuer"))) or "-",
                "default_role": _short(provider.get("default_role")) or "-",
                "scim": bool(provider.get("scim_enabled")),
                "cells": [
                    f"<td><code>{_cell(provider_id)}</code>{' <em>default</em>' if is_default else ''}</td>",
                    f"<td>{_cell(provider.get('type') or 'oidc')}</td>",
                    f"<td>{_badge_cell(badge)}</td>",
                    f"<td>{_cell(', '.join(_list(provider.get('tenant_scope'))) or 'all tenants')}</td>",
                    f"<td>{_cell(redact_payload(provider.get('issuer')) or '-')}</td>",
                    f"<td>{_cell(provider.get('default_role') or '-')}</td>",
                ],
            }
        )
    return rows


def providers_table_markdown(rows: Iterable[Mapping[str, Any]]) -> str:
    return _table_markdown(
        ["Provider", "Type", "Status", "Scope", "Issuer", "Default role"],
        list(rows or []),
        "No auth providers returned or the registry is disabled.",
    )


def provider_test_markdown(result: Any) -> str:
    """Render a provider validation result without echoing secret config."""
    payload = _mapping(result)
    provider_id = _short(payload.get("provider_id")) or "provider"
    if payload.get("ok"):
        detail = "Validation succeeded."
    else:
        errors = _list(payload.get("errors")) or ["Validation failed."]
        detail = "; ".join(errors[:3])
    return f"`{escape(provider_id)}`: {escape(detail)}"


def role_rows(data: Any) -> List[Dict[str, Any]]:
    payload = _mapping(data)
    rows: List[Dict[str, Any]] = []
    for raw in payload.get("roles") or []:
        role = _mapping(raw)
        if not role:
            continue
        name = _short(role.get("role")) or "-"
        builtin = bool(role.get("builtin"))
        status = "Built-in" if builtin else "Custom"
        badge = badge_model("neutral" if builtin else "success", status)
        capabilities = _list(role.get("capabilities"))
        models = _list(role.get("allowed_models"))
        top_k = role.get("top_k_max")
        rows.append(
            {
                "name": name,
                "capabilities": capabilities,
                "builtin": builtin,
                "top_k_max": top_k,
                "cells": [
                    f"<td><code>{_cell(name)}</code></td>",
                    f"<td>{_cell(', '.join(capabilities) or '-')}</td>",
                    f"<td>{_cell('-' if top_k is None else top_k)}</td>",
                    f"<td>{_cell(', '.join(models) or 'all configured')}</td>",
                    f"<td>{_badge_cell(badge)}</td>",
                ],
            }
        )
    return rows


def roles_table_markdown(rows: Iterable[Mapping[str, Any]]) -> str:
    return _table_markdown(
        ["Role", "Capabilities", "Top-k max", "Models", "Type"],
        list(rows or []),
        "No roles returned or role management is disabled.",
    )


def tenant_user_rows(data: Any) -> List[Dict[str, Any]]:
    """Resolve tenant users (RBAC records) or SCIM directory users to rows."""
    payload = _mapping(data)
    rows: List[Dict[str, Any]] = []
    for raw in payload.get("users") or []:
        user = _mapping(raw)
        if not user:
            continue
        user_id = _short(user.get("user_id") or user.get("id")) or "-"
        name = _short(
            user.get("user_name") or user.get("userName") or user.get("display_name")
        ) or user_id
        active = user.get("active", True)
        is_active = bool(active) if isinstance(active, bool) else _text(active).lower() in {
            "active",
            "enabled",
            "true",
        }
        roles = _list(user.get("roles")) or _list(user.get("role"))
        status = "Active" if is_active else "Disabled"
        badge = badge_model("success" if is_active else "warning", status)
        rows.append(
            {
                "user_id": user_id,
                "name": name,
                "active": is_active,
                "roles": roles,
                "groups": _list(user.get("groups")),
                "tenant": _short(user.get("tenant") or payload.get("tenant")) or "-",
                "organization_id": _short(user.get("organization_id")) or "-",
                "cells": [
                    f"<td><span>{_cell(name)}</span><br><code>{_cell(user_id)}</code></td>",
                    f"<td>{_cell(', '.join(roles) or '-')}</td>",
                    f"<td>{_cell(', '.join(_list(user.get('groups'))) or '-')}</td>",
                    f"<td>{_badge_cell(badge)}</td>",
                    f"<td>{_cell(user.get('tenant') or payload.get('tenant') or '-')}</td>",
                ],
            }
        )
    return rows


def tenant_users_table_markdown(rows: Iterable[Mapping[str, Any]]) -> str:
    return _table_markdown(
        ["User", "Roles", "Groups", "Status", "Tenant"],
        list(rows or []),
        "No tenant users returned or identity management is disabled.",
    )


def api_key_rows(data: Any) -> List[Dict[str, Any]]:
    """Resolve API keys to rows showing prefix/metadata only."""
    payload = _mapping(data)
    rows: List[Dict[str, Any]] = []
    for raw in payload.get("keys") or []:
        key = _mapping(raw)
        if not key:
            continue
        prefix = _short(key.get("visible_prefix")) or "-"
        revoked = key.get("revoked_at") is not None or _text(key.get("status")).lower() == "revoked"
        expired = _text(key.get("status")).lower() == "expired"
        status = "Revoked" if revoked else ("Expired" if expired else "Active")
        tone = "danger" if revoked else ("warning" if expired else "success")
        badge = badge_model(tone, status)
        rows.append(
            {
                "key_id": _short(key.get("key_id")) or "-",
                "name": _short(key.get("name")) or "-",
                "visible_prefix": prefix,
                "status": status,
                "roles": _list(key.get("roles")),
                "capabilities": _list(key.get("capabilities")),
                "expires_at": _short(key.get("expires_at")) or "-",
                "last_used_at": _short(key.get("last_used_at")) or "-",
                "rotation_count": key.get("rotation_count"),
                "cells": [
                    f"<td>{_cell(key.get('name') or '-')}</td>",
                    f"<td><code>{_cell(prefix)}</code></td>",
                    f"<td>{_badge_cell(badge)}</td>",
                    f"<td>{_cell(', '.join(_list(key.get('roles'))) or '-')}</td>",
                    f"<td>{_cell(key.get('expires_at') or '-')}</td>",
                    f"<td>{_cell(key.get('last_used_at') or '-')}</td>",
                ],
            }
        )
    return rows


def api_keys_table_markdown(rows: Iterable[Mapping[str, Any]]) -> str:
    return _table_markdown(
        ["Name", "Prefix", "Status", "Roles", "Expires", "Last used"],
        list(rows or []),
        "No API keys returned or tenant API keys are disabled.",
    )


def key_action_notice(action: str, data: Any) -> str:
    """Describe a key lifecycle result without ever echoing the raw key."""
    payload = _mapping(data)
    key = _mapping(payload.get("key"))
    prefix = _short(key.get("visible_prefix")) or "-"
    key_id = _short(key.get("key_id")) or "-"
    return (
        f"API key {action}: key_id={escape(key_id)} prefix={escape(prefix)}. "
        f"{escape(NO_RAW_KEY_NOTE)}"
    )


def superuser_rows(data: Any) -> List[Dict[str, Any]]:
    payload = _mapping(data)
    rows: List[Dict[str, Any]] = []
    for raw in payload.get("superusers") or []:
        row = _mapping(raw)
        if not row:
            continue
        subject = _short(row.get("subject")) or "-"
        seeded = bool(row.get("seeded"))
        badge = badge_model("success" if seeded else "neutral", "Seeded" if seeded else "Manual")
        rows.append(
            {
                "subject": subject,
                "seeded": seeded,
                "cells": [
                    f"<td><code>{_cell(subject)}</code></td>",
                    f"<td>{_badge_cell(badge)}</td>",
                ],
            }
        )
    return rows


def superusers_table_markdown(rows: Iterable[Mapping[str, Any]]) -> str:
    return _table_markdown(
        ["Subject", "Source"],
        list(rows or []),
        "No superusers returned or superuser management is disabled.",
    )


def organization_rows(data: Any) -> List[Dict[str, Any]]:
    payload = _mapping(data)
    rows: List[Dict[str, Any]] = []
    for raw in payload.get("organizations") or []:
        org = _mapping(raw)
        if not org:
            continue
        org_id = _short(org.get("id")) or "-"
        tenants = _list(org.get("tenant_ids"))
        rows.append(
            {
                "id": org_id,
                "name": _short(org.get("name")) or "-",
                "tenants": tenants,
                "cells": [
                    f"<td><code>{_cell(org_id)}</code></td>",
                    f"<td>{_cell(org.get('name') or '-')}</td>",
                    f"<td>{_cell(', '.join(tenants) or '-')}</td>",
                ],
            }
        )
    return rows


def organizations_table_markdown(rows: Iterable[Mapping[str, Any]]) -> str:
    return _table_markdown(
        ["Organization", "Name", "Member tenants"],
        list(rows or []),
        "No organizations returned or organization management is disabled.",
    )


def admin_console_kpis(
    providers_data: Any,
    roles_data: Any,
    keys_data: Any,
    superusers_data: Any,
) -> List[Dict[str, Any]]:
    providers = provider_rows(providers_data)
    roles = role_rows(roles_data)
    keys = api_key_rows(keys_data)
    superusers = superuser_rows(superusers_data)
    active_providers = sum(1 for row in providers if row["enabled"])
    active_keys = sum(1 for row in keys if row["status"] == "Active")
    custom_roles = sum(1 for row in roles if not row["builtin"])
    return kpi_strip(
        [
            {
                "label": "Auth providers",
                "value": active_providers,
                "status": badge_model("success" if active_providers else "warning", "On" if active_providers else "Off"),
            },
            {"label": "Roles", "value": len(roles), "hint": f"{custom_roles} custom"},
            {"label": "API keys", "value": len(keys), "hint": f"{active_keys} active"},
            {"label": "Superusers", "value": len(superusers)},
        ]
    )


__all__ = [
    "ADMIN_CONSOLE_HINT",
    "ADMIN_CONSOLE_TITLE",
    "API_KEYS_SECTION",
    "CONFIRM_HINT",
    "DESTRUCTIVE_ACTIONS",
    "NO_RAW_KEY_NOTE",
    "ORGANIZATIONS_SECTION",
    "PROVIDER_SECTION",
    "ROLES_SECTION",
    "SUPERUSERS_SECTION",
    "USERS_SECTION",
    "admin_console_kpis",
    "api_key_rows",
    "api_keys_table_markdown",
    "has_capability",
    "key_action_notice",
    "organization_rows",
    "organizations_table_markdown",
    "provider_rows",
    "provider_test_markdown",
    "providers_table_markdown",
    "role_rows",
    "roles_table_markdown",
    "superuser_rows",
    "superusers_table_markdown",
    "tenant_user_rows",
    "tenant_users_table_markdown",
]
