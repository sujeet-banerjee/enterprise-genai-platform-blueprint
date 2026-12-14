import ast
from pathlib import Path

from ui.query_studio import (
    WIREFRAME_QUERY_FOOTNOTE,
    WIREFRAME_QUERY_SECTION,
    WIREFRAME_RECENT_RUNS_HINT,
    WIREFRAME_RERANK_HELP,
    WIREFRAME_RESULT_ACTIONS,
    WIREFRAME_TEMPLATE_HINT,
    WIREFRAME_TOTAL_LABEL,
    answer_card_markdown,
    query_control_badges,
    query_controls_markdown,
    resilience_cache_markdown,
    resilience_cache_rows,
    stage_latency_markdown,
    wireframe_comparison_rows,
    wireframe_trace_caption,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
APP = REPO_ROOT / "ui" / "app.py"
MODULE = REPO_ROOT / "ui" / "query_studio.py"
WIRE_SVG = REPO_ROOT / "docs" / "wireframes" / "243-query-studio.svg"
WIRE_EXCALIDRAW = REPO_ROOT / "docs" / "wireframes" / "243-query-studio.excalidraw"
PLAN = REPO_ROOT / "docs" / "ui-enterprise-look-and-feel-plan.md"


def _item(**overrides):
    item = {
        "request_id": "req-42",
        "response": "RAG grounds an LLM in retrieved documents before generating an answer.",
        "cache_hit": False,
        "failure_tags": [],
        "observability": {
            "status": "success",
            "guardrails_enabled": True,
            "redaction_enabled": True,
            "expanded_queries": ["one variant"],
            "otel": {"trace_id": "trace-abc", "span_id": "span-def"},
            "resilience": {"served_by": "primary", "retries": 0},
            "api_key": "sk-should-never-reach-the-console",
        },
    }
    item.update(overrides)
    return item


def _function_body(source: str, name: str) -> str:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(source, node) or ""
    raise AssertionError(f"{name} was not found in ui/app.py")


def test_wireframe_243_assets_and_labels_are_committed():
    svg = WIRE_SVG.read_text(encoding="utf-8")
    scene = WIRE_EXCALIDRAW.read_text(encoding="utf-8")
    plan = PLAN.read_text(encoding="utf-8")
    assert 'viewBox="0 0 1184 744"' in svg
    assert '"name": "243-query-studio"' in scene
    assert "243-query-studio.svg" in plan
    for label in (
        "Query and templates",
        "Answer card",
        "Stage latency chart",
        "Ranked documents with score bars",
        "Trace summary",
        "Resilience + cache",
        "Compare with last run",
    ):
        assert label in svg


def test_wireframe_constants_carry_the_approved_copy():
    assert WIREFRAME_QUERY_SECTION == "Query and templates"
    assert WIREFRAME_TEMPLATE_HINT == (
        "Templates: RAG basics | Grounding check | Guardrail probe"
    )
    assert WIREFRAME_RECENT_RUNS_HINT == (
        "Recent runs: same query before -> compare with last run"
    )
    assert WIREFRAME_TOTAL_LABEL == "Total"
    assert WIREFRAME_RESULT_ACTIONS == ("Open trace", "Flag run")
    assert "#310" in WIREFRAME_RERANK_HELP
    assert "ui/query_studio.py" in WIREFRAME_QUERY_FOOTNOTE


def test_query_controls_summarise_form_and_safe_rerank_default():
    badges = query_control_badges(5, include_trace=True, use_batch=False)
    assert [badge["label"] for badge in badges] == [
        "top_k 5",
        "Trace on",
        "Batch off",
        "Rerank default",
    ]
    markdown = query_controls_markdown(5, True, False)
    assert "genai-query-badges" in markdown
    assert "top_k 5" in markdown
    assert "Rerank default" in markdown


def test_query_controls_consume_an_explicit_rerank_result_when_available():
    on = query_control_badges(3, rerank_applied=True)
    off = query_control_badges(3, rerank_applied=False)
    assert on[-1]["label"] == "Rerank on"
    assert on[-1]["tone"] == "success"
    assert off[-1]["label"] == "Rerank off"
    assert off[-1]["tone"] == "neutral"


def test_stage_latency_markdown_shows_total_and_sorted_caption():
    chart = stage_latency_markdown(
        {"total_ms": 120.0, "retrieval_ms": 30.0, "llm_generation_ms": 90.0}
    )
    assert "Llm Generation" in chart
    assert "Retrieval" in chart
    assert f"{WIREFRAME_TOTAL_LABEL} 120.0 ms; stages sorted slowest first." in chart


def test_resilience_cache_card_uses_wireframe_fields_and_hides_secrets():
    rows = resilience_cache_rows(_item())
    assert [row["label"] for row in rows] == [
        "served_by",
        "retries",
        "cache",
        "expanded queries",
        "failure tags",
    ]
    assert [row["value"] for row in rows] == ["primary", "0", "miss", "1", "0"]
    card = resilience_cache_markdown(_item())
    assert "Resilience + cache" in card
    assert "sk-should-never-reach-the-console" not in card


def test_wireframe_comparison_uses_only_latency_cost_and_outcome():
    previous = _item(latency={"total_ms": 120.0}, cost={"estimated_cost_usd": 0.0002})
    current = _item(latency={"total_ms": 70.0}, cost={"estimated_cost_usd": 0.0003})
    rows = wireframe_comparison_rows(previous, current)
    assert [row["metric"] for row in rows] == ["Latency", "Cost", "Outcome"]
    assert rows[0]["previous"] == "120 ms"
    assert rows[0]["current"] == "70 ms"
    assert rows[0]["change"] == "-50 ms"
    assert rows[1]["previous"] == "$0.0002"
    assert rows[1]["current"] == "$0.0003"
    assert rows[1]["change"] == "+0.0001 USD"
    assert rows[2]["change"] == "same"


def test_wireframe_trace_caption_uses_stable_field_names():
    caption = wireframe_trace_caption(_item())
    assert caption == (
        "status: success | failed stage: - | guardrails: enabled | "
        "redaction: on | trace_id: trace-abc"
    )


def test_answer_card_exposes_wireframe_actions_only_for_a_run():
    card = answer_card_markdown("query", _item())
    for action in WIREFRAME_RESULT_ACTIONS:
        assert f'<span class="genai-action">{action}</span>' in card
    bare = answer_card_markdown("query", _item(request_id=""))
    assert '<span class="genai-action">Open trace</span>' not in bare
    assert '<span class="genai-action">Flag run</span>' not in bare


def test_query_studio_wireframe_helpers_stay_pure_and_http_only():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert "streamlit" not in imported
    assert not any(module.startswith("app.") or module.startswith("core.") for module in imported)


def test_app_wires_wireframe_243_sections_and_actions():
    source = APP.read_text(encoding="utf-8")
    screen = _function_body(source, "screen_query_studio")
    templates = _function_body(source, "_render_query_templates")
    history = _function_body(source, "_render_query_history")
    result = _function_body(source, "_render_query_result")
    comparison = _function_body(source, "_render_run_comparison")
    for needle in (
        "WIREFRAME_QUERY_SECTION",
        "WIREFRAME_RERANK_HELP",
        "query_controls_markdown(",
        "WIREFRAME_QUERY_FOOTNOTE",
    ):
        assert needle in screen, f"screen_query_studio is missing {needle!r}"
    assert "WIREFRAME_TEMPLATE_HINT" in templates
    assert "WIREFRAME_RECENT_RUNS_HINT" in history
    for needle in (
        '"Flag run"',
        "qs_flag_focus",
        'expanded=st.session_state.get("qs_flag_focus") == request_id',
        "wireframe_trace_caption(item)",
        "resilience_cache_markdown(item)",
    ):
        assert needle in result, f"_render_query_result is missing {needle!r}"
    assert "wireframe_comparison_rows(previous, current)" in comparison
