import ast
from pathlib import Path

from ui import trust_view

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "ui" / "app.py"
TRUST_VIEW = REPO / "ui" / "trust_view.py"
THEME = REPO / "ui" / "theme.py"
DOCS = REPO / "docs" / "ux-and-api.md"
PLAN = REPO / "docs" / "ui-enterprise-look-and-feel-plan.md"
WIRE_SVG = REPO / "docs" / "wireframes" / "256-trust-actions-progress.svg"


def test_wireframe_constants_match_approved_copy():
    assert trust_view.WIREFRAME_TITLE == "Trust banners, actions and progress"
    assert trust_view.WIREFRAME_TRUST_SECTION == "Consistent trust banners"
    assert trust_view.WIREFRAME_TRUST_ROWS == (
        ("DEMO", "Local fixtures only; no backend requests"),
        ("REDACTED", "Sensitive values are masked"),
        ("READ-ONLY", "YAML files are the source of truth"),
        ("SCOPED", "Results are limited to the resolved tenant"),
        ("ADMIN / DESTRUCTIVE", "Confirm before continuing"),
    )
    assert trust_view.WIREFRAME_ACTION_SECTION == "Action hierarchy"
    assert trust_view.WIREFRAME_ACTION_ROWS == (
        ("Run query", "primary"),
        ("Apply what-if & run", "admin"),
        ("Submit decision", "admin"),
        ("Cancel job", "destructive"),
    )
    assert trust_view.WIREFRAME_ACTION_HINT == (
        "Copy names the consequence; secondary actions stay quiet"
    )
    assert trust_view.WIREFRAME_PROGRESS_SECTION == "Loading and progress cues"
    assert trust_view.WIREFRAME_PROGRESS_ROWS == (
        ("Running query...", None),
        ("Running batch...  6 queries", None),
        ("Rebuilding pipeline...", None),
        ("Evaluating cases...  50%", 50),
    )
    assert trust_view.WIREFRAME_PROGRESS_HINT == (
        "Job status remains visible during refresh"
    )
    assert trust_view.WIREFRAME_FOOTNOTE == (
        "Illustrative wireframe - not a screenshot"
    )


def test_wireframe_row_helpers_preserve_order_and_hierarchy():
    assert [row["label"] for row in trust_view.wireframe_trust_rows()] == [
        "DEMO",
        "REDACTED",
        "READ-ONLY",
        "SCOPED",
        "ADMIN / DESTRUCTIVE",
    ]
    actions = trust_view.wireframe_action_rows()
    assert [action["label"] for action in actions] == [
        "Run query",
        "Apply what-if & run",
        "Submit decision",
        "Cancel job",
    ]
    assert [action["hierarchy"] for action in actions] == [
        "primary",
        "admin",
        "admin",
        "destructive",
    ]
    assert [action["type"] for action in actions] == [
        "primary",
        "secondary",
        "secondary",
        "secondary",
    ]
    progress = trust_view.wireframe_progress_rows()
    assert [row["text"] for row in progress] == [
        "Running query...",
        "Running batch...  6 queries",
        "Rebuilding pipeline...",
        "Evaluating cases...  50%",
    ]
    assert [row["percent"] for row in progress] == [None, None, None, 50]


def test_wireframe_summary_markdown_covers_all_sections():
    html = trust_view.wireframe_trust_summary_markdown()
    assert "genai-trust-wireframe-summary" in html
    assert trust_view.WIREFRAME_TITLE in html
    assert trust_view.WIREFRAME_TRUST_SECTION in html
    assert trust_view.WIREFRAME_ACTION_SECTION in html
    assert trust_view.WIREFRAME_PROGRESS_SECTION in html
    assert trust_view.WIREFRAME_ACTION_HINT in html
    assert trust_view.WIREFRAME_PROGRESS_HINT in html
    assert trust_view.WIREFRAME_FOOTNOTE in html
    for label in ("DEMO", "REDACTED", "READ-ONLY", "SCOPED", "ADMIN / DESTRUCTIVE"):
        assert label in html
    assert "Apply what-if &amp; run" in html
    assert "genai-action-primary" in html
    assert "genai-action-destructive" in html
    assert "Evaluating cases...  50%" in html


def test_wireframe_summary_stays_markup_safe():
    html = trust_view.wireframe_trust_summary_markdown()
    assert "<script>" not in html
    assert "&lt;" not in html
    assert "&amp;" in html


def test_theme_styles_the_trust_wireframe_summary():
    css = THEME.read_text(encoding="utf-8")
    for token in (
        ".genai-trust-wireframe-summary",
        ".genai-trust-wireframe-summary h4",
        ".genai-trust-wireframe-summary ul",
        ".genai-trust-wireframe-summary li",
    ):
        assert token in css


def test_app_renders_the_trust_wireframe_summary_in_appearance():
    source = APP.read_text(encoding="utf-8")
    assert "wireframe_trust_summary_markdown" in source
    assert source.count("wireframe_trust_summary_markdown()") == 1
    assert "st.markdown(wireframe_trust_summary_markdown(), unsafe_allow_html=True)" in source


def test_wireframe_assets_and_docs_index_are_committed():
    assert WIRE_SVG.exists()
    svg = WIRE_SVG.read_text(encoding="utf-8")
    for label in (
        "Consistent trust banners",
        "Action hierarchy",
        "Loading and progress cues",
        "Illustrative wireframe - not a screenshot",
    ):
        assert label in svg
    plan = PLAN.read_text(encoding="utf-8")
    assert "256-trust-actions-progress.svg" in plan
    docs = DOCS.read_text(encoding="utf-8")
    assert "Trust banners, actions and progress (#256)" in docs
    assert "approved wireframe 256" in docs


def test_trust_view_module_stays_pure_and_http_only():
    tree = ast.parse(TRUST_VIEW.read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    assert "streamlit" not in modules
    assert "requests" not in modules
    assert not any(module.startswith("app.") or module.startswith("core.") for module in modules)
