"""Wireframe 252 Admin parity tests (#336)."""

from __future__ import annotations

import ast
from pathlib import Path

from ui import admin_view

TENANTS = {
    "enabled": True,
    "tenants": [
        {
            "id": "acme",
            "workspace": "prod",
            "app": "console",
            "budget_cap_usd": 25.0,
            "top_k_max": 10,
            "allowed_models": ["local-qwen"],
        },
        {
            "id": "default",
            "workspace": "default",
            "app": "default",
        },
    ],
}

USERS = {
    "enabled": True,
    "users": [
        {
            "id": "u-1",
            "userName": "alice@example.test",
            "active": True,
            "role": "architect",
            "groups": ["team-arch"],
        },
        {
            "id": "u-2",
            "userName": "bob@example.test",
            "active": False,
            "role": "viewer",
            "groups": [],
        },
        {
            "id": "u-3",
            "userName": "carol@example.test",
            "active": True,
            "role": "analyst",
            "groups": ["team-data"],
        },
        {
            "id": "u-4",
            "userName": "dave@example.test",
            "active": True,
            "role": "viewer",
            "groups": ["team-audit"],
        },
    ],
}

AUDIT = {
    "events": [
        {
            "timestamp": "2026-11-25T10:00:00Z",
            "event_type": "config",
            "action": "pipeline_rebuild",
            "outcome": "denied",
            "request_id": "req-1",
            "tenant": "acme",
        },
        {
            "timestamp": "2026-11-25T09:58:00Z",
            "event_type": "query",
            "action": "query",
            "outcome": "allowed",
            "request_id": "req-2",
            "tenant": "acme",
        },
    ]
}


def test_wireframe_constants_match_approved_mockup() -> None:
    assert admin_view.WIREFRAME_TITLE == (
        "Admin - tenant policy, directory and audit evidence"
    )
    assert admin_view.WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert admin_view.WIREFRAME_HINT == "HTTP-only console"
    assert admin_view.WIREFRAME_TENANTS_SECTION == "Tenants"
    assert admin_view.WIREFRAME_USERS_SECTION == "Users (identity directory)"
    assert admin_view.WIREFRAME_AUDIT_SECTION == "Recent audit (metadata only)"
    assert admin_view.WIREFRAME_CHANGE_HINT == (
        "Tenant updates: select tenant, set optional cap, tick confirmation, then submit"
    )
    assert admin_view.WIREFRAME_RAW_CAPTION == (
        "Raw payload (redacted) expander below"
    )


def test_wireframe_kpis_match_svg_labels_and_values() -> None:
    rows = admin_view.wireframe_admin_kpis(TENANTS, USERS, AUDIT)
    assert [row["label"] for row in rows] == [
        "Tenant isolation",
        "Tenants",
        "Directory",
        "Active users",
        "Recent events",
    ]
    assert [row["value"] for row in rows] == ["On", "2", "On", "3", "2"]


def test_wireframe_tenant_cards_match_compact_policy_lines() -> None:
    cards = admin_view.wireframe_tenant_cards(TENANTS)
    assert cards[0]["budget_text"] == "25.00"
    assert cards[0]["top_k_text"] == "10"
    assert cards[0]["models_text"] == "local-qwen"
    assert cards[1]["budget_text"] == "-"
    assert cards[1]["models_text"] == "all configured"
    html = admin_view.wireframe_tenant_cards_markdown(cards)
    assert "workspace prod / app console" in html
    assert "budget cap 25.00 / top_k 10" in html
    assert "models local-qwen" in html
    assert "genai-admin-wireframe-tenant" in html
    assert "No tenants returned." in admin_view.wireframe_tenant_cards_markdown([])


def test_wireframe_tenant_cards_escape_hostile_ids() -> None:
    html = admin_view.wireframe_tenant_cards_markdown(
        admin_view.wireframe_tenant_cards(
            {"tenants": [{"id": "<script>alert(1)</script>"}]}
        )
    )
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>" not in html


def test_wireframe_banners_match_scope_and_change_copy() -> None:
    alerts = admin_view.wireframe_banners(TENANTS, USERS)
    assert len(alerts) == 2
    assert alerts[0]["message"] == (
        "Tenant scope: requests are scoped to the resolved tenant"
    )
    assert alerts[1]["message"] == (
        "Change control: confirm update tenant configuration before submitting"
    )
    html = admin_view.banners_markdown(alerts)
    assert "Tenant scope:" in html
    assert "Change control:" in html
    disabled = admin_view.wireframe_banners({}, {})
    assert len(disabled) == 3
    assert "single-tenant mode" in disabled[0]["message"]
    assert "Identity is disabled" in disabled[2]["message"]


def test_wireframe_sections_match_svg_titles() -> None:
    sections = admin_view.wireframe_section_cards(
        "<p>tenants</p>", "<p>users</p>", "<p>audit</p>"
    )
    assert [section["title"] for section in sections] == [
        "Tenants",
        "Users (identity directory)",
        "Recent audit (metadata only)",
    ]
    html = admin_view.sections_markdown(sections)
    assert "Metadata-only CSV export" in html
    assert "Change control" not in html


def test_wireframe_view_models_bundle_sections_and_redact_raw_payload() -> None:
    view = admin_view.wireframe_admin_view_models(
        TENANTS,
        USERS,
        AUDIT,
        {"role": "admin", "api_key": "sk-wireframe-secret"},
    )
    assert view["mockup"] == "Illustrative mock-up"
    assert view["hint"] == "HTTP-only console"
    assert view["change_hint"] == admin_view.WIREFRAME_CHANGE_HINT
    assert view["raw_caption"] == admin_view.WIREFRAME_RAW_CAPTION
    assert view["raw"]["access"]["api_key"] == "[REDACTED]"
    assert "sk-wireframe-secret" not in str(view)
    assert view["kpis"][1]["value"] == "2"
    assert "Recent audit (metadata only)" in view["sections_markdown"]


def test_wireframe_view_models_handle_empty_payloads() -> None:
    view = admin_view.wireframe_admin_view_models({}, {}, {})
    assert view["tenants"] == []
    assert view["users"] == []
    assert view["audit"] == []
    assert view["kpis"][0]["value"] == "Off"
    assert view["kpis"][2]["value"] == "Off"
    assert "No tenants returned." in view["sections_markdown"]
    assert "No users returned" in view["sections_markdown"]
    assert "No recent audit events." in view["sections_markdown"]


def test_admin_screen_wires_wireframe_252_contract() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    start = source.index("def screen_admin")
    end = source.index("\ndef ", start + 1)
    body = source[start:end]
    for token in (
        "ADMIN_WIREFRAME_TITLE",
        "ADMIN_WIREFRAME_MOCKUP_LABEL",
        "ADMIN_WIREFRAME_HINT",
        "wireframe_admin_view_models(",
        "admin_view_models(",
        'kpi_strip_markdown(view["kpis"])',
        'view["banners_markdown"]',
        'view["sections_markdown"]',
        'view["change_hint"]',
        'view["raw_caption"]',
        "with st.expander(DETAIL_EXPANDER_LABEL)",
        'st.json(view["raw"])',
        "st.checkbox(",
        "Download audit CSV",
    ):
        assert token in body
    assert "st.dataframe(" not in body
    assert "st.metric(" not in body
    for earlier, later in (
        ("ADMIN_WIREFRAME_MOCKUP_LABEL", 'kpi_strip_markdown(view["kpis"])'),
        ('kpi_strip_markdown(view["kpis"])', 'view["banners_markdown"]'),
        ('view["banners_markdown"]', 'view["sections_markdown"]'),
        ('view["sections_markdown"]', 'view["change_hint"]'),
        ('view["change_hint"]', "Download audit CSV"),
        ("Download audit CSV", 'view["raw_caption"]'),
    ):
        assert body.index(earlier) < body.index(later)


def test_theme_and_docs_index_wireframe_252() -> None:
    assert Path("docs/wireframes/252-admin-view.excalidraw").is_file()
    assert Path("docs/wireframes/252-admin-view.svg").is_file()
    plan = Path("docs/ui-enterprise-look-and-feel-plan.md").read_text(
        encoding="utf-8"
    )
    assert "252-admin-view.svg" in plan
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert "genai-admin-wireframe-tenant" in theme
    assert "genai-admin-wireframe-line" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 252 Admin parity" in docs
    assert "#336 (`ui/wireframes-240-256`)" in docs


def test_admin_view_wireframe_helpers_stay_pure() -> None:
    source = Path("ui/admin_view.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    for module in imported:
        assert module != "streamlit"
        assert not module.startswith("app")
        assert not module.startswith("core")
