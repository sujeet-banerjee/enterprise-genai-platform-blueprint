"""Wireframe 250 Audit view tests (#334)."""

from __future__ import annotations

import ast
from pathlib import Path

from ui import audit_view

EVENT = {
    "event_id": "evt-1",
    "timestamp": 1_800_000.0,
    "event_type": "config",
    "action": "pipeline_rebuild",
    "outcome": "denied",
    "request_id": "req-1",
    "tenant": "tenant-a",
    "attribution": {"user": "alice"},
    "details": {
        "api_key": "sk-wireframe-secret",
        "authorization": "Bearer abcdefghijklmnop",
        "note": "policy check",
    },
}


def test_wireframe_labels_match_approved_mockup() -> None:
    assert audit_view.WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert audit_view.WIREFRAME_FILTERS_SECTION == "Filters"
    assert "request_id are applied server-side" in audit_view.WIREFRAME_FILTERS_CAPTION
    assert "#315" in audit_view.WIREFRAME_FILTERS_CAPTION
    assert audit_view.WIREFRAME_KPI_SECTION == "Summary KPIs"
    assert audit_view.WIREFRAME_EXPORT_SECTION == "Prominent metadata-only export"
    assert audit_view.WIREFRAME_EXPORT_CAPTION == (
        "Details stay redacted in the timeline; export contains correlation metadata only."
    )
    assert audit_view.WIREFRAME_TIMELINE_SECTION == (
        "Timeline with event badges and correlation columns"
    )
    assert audit_view.WIREFRAME_DETAIL_SECTION == (
        "Expanded event detail (redacted key-value + raw payload)"
    )
    assert audit_view.WIREFRAME_RAW_CAPTION == (
        "Raw JSON is escaped and redacted before display."
    )
    assert audit_view.WIREFRAME_EMPTY_STATE == (
        "No audit events returned for the current filters."
    )


def test_wireframe_filters_show_limit_event_type_and_request_id() -> None:
    html = audit_view.wireframe_filters_markdown(
        25, event_type="config", request_id="req-1"
    )
    assert "genai-audit-wireframe-filters" in html
    assert "Limit: 25" in html
    assert "event_type: config" in html
    assert "request_id: req-1" in html
    assert "#315" in html
    assert "all" not in html


def test_wireframe_export_is_metadata_only_and_never_embeds_rows() -> None:
    rows = audit_view.export_rows([EVENT])
    html = audit_view.wireframe_export_markdown(rows)
    assert "genai-audit-wireframe-export" in html
    assert "Rows: 1" in html
    assert "Contents: metadata only" in html
    assert audit_view.WIREFRAME_EXPORT_CAPTION in html
    assert "sk-wireframe-secret" not in html
    assert "policy check" not in html


def test_wireframe_detail_expands_first_event_and_redacts_values() -> None:
    html = audit_view.wireframe_detail_markdown([EVENT])
    assert audit_view.WIREFRAME_DETAIL_SECTION in html
    assert '<details class="genai-audit-detail" open>' in html
    assert audit_view.WIREFRAME_RAW_CAPTION in html
    assert "[REDACTED]" in html
    assert "sk-wireframe-secret" not in html
    assert "Bearer abcdefghijklmnop" not in html


def test_wireframe_detail_and_empty_state_are_safe_without_events() -> None:
    empty = audit_view.wireframe_empty_state_markdown()
    assert "genai-audit-wireframe-empty" in empty
    assert audit_view.WIREFRAME_EMPTY_STATE in empty
    assert audit_view.wireframe_detail_markdown([]) == empty


def test_wireframe_audit_view_models_bundle_sections() -> None:
    view = audit_view.audit_view_models(
        {"enabled": True, "count": 1, "total": 1, "events": [EVENT]},
        request_id="req-1",
        event_type="config",
    )
    wireframe = audit_view.wireframe_audit_view_models(
        [EVENT],
        view,
        limit=25,
        event_type="config",
        request_id="req-1",
    )
    assert set(wireframe) == {
        "filters_markdown",
        "export_markdown",
        "detail_markdown",
        "empty_state_markdown",
        "has_events",
    }
    assert wireframe["has_events"] is True
    assert "Limit: 25" in wireframe["filters_markdown"]
    assert "Rows: 1" in wireframe["export_markdown"]
    assert "genai-audit-wireframe-detail" in wireframe["detail_markdown"]
    rendered = "".join(
        value for value in wireframe.values() if isinstance(value, str)
    )
    assert "sk-wireframe-secret" not in rendered


def test_wireframe_audit_view_models_use_empty_state_without_rows() -> None:
    view = audit_view.audit_view_models({"enabled": True, "events": []})
    wireframe = audit_view.wireframe_audit_view_models(
        [], view, limit=10, event_type="", request_id="req-missing"
    )
    assert wireframe["has_events"] is False
    assert "Rows: 0" in wireframe["export_markdown"]
    assert audit_view.WIREFRAME_EMPTY_STATE in wireframe["detail_markdown"]
    assert audit_view.WIREFRAME_EMPTY_STATE in wireframe["empty_state_markdown"]


def test_audit_screen_wires_wireframe_250_contract() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    start = source.index("def screen_audit")
    end = source.index("\ndef ", start + 1)
    body = source[start:end]
    for token in (
        "AUDIT_WIREFRAME_MOCKUP_LABEL",
        "AUDIT_WIREFRAME_FILTERS_SECTION",
        "AUDIT_WIREFRAME_KPI_SECTION",
        "AUDIT_WIREFRAME_EXPORT_SECTION",
        "AUDIT_WIREFRAME_TIMELINE_SECTION",
        "AUDIT_WIREFRAME_DETAIL_SECTION",
        "wireframe_audit_view_models",
        'wireframe["filters_markdown"]',
        'wireframe["export_markdown"]',
        'wireframe["detail_markdown"]',
        'wireframe["empty_state_markdown"]',
        "audit_view_models(",
        'view["timeline_markdown"]',
        "audit_timeline_csv",
        "audit_timeline_json",
        "audit_export(",
        "audit_evidence(",
        "audit_request_id",
    ):
        assert token in body
    assert "st.json(events)" not in body
    assert "st.dataframe(" not in body
    assert source.index("AUDIT_WIREFRAME_FILTERS_SECTION", start) < source.index(
        "AUDIT_WIREFRAME_KPI_SECTION", start
    )
    assert source.index("AUDIT_WIREFRAME_KPI_SECTION", start) < source.index(
        "AUDIT_WIREFRAME_EXPORT_SECTION", start
    )
    assert source.index("AUDIT_WIREFRAME_EXPORT_SECTION", start) < source.index(
        "AUDIT_WIREFRAME_TIMELINE_SECTION", start
    )
    assert source.index("AUDIT_WIREFRAME_TIMELINE_SECTION", start) < source.index(
        "AUDIT_WIREFRAME_DETAIL_SECTION", start
    )


def test_theme_and_docs_index_wireframe_250() -> None:
    assert Path("docs/wireframes/250-audit-view.excalidraw").is_file()
    assert Path("docs/wireframes/250-audit-view.svg").is_file()
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert "genai-audit-wireframe-filters" in theme
    assert "genai-audit-wireframe-export" in theme
    assert "genai-audit-wireframe-detail" in theme
    assert "genai-audit-wireframe-empty" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 250 Audit parity" in docs
    assert "#315-safe request-id note" in docs
    assert "#334 (`ui/wireframes-240-256`)" in docs


def test_audit_view_wireframe_helpers_stay_pure() -> None:
    source = Path("ui/audit_view.py").read_text(encoding="utf-8")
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
