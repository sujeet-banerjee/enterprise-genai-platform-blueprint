"""Wireframe 245 Governance & Cost parity tests (#329)."""

from __future__ import annotations

from pathlib import Path

from ui import governance

STATUS = {
    "enabled": True,
    "max_cost_per_request_usd": 0.002,
    "window": {
        "requests": 4,
        "total_cost_usd": 0.012,
        "mean_cost_usd": 0.003,
    },
}
METRICS = {
    "total_runs": 4,
    "failure_rate": 0.25,
    "failures_by_type": {"timeout": 1, "retrieval_error": 3, "budget": 1},
    "guardrails": {
        "total_decisions": 300,
        "total_blocks": 1,
        "by_guardrail": {
            "injection": {"allow": 60, "redact": 39, "block": 1},
            "pii": {"allow": 100, "redact": 0, "block": 0},
            "deny_list": {"allow": 80, "redact": 20, "block": 0},
        },
    },
}


def test_wireframe_constants_match_approved_svg() -> None:
    assert governance.WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert governance.WIREFRAME_KPI_SECTION == "Cost & policy KPIs"
    assert governance.WIREFRAME_COST_SECTION == "Cost breakdown"
    assert governance.WIREFRAME_FAILURES_SECTION == "Failures by type"
    assert governance.WIREFRAME_GUARDRAILS_SECTION == "Guardrail decisions"
    assert "cache hits excluded" in governance.WIREFRAME_GUARDRAIL_LEGEND
    assert "Export: server CSV / JSON" in governance.WIREFRAME_FILTERS_CAPTION
    assert "#312" not in governance.WIREFRAME_EMPTY_STATE
    assert "Pure helpers in ui/governance.py" in governance.WIREFRAME_FOOTNOTE


def test_wireframe_alerts_expose_critical_level_without_leaking_html() -> None:
    alerts = governance.wireframe_alerts(STATUS, METRICS)
    assert alerts[0]["title"] == "CostPerRequestLimit"
    assert alerts[0]["level"] == "critical"
    assert "exceeds configured cap" in alerts[0]["message"]

    html = governance.wireframe_alert_markdown(alerts)
    assert '<span class="genai-alert-level">critical</span>' in html
    assert "CostPerRequestLimit" in html
    assert "<script>" not in governance.wireframe_alert_markdown(
        [{"title": "<script>x</script>", "message": "safe", "level": "critical", "tone": "danger"}]
    )


def test_wireframe_cost_kpis_use_policy_cap_label() -> None:
    kpis = governance.wireframe_cost_kpis(STATUS, METRICS)
    labels = [kpi["label"] for kpi in kpis]
    assert "Policy cap" in labels
    assert "Policy cap / request" not in labels
    assert kpis[0]["value"] == "$0.0120"
    assert kpis[1]["value"] == "$0.0030"
    assert kpis[5]["value"] == "1"


def test_wireframe_cost_rows_cover_available_dimensions_only() -> None:
    rows = governance.wireframe_cost_rows(STATUS, METRICS)
    assert [row["label"] for row in rows] == [
        "Window spend",
        "Mean / request",
        "Policy cap / request",
    ]
    assert all("by_model" not in row for row in rows)


def test_wireframe_guardrail_rows_report_decision_totals() -> None:
    rows = governance.wireframe_guardrail_rows(METRICS)
    assert rows[0]["display"] == "100 decisions"
    assert rows[1]["display"] == "100 decisions"
    assert rows[2]["display"] == "100 decisions"
    assert sum(segment["width"] for segment in rows[0]["segments"]) == 100.0


def test_wireframe_guardrail_markdown_has_decisions_legend_and_escaping() -> None:
    rows = governance.wireframe_guardrail_rows(
        {"guardrails": {"by_guardrail": {"<b>pii</b>": {"allow": 1, "redact": 1, "block": 2}}}}
    )
    html = governance.wireframe_guardrail_markdown(rows)
    assert "&lt;b&gt;pii&lt;/b&gt;" in html
    assert "<b>pii</b>" not in html
    assert "4 decisions" in html
    assert "Allow" in html and "Redact" in html and "Block" in html


def test_wireframe_empty_state_is_safe_and_free_of_stale_backend_copy() -> None:
    html = governance.wireframe_empty_state_markdown()
    assert "Governance status and metrics are unavailable" in html
    assert "resume when the API responds" in html
    assert "#312" not in html
    assert "backend" not in html
    assert "$0.0000" not in html


def test_wireframe_governance_view_models_marks_empty_state() -> None:
    populated = governance.wireframe_governance_view_models(STATUS, METRICS)
    assert set(populated) == {
        "kpis",
        "cost_rows",
        "failure_rows",
        "guardrail_rows",
        "alerts",
        "empty",
    }
    assert populated["empty"] is False
    assert governance.wireframe_governance_view_models({}, {})["empty"] is True


def test_app_wires_governance_wireframe_sections_and_expanders() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    assert "st.caption(GOVERNANCE_MOCKUP_LABEL)" in source
    assert "st.subheader(GOVERNANCE_KPI_SECTION)" in source
    assert "st.subheader(GOVERNANCE_COST_SECTION)" in source
    assert "st.caption(GOVERNANCE_COST_FOOTNOTE)" in source
    assert "st.subheader(GOVERNANCE_FAILURES_SECTION)" in source
    assert "st.subheader(GOVERNANCE_GUARDRAILS_SECTION)" in source
    assert "st.caption(GOVERNANCE_GUARDRAIL_LEGEND)" in source
    assert "GOVERNANCE_FILTERS_CAPTION" in source
    assert "st.caption(GOVERNANCE_WIREFRAME_FOOTNOTE)" in source
    assert source.count('st.subheader("Governance & Cost")') == 1
    assert 'with st.expander("Spend window (raw)", expanded=False)' in source
    assert 'with st.expander("Prometheus scrape (advanced)", expanded=False)' in source


def test_theme_and_docs_cover_wireframe_245() -> None:
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert ".genai-alert-level" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 245" in docs
    assert "#329 (`ui/wireframes-240-256`)" in docs


def test_governance_helpers_stay_pure_and_http_only() -> None:
    source = Path("ui/governance.py").read_text(encoding="utf-8")
    assert "import streamlit" not in source
    assert "from app." not in source
    assert "from core." not in source
    assert "import app." not in source
    assert "import core." not in source
