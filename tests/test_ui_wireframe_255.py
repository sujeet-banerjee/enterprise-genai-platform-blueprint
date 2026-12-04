"""Wireframe 255 responsive/density parity tests (#339)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from ui import responsive, theme

WIREFRAME_ROWS = [
    {
        "request_id": "req-1042",
        "state": "pending",
        "owner": "a.nguyen",
        "sla": "12m",
        "actions": "Review Open",
    },
    {
        "request_id": "req-1039",
        "state": "done",
        "owner": "m.chen",
        "sla": "-",
        "actions": "Inspect",
    },
]


def test_wireframe_constants_match_approved_svg() -> None:
    assert responsive.WIREFRAME_TITLE == "Responsive density parity"
    assert responsive.WIREFRAME_BANNER == (
        "Automatic table -> card degradation; every column and action remains available"
    )
    assert responsive.WIREFRAME_DESKTOP_TITLE == "Desktop 1280 px"
    assert responsive.WIREFRAME_MOBILE_TITLE == "Mobile 375 px / tablet 768 px"
    assert responsive.WIREFRAME_DESKTOP_HEADERS == (
        "Request | State | Owner | SLA | Actions"
    )
    assert responsive.WIREFRAME_DESKTOP_HINT == (
        "Table shown with contained horizontal scrolling"
    )
    assert responsive.WIREFRAME_MOBILE_HINT == (
        "One-column cards; no page-level horizontal scroll"
    )
    assert responsive.WIREFRAME_DENSITY_SECTION == "Compact operational density"
    assert responsive.WIREFRAME_DENSITY_SCREENS == "Approvals | Audit | Traces | Admin"
    assert responsive.WIREFRAME_DENSITY_HINT == (
        "Tighter card padding and margins; labels, values, filters and action "
        "buttons stay visible"
    )
    assert responsive.WIREFRAME_FOOTNOTE == (
        "Illustrative wireframe - not a screenshot"
    )


def test_wireframe_summary_markdown_surfaces_every_contract_note() -> None:
    html = responsive.wireframe_summary_markdown()
    assert "genai-responsive-wireframe-summary" in html
    for text in (
        "Responsive density parity",
        "Automatic table -&gt; card degradation; every column and action remains available",
        "Compact operational density",
        "Approvals | Audit | Traces | Admin",
        "Desktop 1280 px",
        "Mobile 375 px / tablet 768 px",
        "Table shown with contained horizontal scrolling",
        "One-column cards; no page-level horizontal scroll",
        "Illustrative wireframe - not a screenshot",
    ):
        assert text in html
    assert "<script>" not in html


def test_wireframe_table_degrades_to_cards_without_losing_actions() -> None:
    view = responsive.responsive_table_view(
        WIREFRAME_ROWS,
        columns=["request_id", "state", "owner", "sla", "actions"],
        title_columns=["request_id"],
    )
    assert view["columns"] == ["request_id", "state", "owner", "sla", "actions"]
    assert [card["title"] for card in view["cards"]] == ["req-1042", "req-1039"]
    for card, row in zip(view["cards"], WIREFRAME_ROWS):
        assert [field["label"] for field in card["fields"]] == view["columns"]
        assert [field["value"] for field in card["fields"]] == [
            row["request_id"],
            row["state"],
            row["owner"],
            row["sla"],
            row["actions"],
        ]
    html = responsive.responsive_table_markdown(
        WIREFRAME_ROWS,
        columns=["request_id", "state", "owner", "sla", "actions"],
        title_columns=["request_id"],
        class_name="responsive-wireframe",
        screen="audit",
    )
    assert "genai-responsive-table__table" in html
    assert "genai-responsive-table__cards" in html
    assert "genai-density-audit" in html
    assert "<h4>req-1042</h4>" in html
    assert "<dt>actions</dt><dd>Review Open</dd>" in html


def test_compact_density_stays_scoped_to_operational_screens() -> None:
    for screen in ("Approvals", "Audit", "Traces", "Admin"):
        assert responsive.compact_screen_class(screen) == f"genai-density-{screen.lower()}"
    for screen in ("Overview / Health", "Feedback", "Settings (read-only)", "", None):
        assert responsive.compact_screen_class(screen) == ""


def test_breakpoints_match_the_wireframe_viewports() -> None:
    assert theme.breakpoint_for_width(375) == "compact"
    assert theme.breakpoint_for_width(768) == "tablet"
    assert theme.breakpoint_for_width(1280) == "desktop"
    css = theme.styles("Light", "Compact")
    assert "@media (max-width: 1023px)" in css
    assert "@media (max-width: 640px)" in css
    assert ".genai-responsive-table__table { display: none; }" in css
    assert ".genai-responsive-table__cards { display: grid; }" in css
    assert ".genai-responsive-table__cards { grid-template-columns: 1fr; }" in css
    assert ".genai-responsive-wireframe-summary" in css
    for screen in responsive.OPERATIONAL_SCREENS:
        assert f".genai-density-{screen} .genai-card" in css


def test_appearance_panel_wires_wireframe_255_summary() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    assert (
        "from ui.responsive import responsive_table_markdown, "
        "wireframe_summary_markdown" in source
    )
    start = source.index("def _render_appearance_sidebar")
    end = source.index("\ndef _journey_completed", start)
    body = source[start:end]
    assert 'st.selectbox(\n            "Density"' in body
    assert 'st.radio(\n            "Tables"' in body
    assert "wireframe_summary_markdown()" in body
    assert body.index('st.radio(\n            "Tables"') < body.index(
        "wireframe_summary_markdown()"
    )


def test_wireframe_255_assets_and_docs_are_indexed() -> None:
    svg_path = Path("docs/wireframes/255-responsive-density-parity.svg")
    source_path = Path("docs/wireframes/255-responsive-density-parity.excalidraw")
    assert source_path.is_file()
    assert json.loads(source_path.read_text(encoding="utf-8"))["type"] == "excalidraw"
    svg = svg_path.read_text(encoding="utf-8")
    assert 'viewBox="0 0 1184 744"' in svg
    for text in (
        "Responsive density parity",
        "Automatic table -&gt; card degradation",
        "Desktop 1280 px",
        "Mobile 375 px / tablet 768 px",
        "Compact operational density",
        "Illustrative wireframe - not a screenshot",
    ):
        assert text in svg
    plan = Path("docs/ui-enterprise-look-and-feel-plan.md").read_text(
        encoding="utf-8"
    )
    assert "255-responsive-density-parity.svg" in plan
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "approved wireframe 255 Responsive density parity" in docs
    assert "#339 (`ui/wireframes-240-256`)" in docs


def test_responsive_wireframe_helpers_stay_pure() -> None:
    source = Path("ui/responsive.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".")[0])
    assert not ({"streamlit", "app", "core", "requests"} & modules)
    assert "ui" in modules
