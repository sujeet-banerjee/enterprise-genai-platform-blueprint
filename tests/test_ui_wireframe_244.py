"""Wireframe 244 Traces waterfall and stage timeline tests (#328)."""

from __future__ import annotations

import ast
from pathlib import Path

from ui import traces

REPO_ROOT = Path(__file__).resolve().parents[1]
APP = REPO_ROOT / "ui" / "app.py"
MODULE = REPO_ROOT / "ui" / "traces.py"
WIRE_SVG = REPO_ROOT / "docs" / "wireframes" / "244-traces-waterfall.svg"
WIRE_EXCALIDRAW = REPO_ROOT / "docs" / "wireframes" / "244-traces-waterfall.excalidraw"
PLAN = REPO_ROOT / "docs" / "ui-enterprise-look-and-feel-plan.md"


def _trace(**overrides):
    trace = {
        "request_id": "req-42",
        "tenant": "tenant-a",
        "workspace": "ws-a",
        "app": "console",
        "attribution": {"user": "user-a"},
        "cache_hit": False,
        "cost": {"estimated_cost_usd": 0.0123},
        "retrieved_documents": [{"content": "doc"}],
        "guardrail_decisions": [
            {"guardrail": "pii", "decision": "redact"},
            {"guardrail": "injection", "decision": "allow"},
        ],
        "latency": {
            "total_ms": 120.0,
            "stages": {
                "embedding": {"ms": 12.0},
                "retrieval": {"ms": 36.0},
                "reranking": {"ms": 12.0},
                "llm_generation": {"ms": 60.0},
            },
        },
        "otel": {"trace_id": "4bf92f", "span_id": "00f067"},
        "observability": {
            "api_key": "sk-should-never-reach-the-console",
            "resilience": {
                "served_by": "primary",
                "attempts": 1,
                "retries": 0,
                "failovers": 0,
                "breaker_opens": 0,
                "tags": ["upstream_retry_exhausted"],
            },
        },
    }
    trace.update(overrides)
    return trace


def _function_body(source: str, name: str) -> str:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(source, node) or ""
    raise AssertionError(f"{name} was not found in ui/app.py")


def test_wireframe_244_assets_and_labels_are_committed():
    svg = WIRE_SVG.read_text(encoding="utf-8")
    scene = WIRE_EXCALIDRAW.read_text(encoding="utf-8")
    plan = PLAN.read_text(encoding="utf-8")
    assert 'viewBox="0 0 1184 744"' in svg
    assert "244-traces-waterfall" in scene
    assert "244-traces-waterfall.svg" in plan
    for label in (
        "Request lookup",
        "Request summary",
        "Timeline / waterfall",
        "Compare requests",
        "Guardrail decisions",
        "Provider resilience",
        "Drill-down",
        "Evidence pack",
    ):
        assert label in svg


def test_wireframe_constants_carry_the_approved_copy():
    assert traces.WIREFRAME_LOOKUP_SECTION == "Request lookup"
    assert traces.WIREFRAME_TIMELINE_SECTION == "Timeline / waterfall"
    assert traces.WIREFRAME_COMPARE_SECTION == "Compare requests"
    assert traces.WIREFRAME_COMPARE_HINT == (
        "Highlights first; all compared metrics behind expander"
    )
    assert traces.WIREFRAME_GUARDRAILS_SECTION == "Guardrail decisions"
    assert traces.WIREFRAME_RESILIENCE_SECTION == "Provider resilience"
    assert traces.WIREFRAME_DRILLDOWN_SECTION == "Drill-down"
    assert traces.WIREFRAME_EVIDENCE_SECTION == "Evidence pack"
    assert traces.WIREFRAME_SPAN_LABEL == "Spans"
    assert "#311" in traces.WIREFRAME_EMPTY_STATE
    assert "ui/traces.py" in traces.WIREFRAME_FOOTNOTE


def test_wireframe_summary_rows_include_identity_and_otel_without_secrets():
    trace = _trace(tenant="<tenant>")
    rows = traces.wireframe_summary_rows(trace)
    by_label = {row["label"]: row["value"] for row in rows}
    assert by_label["Request id"] == "req-42"
    assert by_label["User"] == "user-a"
    assert by_label["trace_id"] == "4bf92f"
    assert by_label["span_id"] == "00f067"
    rendered = traces.summary_card_markdown(trace)
    assert "&lt;tenant&gt;" in rendered
    assert "<tenant>" not in rendered
    assert "sk-should-never-reach-the-console" not in rendered


def test_guardrail_markdown_uses_semantic_badges_and_escapes_names():
    trace = _trace(
        guardrail_decisions=[
            {"guardrail": "<script>alert(1)</script>", "decision": "block"},
            {"guardrail": "pii", "decision": "redact"},
            {"guardrail": "injection", "decision": "allow"},
        ]
    )
    badges = traces.wireframe_guardrail_badges(trace)
    assert [badge["tone"] for badge in badges] == ["danger", "warning", "success"]
    rendered = traces.wireframe_guardrail_markdown(trace)
    assert "genai-chip-danger" in rendered
    assert "&lt;script&gt;" in rendered
    assert "<script>" not in rendered
    assert "No guardrail decisions" in traces.wireframe_guardrail_markdown({})


def test_resilience_rows_read_nested_observability_and_ignore_secrets():
    rows = traces.wireframe_resilience_rows(_trace())
    by_label = {row["label"]: row["value"] for row in rows}
    assert by_label["served_by"] == "primary"
    assert by_label["attempts"] == "1"
    assert by_label["retries"] == "0"
    assert by_label["tags"] == "upstream_retry_exhausted"
    rendered = traces.wireframe_resilience_markdown(_trace())
    assert "Provider resilience" in rendered
    assert "sk-should-never-reach-the-console" not in rendered
    assert "No provider resilience" in traces.wireframe_resilience_markdown({})


def test_compare_rows_highlight_wireframe_metrics():
    left = _trace()
    right = _trace(
        cache_hit=True,
        cost={"estimated_cost_usd": 0.0077},
        latency={
            "total_ms": 80.0,
            "stages": {"embedding": {"ms": 12.0}, "retrieval": {"ms": 48.0}},
        },
    )
    rows = traces.wireframe_compare_rows(left, right)
    assert [row["metric"] for row in rows] == [
        "total latency (ms)",
        "cost (usd)",
        "cache hit",
        "retrieval (ms)",
    ]
    by_metric = {row["metric"]: row for row in rows}
    assert by_metric["total latency (ms)"]["delta"] == "-40.0 ms"
    assert by_metric["total latency (ms)"]["tone"] == "better"
    assert by_metric["cost (usd)"]["delta"] == "-0.0046 USD"
    assert by_metric["cache hit"]["delta"] == "hit"
    assert by_metric["retrieval (ms)"]["delta"] == "+12.0 ms"
    assert by_metric["retrieval (ms)"]["tone"] == "worse"
    assert "sk-should-never-reach-the-console" not in str(rows)


def test_compare_markdown_escapes_values_and_colors_tones():
    rows = [
        {
            "metric": "<img src=x>",
            "left": "a",
            "right": "b",
            "delta": "-40.0 ms",
            "tone": "better",
        },
        {
            "metric": "cost (usd)",
            "left": "$0.0123",
            "right": "$0.0200",
            "delta": "+0.0077 USD",
            "tone": "worse",
        },
    ]
    rendered = traces.wireframe_compare_markdown(rows)
    assert "genai-diff-table" in rendered
    assert "genai-delta-better" in rendered
    assert "genai-delta-worse" in rendered
    assert "&lt;img src=x&gt;" in rendered
    assert "<img" not in rendered
    assert "No trace metrics to compare" in traces.wireframe_compare_markdown([])


def test_span_caption_and_empty_state_use_safe_copy():
    trace = _trace(latency={"total_ms": 20.0, "stages": {"custom": {"ms": 20.0}}})
    caption = traces.wireframe_span_caption(trace)
    assert caption.startswith("Spans: ")
    assert "custom" in caption
    assert traces.wireframe_span_caption({}) == ""
    empty = traces.wireframe_empty_state_markdown()
    assert "Request lookup" in empty
    assert "#311" in empty
    assert "advanced trace payload fields" in empty


def test_app_wires_wireframe_244_sections_and_safe_empty_state():
    source = APP.read_text(encoding="utf-8")
    screen = _function_body(source, "screen_traces")
    view = _function_body(source, "_render_trace_view")
    pack = _function_body(source, "_render_evidence_pack")
    for needle in (
        "WIREFRAME_LOOKUP_SECTION",
        "wireframe_empty_state_markdown()",
        "WIREFRAME_COMPARE_HINT",
        "wireframe_compare_markdown(wireframe_compare_rows(primary, secondary))",
        "WIREFRAME_TRACE_FOOTNOTE",
    ):
        assert needle in screen, f"screen_traces is missing {needle!r}"
    for needle in (
        "WIREFRAME_TIMELINE_SECTION",
        "build_timeline(trace)",
        "wireframe_span_caption(trace, timeline)",
        "WIREFRAME_GUARDRAILS_SECTION",
        "wireframe_guardrail_markdown(trace)",
        "WIREFRAME_DRILLDOWN_SECTION",
    ):
        assert needle in view, f"_render_trace_view is missing {needle!r}"
    assert "WIREFRAME_EVIDENCE_SECTION" in pack
    assert "st.json(redaction_safe_view(trace))" not in source
    assert source.count('st.subheader("Traces")') == 1


def test_trace_clear_resets_widget_keys_from_callback_only():
    source = APP.read_text(encoding="utf-8")
    screen = _function_body(source, "screen_traces")
    callback = _function_body(source, "_clear_trace_lookup")
    assert 'clear_col.button("Clear", key="trace_clear", on_click=_clear_trace_lookup)' in screen
    assert 'st.session_state.trace_request_id = ""' in callback
    assert 'st.session_state.trace_compare_request_id = ""' in callback
    assert 'st.session_state.last_trace_request_id = ""' in callback
    after_widgets = screen[screen.index('key="trace_request_id"') :]
    assert 'st.session_state.trace_request_id = ""' not in after_widgets
    assert 'st.session_state.trace_compare_request_id = ""' not in after_widgets
    assert "st.rerun()" not in screen


def test_wireframe_helpers_stay_pure_and_http_only():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert "streamlit" not in imported
    assert not any(module.startswith("app.") or module.startswith("core.") for module in imported)
