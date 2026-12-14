import ast
from pathlib import Path

import pytest

from ui.navigation import NAV_GROUPS, SCREEN_CAPABILITIES
from ui.shell import (
    PALETTE_HELP_LABEL,
    PRODUCT_NAME,
    SIDEBAR_MARK,
    SIDEBAR_PRODUCT,
    WIREFRAME_KPI_LABELS,
    WIREFRAME_NAV_LABELS,
    header_markdown,
    header_view,
    shell_kpi_strip_markdown,
    shell_kpis,
    sidebar_brand_markdown,
)
from ui.theme import styles

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "ui" / "app.py"


def _health(ok=True):
    return {"ok": ok, "status_code": 200 if ok else 0, "data": {"status": "ok" if ok else "down"}}


def _ready(ok=True):
    data = {
        "status": "ready" if ok else "not_ready",
        "config_revision": "12" if ok else None,
        "components": {"model": "gpt-x"} if ok else {},
    }
    return {"ok": ok, "status_code": 200 if ok else 503, "data": data}


def _access():
    return {"ok": True, "enabled": True, "role": "admin", "tenant": {"id": "acme", "workspace": "prod"}}


def test_wireframe_240_constants_match_svg_language():
    assert SIDEBAR_MARK == "GENAI"
    assert SIDEBAR_PRODUCT == "Platform Console"
    assert PALETTE_HELP_LABEL == "Palette / Help / Appearance"
    assert WIREFRAME_KPI_LABELS == ("API", "Config revision", "Tenant", "Model")
    assert WIREFRAME_NAV_LABELS == ("Start here", "Experiment", "Governance & security", "Operate")


def test_navigation_groups_match_wireframe_order_and_cover_screens():
    assert tuple(group.label for group in NAV_GROUPS[:4]) == WIREFRAME_NAV_LABELS
    assert NAV_GROUPS[0].screens == ("Overview / Health",)
    assert NAV_GROUPS[1].screens == ("Query Studio", "Compare (what-if)", "Evaluation")
    assert NAV_GROUPS[3].screens == ("Traces", "Audit", "Admin")
    shown = [screen for group in NAV_GROUPS for screen in group.screens]
    assert sorted(shown) == sorted(SCREEN_CAPABILITIES)
    assert len(shown) == len(set(shown))


def test_header_markdown_uses_role_chip_and_health_dot():
    view = header_view("Overview / Health", _access(), _health(), _ready(), "prod", False)
    html = header_markdown(view)
    assert PRODUCT_NAME in html
    assert "Overview / Health" in html
    assert "role: " in html
    assert "acme / prod" in html
    assert "genai-health-dot genai-dot-success" in html
    assert "ready" in html
    assert "<img" not in html


@pytest.mark.parametrize("role", ["admin", "viewer", "<img src=x onerror=alert(1)>"])
def test_header_markdown_escapes_role_values(role):
    access = {"ok": True, "enabled": True, "role": role, "tenant": {"id": "acme"}}
    html = header_markdown(header_view("Traces", access, _health(), _ready(), "local", False))
    assert "role: " in html
    assert "<img" not in html
    assert "onerror=" not in html


def test_sidebar_brand_matches_wireframe():
    html = sidebar_brand_markdown()
    assert SIDEBAR_MARK in html
    assert SIDEBAR_PRODUCT in html
    assert PRODUCT_NAME in html
    assert "genai-sidebar-titles" in html
    assert "genai-sidebar-caption" in html
    assert "<img" not in html


def test_shell_kpis_use_live_status_values():
    rows = shell_kpis(_health(), _ready(), _access())
    assert [row["label"] for row in rows] == list(WIREFRAME_KPI_LABELS)
    assert rows[0]["value"] == "ready"
    assert rows[0]["status"]["tone"] == "success"
    assert rows[1]["value"] == "12"
    assert rows[2]["value"] == "acme"
    assert rows[3]["value"] == "gpt-x"


def test_shell_kpis_degrade_without_backend():
    rows = shell_kpis(_health(False), _ready(False), {"ok": False})
    assert rows[0]["value"] == "offline"
    assert rows[0]["status"]["tone"] == "danger"
    assert rows[1]["value"] == "-"
    assert rows[2]["value"] == "default"
    assert rows[3]["value"] == "-"


def test_shell_kpi_markdown_uses_standard_strip():
    html = shell_kpi_strip_markdown(shell_kpis(_health(), _ready(), _access()))
    assert html.startswith('<div class="genai-kpi-strip">')
    for label in WIREFRAME_KPI_LABELS:
        assert label in html
    assert "gpt-x" in html
    assert "12" in html


def test_theme_has_shell_sidebar_styles():
    css = styles("Light", "Comfortable")
    assert ".genai-app-header" in css
    assert ".genai-sidebar-titles" in css
    assert ".genai-sidebar-caption" in css
    assert ".genai-kpi-strip" in css
    assert "--genai-accent" in css


def test_app_wires_wireframe_shell():
    source = APP.read_text(encoding="utf-8")
    assert "page_title=PAGE_TITLE" in source
    assert "header_markdown(" in source
    assert "_render_kpi_strip(shell_kpis(" in source
    assert "st.sidebar.caption(PALETTE_HELP_LABEL)" in source
    assert "sidebar_brand_markdown()" in source
    assert "st.header(" not in source
    assert "st.sidebar.title(" not in source


def test_ui_modules_stay_http_only():
    forbidden = {"app", "core"}
    for path in (REPO / "ui").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in forbidden:
                raise AssertionError(f"{path.name} imports {node.module}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in forbidden:
                        raise AssertionError(f"{path.name} imports {alias.name}")
