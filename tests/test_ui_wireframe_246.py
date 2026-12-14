"""Wireframe 246 Guardrails parity tests (#330)."""

from __future__ import annotations

from pathlib import Path

from ui import guardrails

INTROSPECTION = {
    "enabled": True,
    "profile": "standard",
    "providers": ["injection", "deny_list", "pii"],
    "input": [
        {
            "provider": "injection",
            "type": "guardrail",
            "stage": "input",
            "options": {"sensitivity": "medium", "api_key": "sk-secret"},
        },
        {"provider": "pii", "type": "guardrail", "stage": "input", "options": {}},
    ],
    "output": [
        {
            "provider": "deny_list",
            "type": "guardrail",
            "stage": "output",
            "options": {"mask": "[REDACTED-POLICY]"},
        }
    ],
}
METRICS = {
    "guardrails": {
        "total_decisions": 5,
        "total_blocks": 1,
        "by_decision": {"allow": 3, "redact": 1, "block": 1},
        "by_guardrail": {
            "injection": {"allow": 2, "redact": 1, "block": 1},
            "pii": {"allow": 1, "redact": 0, "block": 0},
        },
    }
}
DECISIONS = [
    {
        "guardrail": "injection",
        "stage": "input",
        "decision": "block",
        "allowed": False,
        "reason": "instruction override",
        "labels": ["injection:instruction_override"],
        "api_key": "sk-should-not-leak",
    },
    {
        "guardrail": "pii",
        "stage": "output",
        "decision": "redact",
        "allowed": True,
        "reason": "email detected",
        "labels": ["pii:email"],
    },
]


def test_wireframe_constants_match_approved_svg() -> None:
    assert guardrails.WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert guardrails.WIREFRAME_CHAIN_SECTION == "Resolved chains"
    assert guardrails.WIREFRAME_HIT_RATE_SECTION == "Hit rate (this process)"
    assert guardrails.WIREFRAME_DECISIONS_SECTION == "Decision history"
    assert guardrails.WIREFRAME_CHAIN_CAPTION.startswith("Ordered left to right")
    assert "→" in guardrails.WIREFRAME_CHAIN_FOOTNOTE
    assert "cache hits excluded" in guardrails.WIREFRAME_HIT_RATE_LEGEND
    assert "GET /v1/guardrails/decisions" in guardrails.WIREFRAME_EMPTY_STATE
    assert "Server history comes from GET /v1/guardrails/decisions" in (
        guardrails.WIREFRAME_DECISIONS_FOOTNOTE
    )


def test_wireframe_chain_cards_match_wireframe_order_and_redaction() -> None:
    views = guardrails.wireframe_guardrail_view_models(INTROSPECTION, METRICS, DECISIONS)
    html = guardrails.chain_cards_markdown(views["chain"])
    assert [card["edge"] for card in views["chain"]] == ["input", "output"]
    assert [card["count"] for card in views["chain"]] == [2, 1]
    assert "Input chain" in html and "Output chain" in html
    assert "2 step(s)" in html and "1 step(s)" in html
    assert "genai-guardrail-arrow" in html
    assert "sk-secret" not in html


def test_wireframe_hit_rate_rows_report_singular_and_plural_totals() -> None:
    one = guardrails.wireframe_hit_rate_rows(
        {"guardrails": {"by_guardrail": {"pii": {"allow": 1, "redact": 0, "block": 0}}}}
    )
    many = guardrails.wireframe_hit_rate_rows(METRICS)
    assert one[0]["display"] == "1 decision"
    assert [row["display"] for row in many] == ["4 decisions", "1 decision"]


def test_wireframe_hit_rate_markdown_renders_rows_and_escapes_labels() -> None:
    rows = guardrails.wireframe_hit_rate_rows(
        {
            "guardrails": {
                "by_guardrail": {"<b>pii</b>": {"allow": 1, "redact": 1, "block": 2}}
            }
        }
    )
    html = guardrails.wireframe_hit_rate_markdown(rows)
    assert "genai-guardrail-chart" in html
    assert "4 decisions" in html
    assert "&lt;b&gt;pii&lt;/b&gt;" in html
    assert "<b>pii</b>" not in html
    assert guardrails.wireframe_hit_rate_markdown([]).startswith('<div class="genai-muted">')


def test_wireframe_empty_state_is_safe_and_names_server_endpoint() -> None:
    html = guardrails.wireframe_empty_state_markdown()
    assert "No guardrail decisions match these filters" in html
    assert "GET /v1/guardrails/decisions" in html
    assert "#313" not in html
    assert "<script>" not in html
    assert "sk-" not in html


def test_wireframe_view_models_combine_sections_and_mark_empty_history() -> None:
    populated = guardrails.wireframe_guardrail_view_models(INTROSPECTION, METRICS, DECISIONS)
    assert set(populated) == {
        "kpis",
        "chain",
        "hit_rate",
        "hit_rate_rows",
        "decisions",
        "errors",
        "decisions_empty",
        "empty",
    }
    assert populated["decisions_empty"] is False
    assert populated["empty"] is False
    assert [row["guardrail"] for row in populated["decisions"]] == ["injection", "pii"]
    empty = guardrails.wireframe_guardrail_view_models(INTROSPECTION, METRICS, [])
    assert empty["decisions_empty"] is True
    assert empty["decisions"] == []
    assert guardrails.wireframe_guardrail_view_models({}, {}, [])["empty"] is True


def test_wireframe_decision_history_keeps_redacted_raw_disclosure() -> None:
    rows = guardrails.decision_rows(DECISIONS)
    html = guardrails.decision_history_markdown(rows)
    assert "genai-decision-table" in html
    assert "<summary>Raw</summary>" in html
    assert "instruction override" in html
    assert "sk-should-not-leak" not in html


def test_app_wires_guardrails_wireframe_sections_in_order() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    assert "st.caption(GUARDRAILS_MOCKUP_LABEL)" in source
    assert "st.subheader(GUARDRAILS_CHAIN_SECTION)" in source
    assert "st.caption(GUARDRAILS_CHAIN_CAPTION)" in source
    assert "st.caption(GUARDRAILS_CHAIN_FOOTNOTE)" in source
    assert "st.subheader(GUARDRAILS_HIT_RATE_SECTION)" in source
    assert "st.caption(GUARDRAILS_HIT_RATE_LEGEND)" in source
    assert "st.subheader(GUARDRAILS_DECISIONS_SECTION)" in source
    assert "st.caption(GUARDRAILS_DECISIONS_FOOTNOTE)" in source
    assert (
        source.index("st.subheader(GUARDRAILS_CHAIN_SECTION)")
        < source.index("st.subheader(GUARDRAILS_HIT_RATE_SECTION)")
        < source.index("st.subheader(GUARDRAILS_DECISIONS_SECTION)")
    )


def test_app_preserves_guardrails_probe_and_structural_tokens() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    assert "wireframe_guardrail_view_models" in source
    assert "chain_cards_markdown" in source
    assert "decision_history_markdown" in source
    assert "wireframe_hit_rate_markdown" in source
    assert "api.guardrails()" in source
    assert "Run to inspect decisions" in source
    assert 'st.session_state.last_guardrail_at =' in source
    assert 'with st.expander("Inspect decisions for a query", expanded=False)' in source
    assert "guardrails_empty_state_markdown()" in source
    assert "responsive_table_markdown(" in source


def test_theme_and_docs_cover_wireframe_246() -> None:
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert ".genai-guardrail-chain" in theme
    assert ".genai-decision-table" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 246" in docs
    assert "#330 (`ui/wireframes-240-256`)" in docs


def test_guardrails_wireframe_helpers_stay_pure_and_http_only() -> None:
    source = Path("ui/guardrails.py").read_text(encoding="utf-8")
    assert "import streamlit" not in source
    assert "from app." not in source
    assert "from core." not in source
    assert "import app." not in source
    assert "import core." not in source
