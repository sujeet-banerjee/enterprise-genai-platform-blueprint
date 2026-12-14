"""Admin operations console tests (#304).

Structural + pure-helper coverage for auth providers, roles, tenant
users/RBAC, API keys, superusers and organizations. Streamlit is not
installed in CI, so the screen contract is checked structurally.
"""

from __future__ import annotations

from pathlib import Path

from ui import admin_console
from ui.client import ApiClient

TENANT = "acme"

PROVIDERS = {
    "enabled": True,
    "default_provider": "corp-oidc",
    "providers": [
        {
            "id": "corp-oidc",
            "type": "oidc",
            "enabled": True,
            "priority": 10,
            "tenant_scope": ["acme"],
            "issuer": "https://idp.example.test",
            "default_role": "viewer",
            "scim_enabled": True,
            "client_secret": "super-secret-value",
            "claims": {"sub": "sub", "email": "email"},
        },
        {"id": "legacy-saml", "type": "saml", "enabled": False},
    ],
}

ROLES = {
    "enabled": True,
    "roles": [
        {"role": "admin", "capabilities": ["admin", "rebuild"], "builtin": True},
        {"role": "analyst", "capabilities": ["query"], "top_k_max": 5, "allowed_models": ["m1"]},
    ],
}

USERS = {
    "enabled": True,
    "tenant": "acme",
    "users": [
        {
            "tenant": "acme",
            "user_id": "u-1",
            "user_name": "alice@example.test",
            "active": True,
            "roles": ["analyst"],
            "groups": ["team-arch"],
            "organization_id": "org-1",
        },
        {"tenant": "acme", "user_id": "u-2", "user_name": "bob@example.test", "active": False},
    ],
}

KEYS = {
    "enabled": True,
    "tenant_id": "acme",
    "keys": [
        {
            "key_id": "k-1",
            "tenant": "acme",
            "name": "ci",
            "visible_prefix": "sk_live_ab",
            "status": "active",
            "roles": ["analyst"],
            "last_used_at": 1733000000,
        },
        {"key_id": "k-2", "tenant": "acme", "name": "old", "visible_prefix": "sk_live_cd", "revoked_at": 1733000000},
    ],
    "api_key": "sk_live_SECRET_VALUE",
}

SUPERUSERS = {
    "enabled": True,
    "superusers": [{"subject": "root@example.test", "seeded": True}],
}

ORGS = {
    "enabled": True,
    "organizations": [
        {"id": "org-1", "name": "Acme", "tenant_ids": ["acme", "beta"]}
    ],
}


def test_admin_console_helpers_are_pure() -> None:
    source = Path("ui/admin_console.py").read_text(encoding="utf-8")
    for forbidden in (
        "import streamlit",
        "from app.",
        "from core.",
        "import app.",
        "import core.",
    ):
        assert forbidden not in source


def test_client_exposes_admin_operation_methods() -> None:
    client = ApiClient()
    for name in (
        "admin_roles",
        "admin_upsert_role",
        "admin_delete_role",
        "admin_auth_providers",
        "admin_auth_provider",
        "admin_create_auth_provider",
        "admin_update_auth_provider",
        "admin_delete_auth_provider",
        "admin_test_auth_provider",
        "admin_tenant_users",
        "admin_create_tenant_user",
        "admin_update_user",
        "admin_delete_tenant_user",
        "admin_assign_user_roles",
        "admin_tenant_api_keys",
        "admin_create_api_key",
        "admin_rotate_api_key",
        "admin_revoke_api_key",
        "admin_superusers",
        "admin_add_superuser",
        "admin_remove_superuser",
        "admin_organizations",
    ):
        assert callable(getattr(client, name))
    assert hasattr(client, "patch") and hasattr(client, "delete")


def test_client_uses_shipped_admin_paths() -> None:
    source = Path("ui/client.py").read_text(encoding="utf-8")
    for path in (
        "/v1/admin/roles",
        "/v1/admin/auth-providers",
        "/v1/admin/auth-providers/{provider_id}",
        "/v1/admin/auth-providers/{provider_id}:test",
        "/v1/admin/tenants/{tenant_id}/users",
        "/v1/admin/tenants/{tenant_id}/users/{user_id}",
        "/v1/admin/tenants/{tenant_id}/users/{user_id}/roles",
        "/v1/admin/tenants/{tenant_id}/api-keys",
        "/v1/admin/tenants/{tenant_id}/api-keys/{key_id}:rotate",
        "/v1/admin/superusers",
        "/v1/admin/organizations",
    ):
        assert path in source, path


def test_has_capability_treats_rebuild_and_admin_as_superuser() -> None:
    assert admin_console.has_capability(["rebuild"], "auth_provider_manage")
    assert admin_console.has_capability(["admin"], ("role_write", "identity_write"))
    assert admin_console.has_capability(["role_read"], ("role_read", "rebuild"))
    assert not admin_console.has_capability(["query"], "role_write")
    assert not admin_console.has_capability([], ("role_write", "identity_write"))


def test_provider_rows_redact_and_never_render_secret_config() -> None:
    rows = admin_console.provider_rows(PROVIDERS)
    assert [row["id"] for row in rows] == ["corp-oidc", "legacy-saml"]
    assert rows[0]["default"] is True
    assert rows[0]["status"] == "Enabled"
    assert rows[1]["status"] == "Disabled"
    html = admin_console.providers_table_markdown(rows)
    assert "genai-admin-console-table" in html
    assert "idp.example.test" in html
    assert "super-secret-value" not in html
    assert "claims" not in html
    assert "No auth providers returned" in admin_console.providers_table_markdown([])


def test_provider_test_markdown_surfaces_result_without_secrets() -> None:
    ok = admin_console.provider_test_markdown(
        {"ok": True, "provider_id": "corp-oidc", "type": "oidc"}
    )
    assert "corp-oidc" in ok and "succeeded" in ok
    failed = admin_console.provider_test_markdown(
        {"ok": False, "provider_id": "corp-oidc", "errors": ["missing issuer"]}
    )
    assert "missing issuer" in failed


def test_role_rows_and_table_mark_builtin_and_custom() -> None:
    rows = admin_console.role_rows(ROLES)
    assert rows[0]["builtin"] is True
    assert rows[1]["builtin"] is False
    html = admin_console.roles_table_markdown(rows)
    assert "analyst" in html
    assert "Built-in" in html and "Custom" in html
    assert "No roles returned" in admin_console.roles_table_markdown([])


def test_tenant_user_rows_mark_status_and_escape_ids() -> None:
    rows = admin_console.tenant_user_rows(USERS)
    assert rows[0]["active"] is True
    assert rows[1]["active"] is False
    assert rows[0]["roles"] == ["analyst"]
    html = admin_console.tenant_users_table_markdown(rows)
    assert "alice@example.test" in html
    assert "Active" in html and "Disabled" in html
    escaped = admin_console.tenant_users_table_markdown(
        admin_console.tenant_user_rows(
            {"users": [{"user_id": "u", "user_name": "<script>x</script>"}]}
        )
    )
    assert "&lt;script&gt;x&lt;/script&gt;" in escaped
    assert "<script>x</script>" not in escaped


def test_api_key_rows_show_prefix_only_and_never_raw_key() -> None:
    rows = admin_console.api_key_rows(KEYS)
    assert rows[0]["visible_prefix"] == "sk_live_ab"
    assert rows[0]["status"] == "Active"
    assert rows[1]["status"] == "Revoked"
    rendered = admin_console.api_keys_table_markdown(rows) + str(rows)
    assert "sk_live_ab" in rendered
    assert "sk_live_SECRET_VALUE" not in rendered
    assert "api_key" not in rendered
    notice = admin_console.key_action_notice(
        "created",
        {
            "key": {"key_id": "k-1", "visible_prefix": "sk_live_ab"},
            "api_key": "sk_live_SECRET_VALUE",
        },
    )
    assert "sk_live_SECRET_VALUE" not in notice
    assert "sk_live_ab" in notice


def test_superuser_and_organization_rows() -> None:
    su = admin_console.superuser_rows(SUPERUSERS)
    assert su[0]["subject"] == "root@example.test"
    assert "Seeded" in admin_console.superusers_table_markdown(su)
    org = admin_console.organization_rows(ORGS)
    html = admin_console.organizations_table_markdown(org)
    assert "Acme" in html and "alpha" not in html and "beta" in html
    assert "No organizations returned" in admin_console.organizations_table_markdown([])


def test_admin_console_kpis_count_resources() -> None:
    kpis = admin_console.admin_console_kpis(PROVIDERS, ROLES, KEYS, SUPERUSERS)
    labels = [kpi["label"] for kpi in kpis]
    assert labels == ["Auth providers", "Roles", "API keys", "Superusers"]
    assert kpis[0]["value"] == "1"
    assert kpis[1]["value"] == "2"
    assert kpis[2]["value"] == "2"
    assert kpis[3]["value"] == "1"


def test_app_wires_capability_gated_admin_console() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    assert "_render_admin_console(api, caps)" in source
    for call in (
        "api.admin_auth_providers()",
        "api.admin_test_auth_provider(",
        "api.admin_roles()",
        "api.admin_upsert_role(",
        "api.admin_delete_role(",
        "api.admin_tenant_users(",
        "api.admin_assign_user_roles(",
        "api.admin_tenant_api_keys(",
        "api.admin_create_api_key(",
        "api.admin_rotate_api_key(",
        "api.admin_revoke_api_key(",
        "api.admin_superusers()",
        "api.admin_add_superuser(",
        "api.admin_remove_superuser(",
        "api.admin_organizations()",
    ):
        assert call in source, call
    assert "has_capability(" in source
    assert "NO_RAW_KEY_NOTE" in source
    assert "key_action_notice(" in source
    assert "confirm_action('delete role')" in source
    assert "confirm_action('assign user roles')" in source


def test_theme_and_docs_index_admin_console() -> None:
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert "genai-admin-console-table" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "#304" in docs
    assert "Admin operations console" in docs
