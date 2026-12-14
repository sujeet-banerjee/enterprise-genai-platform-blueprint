"""Wireframe 249 Approvals view tests (#333)."""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path

from ui import approval_view

CREATED = datetime(2026, 11, 24, 9, 12, tzinfo=timezone.utc).timestamp()
NOW = CREATED + 6 * 3600 + 12 * 60

RECORD = {
    "request_id": "apr-2f91",
    "status": "pending",
    "action": "pipeline_rebuild",
    "requester": "alice",
    "tenant": "tenant-a",
    "reason": "Replace active model for canary evaluation",
    "created_at": CREATED,
    "context": {
        "request_id": "apr-2f91",
        "trace_id": "trace-7c2a",
        "requester": "alice",
        "api_key": "sk-should-not-leak",
    },
    "policy": {
        "policy_id": "p-hitl-01",
        "bundle": "production",
        "action": "pipeline_rebuild",
        "require_approval": True,
        "audit_request_id": "aud-18",
        "run_id": "run-42",
    },
}


def test_wireframe_labels_match_approved_mockup() -> None:
    assert approval_view.WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert approval_view.WIREFRAME_SUMMARY_SECTION == "Request summary header"
    assert (
        approval_view.WIREFRAME_PANELS_SECTION
        == "Structured context and policy panels (no JSON dump)"
    )
    assert approval_view.WIREFRAME_EVIDENCE_SECTION == "Evidence and correlation chips"
    assert approval_view.WIREFRAME_EVIDENCE_CAPTION.startswith("Chips deep-link")
    assert approval_view.WIREFRAME_DECISIONS_SECTION == "Decision history"
    assert approval_view.WIREFRAME_DECISION_CAPTION.format(index=1, status="pending") == (
        "Decision 1: pending - structured metadata rows with per-entry disclosure"
    )
    assert approval_view.WIREFRAME_RAW_LABEL == "Raw payload (redacted) expander"
    assert approval_view.WIREFRAME_CONFIRM_SECTION == (
        "Explicit approve / reject confirmation"
    )
    assert approval_view.WIREFRAME_CONFIRM_LABEL == (
        "[x] I confirm this decision is recorded in the audit trail"
    )
    assert approval_view.WIREFRAME_EMPTY_STATE == "No approval request selected."


def test_wireframe_summary_header_shows_ids_created_age_and_reason() -> None:
    html = approval_view.wireframe_summary_markdown(RECORD, now=NOW)
    assert "Request summary header" in html
    assert (
        "Request ID  apr-2f91 | Created  2026-11-24 09:12 UTC | Age  6h 12m" in html
    )
    assert "Reason  Replace active model for canary evaluation" in html
    assert "Status" in html
    assert "pipeline_rebuild" in html


def test_wireframe_panels_render_scalar_key_values_and_redact_secrets() -> None:
    html = approval_view.wireframe_panels_markdown(RECORD)
    for label in (
        "request_id",
        "trace_id",
        "requester",
        "api_key",
        "policy_id",
        "bundle",
        "action",
        "require_approval",
    ):
        assert label in html
    assert "p-hitl-01" in html
    assert ">true<" in html
    assert "sk-should-not-leak" not in html
    assert "[REDACTED]" in html


def test_wireframe_evidence_chips_deep_link_only_safe_ids() -> None:
    html = approval_view.wireframe_evidence_markdown(RECORD)
    assert "request_id: apr-2f91" in html
    assert "trace_id: trace-7c2a" in html
    assert "audit_request: aud-18" in html
    assert "run_id: run-42" in html
    assert "screen=Traces" in html
    assert "screen=Audit" in html
    assert html.index("trace_id: trace-7c2a") < html.index("copy only")
    assert approval_view.WIREFRAME_EVIDENCE_CAPTION in Path("ui/approval_view.py").read_text(
        encoding="utf-8"
    )


def test_wireframe_decision_history_uses_structured_scalar_fields() -> None:
    html = approval_view.wireframe_decision_markdown(
        {
            "status": "pending",
            "decided_at": None,
            "decided_by": None,
            "decision_note": None,
        }
    )
    assert "Decision 1: pending - structured metadata rows with per-entry disclosure" in html
    assert "decided_at" in html
    assert "decided_by" in html
    assert "note" in html
    assert "<run>" not in html


def test_wireframe_confirmation_shows_choices_and_audit_note() -> None:
    html = approval_view.wireframe_confirmation_markdown(RECORD, "approved", "alice", "looks ok")
    assert "Explicit approve / reject confirmation" in html
    assert ">approved<" in html
    assert ">rejected<" in html
    assert approval_view.WIREFRAME_CONFIRM_LABEL in html
    assert "looks ok" in html


def test_wireframe_approval_view_models_bundles_redacted_sections() -> None:
    view = approval_view.wireframe_approval_view_models(RECORD)
    assert set(view) == {"summary", "panels", "evidence", "decisions"}
    assert all("genai-approval-wireframe" in value for value in view.values())
    assert "sk-should-not-leak" not in "".join(view.values())


def test_wireframe_empty_state_is_safe() -> None:
    assert approval_view.WIREFRAME_EMPTY_STATE in approval_view.wireframe_empty_state_markdown()


def test_approvals_screen_wires_wireframe_249_contract() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    start = source.index("def screen_approvals")
    end = source.index("\ndef ", start + 1)
    body = source[start:end]
    for token in (
        "APPROVAL_WIREFRAME_MOCKUP_LABEL",
        "APPROVAL_WIREFRAME_SUMMARY_SECTION",
        "wireframe_approval_view_models",
        "APPROVAL_WIREFRAME_PANELS_SECTION",
        "APPROVAL_WIREFRAME_EVIDENCE_SECTION",
        "APPROVAL_WIREFRAME_EVIDENCE_CAPTION",
        "APPROVAL_WIREFRAME_DECISIONS_SECTION",
        "APPROVAL_WIREFRAME_RAW_LABEL",
        "APPROVAL_WIREFRAME_CONFIRM_SECTION",
        "wireframe_confirmation_markdown",
        "wireframe_approval_empty_state_markdown",
        "approval_detail_view(",
        "decision_confirmation_markdown(",
        'st.json(detail_view["raw"])',
    ):
        assert token in body
    assert source.index("APPROVAL_WIREFRAME_SUMMARY_SECTION", start) < source.index(
        "APPROVAL_WIREFRAME_PANELS_SECTION", start
    )
    assert source.index("APPROVAL_WIREFRAME_EVIDENCE_SECTION", start) < source.index(
        "APPROVAL_WIREFRAME_DECISIONS_SECTION", start
    )


def test_theme_and_docs_index_wireframe_249() -> None:
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert "genai-approval-wireframe-meta" in theme
    assert "genai-approval-choice-chips" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 249 `Illustrative mock-up` caption" in docs
    assert "#333 (`ui/wireframes-240-256`)" in docs


def test_approval_view_wireframe_helpers_stay_pure() -> None:
    source = Path("ui/approval_view.py").read_text(encoding="utf-8")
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
