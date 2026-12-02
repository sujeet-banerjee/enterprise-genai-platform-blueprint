"""Wireframe 251 Access / RBAC parity tests (#335)."""

from __future__ import annotations

import ast
from pathlib import Path

from ui import access_view

ACCESS = {
    "enabled": True,
    "role": "architect",
    "capabilities": ["query", "batch", "evaluate", "experiment", "rebuild", "admin"],
    "top_k_max": 10,
    "allowed_models": ["local-qwen"],
    "tenant": {"id": "acme", "workspace": "prod", "app": "console"},
    "identity_enabled": True,
    "subject": "alice@example.test",
    "groups": ["team-arch"],
    "request_id": "req-1",
    "api_key": "sk-wireframe-secret",
}


def test_wireframe_constants_match_approved_mockup() -> None:
    assert access_view.WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert access_view.WIREFRAME_HINT == "HTTP-only console"
    assert access_view.WIREFRAME_KPI_SECTION == "Identity and access KPIs"
    assert access_view.WIREFRAME_PERSONA_SECTION == "Current persona"
    assert access_view.WIREFRAME_CAPABILITIES_SECTION == "Capabilities"
    assert access_view.WIREFRAME_NOTES_SECTION == "What this means (plain language)"
    assert access_view.WIREFRAME_RAW_CAPTION == (
        "Raw payload (redacted) - expand for full JSON"
    )
    assert access_view.WIREFRAME_EMPTY_STATE == (
        "No access context returned by /v1/access."
    )


def test_wireframe_kpis_match_svg_labels_and_values() -> None:
    rows = access_view.wireframe_kpis(ACCESS)
    assert [row["label"] for row in rows] == [
        "Access control",
        "Role",
        "Sign-in",
        "Retrieval depth",
        "Capabilities",
    ]
    assert [row["value"] for row in rows] == [
        "Enabled",
        "architect",
        "SSO session",
        "10 documents",
        "6 granted",
    ]


def test_wireframe_persona_uses_compact_rows_and_escapes_values() -> None:
    html = access_view.wireframe_persona_markdown(ACCESS)
    assert "Current persona" in html
    assert "Role: architect" in html
    assert "Access control: Enabled" in html
    assert "Sign-in: SSO session" in html
    assert "Signed in as: alice@example.test" in html
    assert "Tenant: acme / prod / console" in html
    assert "Retrieval depth: 10 documents" in html
    assert "Models: local-qwen" in html
    hostile = access_view.wireframe_persona_markdown(
        {**ACCESS, "role": "<script>alert(1)</script>", "api_key": "sk-secret"}
    )
    assert "&lt;script&gt;" in hostile
    assert "<script>" not in hostile
    assert "sk-secret" not in hostile


def test_wireframe_capabilities_render_granted_not_granted_and_extras() -> None:
    html = access_view.wireframe_capabilities_markdown(
        {**ACCESS, "capabilities": [*ACCESS["capabilities"], "custom"]}
    )
    assert "Use the platform" in html
    assert "Configure and inspect" in html
    assert "Oversight" in html
    assert "Granted" in html
    assert "Not granted" in html
    assert "Ask a single question" in html
    assert "Other grants - custom" in html
    assert "genai-access-wireframe-item" in html


def test_wireframe_notes_are_plain_language_three_lines() -> None:
    html = access_view.wireframe_notes_markdown(ACCESS)
    assert "What this means (plain language)" in html
    assert html.count("<li>") == 3
    assert "every request is checked against your role" in html
    assert "tenant acme" in html
    assert "at most 10 documents per request" in html
    assert "top_k_max" not in html
    assert "sk-wireframe-secret" not in html


def test_wireframe_view_models_bundle_sections_and_redact_raw_payload() -> None:
    view = access_view.wireframe_access_view_models(ACCESS)
    assert view["has_context"] is True
    assert set(view["sections"]) == {
        "kpis",
        "persona",
        "capabilities",
        "notes",
        "raw",
    }
    assert view["mockup"] == "Illustrative mock-up"
    assert view["hint"] == "HTTP-only console"
    assert view["raw"]["api_key"] == "[REDACTED]"
    rendered = "".join(
        value for value in view.values() if isinstance(value, str)
    )
    assert "sk-wireframe-secret" not in rendered


def test_wireframe_view_models_use_empty_state_without_context() -> None:
    view = access_view.wireframe_access_view_models({})
    assert view["has_context"] is False
    assert access_view.WIREFRAME_EMPTY_STATE in view["empty_state_markdown"]
    assert "genai-access-wireframe-empty" in view["empty_state_markdown"]


def test_access_screen_wires_wireframe_251_contract() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    start = source.index("def screen_access")
    end = source.index("\ndef ", start + 1)
    body = source[start:end]
    for token in (
        "ACCESS_WIREFRAME_MOCKUP_LABEL",
        "ACCESS_WIREFRAME_HINT",
        "ACCESS_WIREFRAME_KPI_SECTION",
        "ACCESS_WIREFRAME_PERSONA_SECTION",
        "ACCESS_WIREFRAME_CAPABILITIES_SECTION",
        "ACCESS_WIREFRAME_NOTES_SECTION",
        "ACCESS_WIREFRAME_RAW_CAPTION",
        "wireframe_access_view_models(",
        "access_view_models(",
        'view["has_context"]',
        'view["empty_state_markdown"]',
        'kpi_strip_markdown(view["kpis"])',
        'view["summary_markdown"]',
        'view["capabilities_markdown"]',
        'view["policy_markdown"]',
        "with st.expander(DETAIL_EXPANDER_LABEL)",
        'st.json(view["raw"])',
    ):
        assert token in body
    assert "st.dataframe(" not in body
    assert "st.metric(" not in body
    for earlier, later in (
        ("ACCESS_WIREFRAME_KPI_SECTION", "ACCESS_WIREFRAME_PERSONA_SECTION"),
        ("ACCESS_WIREFRAME_PERSONA_SECTION", "ACCESS_WIREFRAME_CAPABILITIES_SECTION"),
        ("ACCESS_WIREFRAME_CAPABILITIES_SECTION", "ACCESS_WIREFRAME_NOTES_SECTION"),
        ("ACCESS_WIREFRAME_NOTES_SECTION", "ACCESS_WIREFRAME_RAW_CAPTION"),
    ):
        assert body.index(earlier) < body.index(later)


def test_theme_and_docs_index_wireframe_251() -> None:
    assert Path("docs/wireframes/251-access-view.excalidraw").is_file()
    assert Path("docs/wireframes/251-access-view.svg").is_file()
    plan = Path("docs/ui-enterprise-look-and-feel-plan.md").read_text(
        encoding="utf-8"
    )
    assert "251-access-view.svg" in plan
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert "genai-access-wireframe-persona" in theme
    assert "genai-access-wireframe-group" in theme
    assert "genai-access-wireframe-empty" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 251 Access parity" in docs
    assert "#335 (`ui/wireframes-240-256`)" in docs


def test_access_view_wireframe_helpers_stay_pure() -> None:
    source = Path("ui/access_view.py").read_text(encoding="utf-8")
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
