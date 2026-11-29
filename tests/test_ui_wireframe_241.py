import ast
from pathlib import Path

from ui import design_system


def test_wireframe_241_labels_are_tracked():
    svg = Path("docs/wireframes/241-design-system-primitives.svg").read_text(encoding="utf-8")
    labels = [
        design_system.GALLERY_TITLE,
        "Status badges",
        "KPI strip",
        "Key-value panel",
        "Section card + actions",
        "Detail drawer",
        "Structured alert",
        "Formatters",
    ]
    for label in labels:
        assert label in svg


def test_badge_gallery_matches_wireframe_statuses():
    html = design_system.badge_gallery_markdown()
    for status in design_system.BADGE_STATUSES:
        assert status in html
    assert html.count('<span class="genai-chip') == len(design_system.BADGE_STATUSES)
    for tone in ("success", "warning", "danger", "neutral"):
        assert f"genai-chip-{tone}" in html


def test_kpi_gallery_matches_wireframe_values():
    html = design_system.kpi_gallery_markdown()
    for value in ("1,284", "184 ms", "$12.4300", "3"):
        assert value in html
    for label in ("Requests", "p95 latency", "Spend today", "Failures"):
        assert label in html


def test_key_value_gallery_redacts_secrets_and_keeps_wireframe_keys():
    html = design_system.key_value_gallery_markdown()
    for key in ("request_id", "failure_type", "failure_tags", "api_key", "latency_ms"):
        assert key in html
    assert "req-8f2c91" in html
    assert "not_ready" in html
    assert "startup, config" in html
    assert "[REDACTED]" in html
    assert "sk-not-real" not in html


def test_section_gallery_renders_actions_as_buttons():
    html = design_system.section_gallery_markdown()
    assert "Governance snapshot" in html
    assert "Cost, denials and latency in one surface." in html
    assert '<span class="genai-action">Open trace</span>' in html
    assert '<span class="genai-action">View policy</span>' in html


def test_drawer_gallery_matches_retrieval_summary():
    html = design_system.drawer_gallery_markdown()
    assert "Retrieval summary" in html
    assert "documents" in html
    assert "top_k" in html
    assert "6" in html
    assert "5" in html
    assert "Raw payload (redacted)" in html
    assert "sk-not-real" not in html


def test_alert_gallery_matches_not_ready_state():
    html = design_system.alert_gallery_markdown()
    assert "genai-alert-warning" in html
    assert "Service not ready" in html
    assert "The pipeline is still starting. Retry in a moment." in html
    assert "not_ready" in html
    assert "startup" in html
    assert "req-8f2c91" in html
    assert "Check /ready, then retry the request." in html


def test_formatter_gallery_matches_wireframe_examples():
    html = design_system.formatter_gallery_markdown()
    for raw, rendered in design_system.FORMATTER_EXAMPLES:
        assert raw in html
        assert rendered in html
    assert "$0.0123" in html
    assert "12,345" in html
    assert "Yes" in html


def test_gallery_renders_all_sections_and_stays_redacted():
    gallery = design_system.design_system_gallery()
    assert [item["title"] for item in gallery["sections"]] == [
        "Status badges",
        "KPI strip",
        "Key-value panel",
        "Section card + actions",
        "Detail drawer",
        "Structured alert",
        "Formatters",
    ]
    html = design_system.design_system_markdown()
    assert "genai-design-system" in html
    assert design_system.GALLERY_TITLE in html
    assert design_system.GALLERY_CAPTION in html
    assert "sk-not-real" not in html


def test_app_wires_gallery_into_settings_without_new_navigation():
    app = Path("ui/app.py").read_text(encoding="utf-8")
    assert "from ui.design_system import design_system_markdown" in app
    start = app.index("def screen_settings")
    end = app.index("\nSCREENS", start)
    body = app[start:end]
    assert 'with st.expander("Design system (component library)", expanded=False):' in body
    assert "design_system_markdown()" in body
    nav = Path("ui/navigation.py").read_text(encoding="utf-8")
    assert "Design system" not in nav


def test_theme_and_purity_guards_hold():
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    for token in (
        "genai-design-system",
        "genai-design-system-section",
        "genai-badge-row",
    ):
        assert token in theme
    source = Path("ui/design_system.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports = [
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    ]
    assert all(name in {"html", "typing"} or name.startswith("ui.") for name in imports)
    assert "import " + "core" not in source
    assert "from " + "core" not in source
    assert "app" + ".pipeline" not in source
