"""Wireframe 254 Feedback parity tests (#338)."""

from __future__ import annotations

import ast
from pathlib import Path

from ui import feedback_view
from ui.feedback import new_annotation

ANNOTATIONS = [
    new_annotation(
        "req-1042",
        query="What is our refund window?",
        reason="unsupported",
        note="Check policy v3",
        tenant="finance",
        user="a.nguyen",
        created_at="2026-11-25T10:00:00Z",
    ),
    new_annotation(
        "req-1039",
        query="What plan includes SSO?",
        reason="incorrect",
        note="Updated from docs",
        tenant="sales",
        user="m.chen",
        promoted=True,
        created_at="2026-11-24T10:00:00Z",
    ),
]


def test_wireframe_constants_match_approved_mockup() -> None:
    assert feedback_view.WIREFRAME_TITLE == "Feedback"
    assert feedback_view.WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert feedback_view.WIREFRAME_HINT == "HTTP-only console"
    assert feedback_view.WIREFRAME_PRIVACY_NOTE == (
        "Privacy & redaction - notes stay out of share links; exports are redacted"
    )
    assert feedback_view.WIREFRAME_KPI_SECTION == (
        "Total | Flagged | Promoted | Open flags"
    )
    assert feedback_view.WIREFRAME_REASON_SECTION == "Reason breakdown"
    assert feedback_view.WIREFRAME_TABLE_HEADERS == (
        "Request id | Reason | State | Query | Reviewer note | Tenant | User | Created"
    )
    assert feedback_view.WIREFRAME_ACTIONS == (
        "Export feedback (JSON)   Export feedback (CSV)   Review selected run   Open trace"
    )
    assert feedback_view.WIREFRAME_SELECTED_ACTIONS == (
        "Save changes   Promote to dataset   Remove flag"
    )
    assert feedback_view.WIREFRAME_RAW_CAPTION == (
        "annotations, filtered set, selected item, summary, server"
    )
    assert feedback_view.WIREFRAME_RAW_HINT == "secrets and note literals masked"
    assert feedback_view.WIREFRAME_FOOTNOTE == (
        "Illustrative wireframe - not a screenshot"
    )


def test_wireframe_kpis_match_svg_labels_and_values() -> None:
    rows = feedback_view.wireframe_feedback_kpis(ANNOTATIONS)
    assert [row["label"] for row in rows] == [
        "Total",
        "Flagged",
        "Promoted",
        "Open flags",
    ]
    assert [row["value"] for row in rows] == ["2", "2", "1", "1"]


def test_wireframe_reason_breakdown_is_compact_and_escaped() -> None:
    rows = feedback_view.reason_breakdown(ANNOTATIONS)
    html = feedback_view.wireframe_reason_markdown(rows)
    assert "Reason breakdown" in html
    assert "unsupported" in html
    assert "[#]" in html
    assert ">1</span>" in html
    assert "off-topic" not in html
    hostile = feedback_view.wireframe_reason_markdown(
        [{"label": "<img src=x>", "count": 1}]
    )
    assert "&lt;img src=x&gt;" in hostile
    assert "<img src=x>" not in hostile
    assert "No reasons recorded." in feedback_view.wireframe_reason_markdown([])


def test_wireframe_table_keeps_headers_and_escapes_values() -> None:
    html = feedback_view.wireframe_table_markdown(
        feedback_view.feedback_rows(
            [new_annotation("req-1", query="<script>alert(1)</script>")]
        )
    )
    assert "genai-feedback-wireframe-table" in html
    for header in feedback_view.WIREFRAME_TABLE_HEADERS.split(" | "):
        assert header in html
    assert "&lt;script&gt;" in html
    assert "<script>" not in html
    empty = feedback_view.wireframe_table_markdown([])
    assert "No flagged runs match the current filters." in empty


def test_wireframe_view_models_bundle_caption_actions_and_redact_raw() -> None:
    annotations = [
        *ANNOTATIONS,
        new_annotation("req-1043", note="token sk-wireframe-secret"),
    ]
    base = feedback_view.feedback_view_models(annotations, selected="req-1042")
    view = feedback_view.wireframe_feedback_view_models(annotations, view=base)
    assert view["mockup"] == "Illustrative mock-up"
    assert view["hint"] == "HTTP-only console"
    assert view["privacy_note"] == feedback_view.WIREFRAME_PRIVACY_NOTE
    assert "Privacy &amp; redaction" in view["privacy_markdown"]
    assert view["kpi_caption"] == feedback_view.WIREFRAME_KPI_SECTION
    assert view["table_headers"] == feedback_view.WIREFRAME_TABLE_HEADERS
    assert view["actions_caption"] == feedback_view.WIREFRAME_ACTIONS
    assert view["selected_actions_caption"] == feedback_view.WIREFRAME_SELECTED_ACTIONS
    assert view["raw_caption"] == feedback_view.WIREFRAME_RAW_CAPTION
    assert view["raw_hint"] == feedback_view.WIREFRAME_RAW_HINT
    assert view["footnote"] == feedback_view.WIREFRAME_FOOTNOTE
    assert view["has_rows"] is True
    assert "sk-wireframe-secret" not in str(view["raw"])
    assert "genai-feedback-wireframe-table" in view["table_markdown"]


def test_wireframe_view_models_handle_empty_local_state() -> None:
    view = feedback_view.wireframe_feedback_view_models()
    assert view["has_rows"] is False
    assert view["empty_state"] == feedback_view.WIREFRAME_EMPTY_STATE
    assert "No reasons recorded." in view["reasons_markdown"]
    empty = feedback_view.wireframe_feedback_empty_state_markdown()
    assert feedback_view.WIREFRAME_EMPTY_STATE in empty
    assert "genai-feedback-wireframe-empty" in empty


def test_feedback_screen_wires_wireframe_254_contract() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    start = source.index("def screen_feedback")
    end = source.index("\ndef screen_settings", start)
    body = source[start:end]
    for token in (
        "FEEDBACK_WIREFRAME_TITLE",
        "FEEDBACK_WIREFRAME_MOCKUP_LABEL",
        "FEEDBACK_WIREFRAME_HINT",
        "wireframe_feedback_view_models(",
        "feedback_view_models(",
        'view["privacy_markdown"]',
        'view["kpis_markdown"]',
        'view["reasons_markdown"]',
        'view["table_markdown"]',
        '"feedback-wireframe-table"',
        "wireframe_feedback_empty_state_markdown()",
        'view["actions_caption"]',
        'view["selected_actions_caption"]',
        "view['raw_caption']",
        "with st.expander(FEEDBACK_RAW_EXPANDER_LABEL, expanded=False)",
        'st.json(view["raw"])',
        "FEEDBACK_WIREFRAME_FOOTNOTE",
    ):
        assert token in body
    assert "st.dataframe(annotation_rows" not in body
    assert 'st.json(annotations)' not in body
    for earlier, later in (
        ("FEEDBACK_WIREFRAME_MOCKUP_LABEL", "wireframe_feedback_view_models("),
        ('view["kpis_markdown"]', 'view["reasons_markdown"]'),
        ('view["reasons_markdown"]', '"feedback-wireframe-table"'),
        ('view["actions_caption"]', 'view["selected_actions_caption"]'),
        ('view["selected_actions_caption"]', "view['raw_caption']"),
        ("view['raw_caption']", "with st.expander(FEEDBACK_RAW_EXPANDER_LABEL"),
        ("with st.expander(FEEDBACK_RAW_EXPANDER_LABEL", "FEEDBACK_WIREFRAME_FOOTNOTE"),
    ):
        assert body.index(earlier) < body.index(later)


def test_theme_and_docs_index_wireframe_254() -> None:
    assert Path("docs/wireframes/254-feedback-view.excalidraw").is_file()
    assert Path("docs/wireframes/254-feedback-view.svg").is_file()
    plan = Path("docs/ui-enterprise-look-and-feel-plan.md").read_text(
        encoding="utf-8"
    )
    assert "254-feedback-view.svg" in plan
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert "genai-feedback-wireframe-reasons" in theme
    assert "genai-feedback-wireframe-table" in theme
    assert "genai-feedback-wireframe-empty" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 254 Feedback parity" in docs
    assert "#338 (`ui/wireframes-240-256`)" in docs


def test_feedback_view_wireframe_helpers_stay_pure() -> None:
    source = Path("ui/feedback_view.py").read_text(encoding="utf-8")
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
        assert module != "requests"
