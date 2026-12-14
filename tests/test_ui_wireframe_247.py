"""Structural and helper tests for approved wireframe 247 Compare parity (#331)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict

from ui.compare import (
    WIREFRAME_AFTER_CARD_TITLE,
    WIREFRAME_BEFORE_CARD_TITLE,
    WIREFRAME_CHANGE_LEGEND,
    WIREFRAME_CHANGED_LABEL,
    WIREFRAME_COMPONENTS_SECTION,
    WIREFRAME_DELTAS_SECTION,
    WIREFRAME_EMPTY_STATE,
    WIREFRAME_FOOTNOTE,
    WIREFRAME_MISSING_VALUE,
    WIREFRAME_MOCKUP_LABEL,
    WIREFRAME_NO_OVERRIDES,
    WIREFRAME_OVERRIDES_SECTION,
    compare_view_models,
    wireframe_compare_view_models,
    wireframe_component_cards_markdown,
    wireframe_component_rows,
    wireframe_empty_state_markdown,
)

BEFORE_READY: Dict[str, Any] = {
    "config_revision": 4,
    "components": {
        "llm": "LocalHFLLM",
        "retriever": "FAISSRetriever",
        "reranker": "SimpleReranker",
        "evaluator": "SemanticEvaluator",
    },
}
AFTER_COMPONENTS: Dict[str, Any] = {
    "llm": "LocalHFLLM",
    "retriever": "SimpleRetriever",
    "reranker": "SimpleReranker",
    "evaluator": "SemanticEvaluator",
}
REBUILD: Dict[str, Any] = {
    "config_revision": 5,
    "components": AFTER_COMPONENTS,
    "applied_overrides": {
        "default_retriever": "simple",
        "similarity_metric": "l2",
    },
    "effective_config": {
        "models": {"active_model": "local-qwen"},
        "retrieval": {
            "default_retriever": "simple",
            "similarity_metric": "l2",
            "top_k": 5,
        },
    },
}
BEFORE_CONFIG: Dict[str, Any] = {
    "models": {"active_model": "local-qwen"},
    "retrieval": {
        "default_retriever": "faiss",
        "similarity_metric": "cosine",
        "top_k": 5,
    },
}


def test_wireframe_constants_match_approved_svg() -> None:
    assert WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert WIREFRAME_COMPONENTS_SECTION == "Pipeline components"
    assert WIREFRAME_BEFORE_CARD_TITLE == "Before - live pipeline"
    assert WIREFRAME_AFTER_CARD_TITLE == "After - candidate pipeline"
    assert WIREFRAME_DELTAS_SECTION == "Component deltas"
    assert WIREFRAME_OVERRIDES_SECTION == "Applied config overrides"
    assert WIREFRAME_CHANGE_LEGEND == (
        "Legend: green = added, red = removed, neutral = changed/unchanged"
    )
    assert WIREFRAME_MISSING_VALUE == "not configured"
    assert WIREFRAME_CHANGED_LABEL == "changed"
    assert WIREFRAME_EMPTY_STATE.startswith("Before snapshot unavailable")
    assert WIREFRAME_FOOTNOTE.startswith("Raw payload (redacted) expander")


def test_wireframe_component_rows_use_not_configured_label() -> None:
    rows = wireframe_component_rows(BEFORE_READY["components"])
    by_key = {row["key"]: row for row in rows}
    assert by_key["retriever"]["value"] == "FAISSRetriever"
    assert by_key["query_expander"]["value"] == WIREFRAME_MISSING_VALUE
    assert by_key["query_expander"]["missing"] is True


def test_wireframe_component_rows_redact_secret_values() -> None:
    html = wireframe_component_cards_markdown(
        {"llm": {"name": "LocalHFLLM", "api_key": "sk-should-not-appear"}},
        AFTER_COMPONENTS,
    )
    assert "sk-should-not-appear" not in html
    assert "LocalHFLLM" in html


def test_wireframe_component_cards_use_wireframe_titles_and_changed_chip() -> None:
    html = wireframe_component_cards_markdown(
        BEFORE_READY["components"],
        AFTER_COMPONENTS,
    )
    assert WIREFRAME_BEFORE_CARD_TITLE in html
    assert WIREFRAME_AFTER_CARD_TITLE in html
    assert "FAISSRetriever" in html
    assert "SimpleRetriever" in html
    assert f'<span class="genai-compare-chip">{WIREFRAME_CHANGED_LABEL}</span>' in html


def test_wireframe_component_cards_escape_html_and_omit_unchanged_chip() -> None:
    safe_components = {
        "llm": "<img src=x onerror=alert(1)>",
        "retriever": "FAISSRetriever",
        "reranker": "SimpleReranker",
        "evaluator": "SemanticEvaluator",
    }
    html = wireframe_component_cards_markdown(safe_components, safe_components)
    assert "&lt;img" in html
    assert "<img" not in html
    assert "genai-compare-chip" not in html


def test_wireframe_empty_state_is_escaped_and_safe() -> None:
    html = wireframe_empty_state_markdown()
    assert WIREFRAME_EMPTY_STATE in html
    assert "genai-compare-empty" in html
    assert "<script" not in html


def test_wireframe_compare_view_models_keeps_base_contract() -> None:
    base = compare_view_models(BEFORE_READY, REBUILD, BEFORE_CONFIG)
    full = wireframe_compare_view_models(BEFORE_READY, REBUILD, BEFORE_CONFIG)
    assert set(base).issubset(full)
    for key in ("kpis", "components", "overrides", "raw", "revision"):
        assert full[key] == base[key]


def test_wireframe_compare_view_models_exposes_wireframe_sections() -> None:
    views = wireframe_compare_view_models(BEFORE_READY, REBUILD, BEFORE_CONFIG)
    assert views["empty"] is False
    assert views["mockup"] == WIREFRAME_MOCKUP_LABEL
    assert views["legend"] == WIREFRAME_CHANGE_LEGEND
    assert views["footnote"] == WIREFRAME_FOOTNOTE
    assert views["no_overrides"] == WIREFRAME_NO_OVERRIDES
    assert views["sections"] == {
        "components": WIREFRAME_COMPONENTS_SECTION,
        "deltas": WIREFRAME_DELTAS_SECTION,
        "overrides": WIREFRAME_OVERRIDES_SECTION,
    }
    assert WIREFRAME_BEFORE_CARD_TITLE in views["cards"]
    assert WIREFRAME_AFTER_CARD_TITLE in views["cards"]


def test_wireframe_compare_view_models_handles_missing_before_snapshot() -> None:
    views = wireframe_compare_view_models({}, REBUILD, BEFORE_CONFIG)
    assert views["empty"] is True
    assert WIREFRAME_EMPTY_STATE in views["empty_state"]
    assert WIREFRAME_MISSING_VALUE in views["cards"]
    assert any(
        row.get("label") == "Before snapshot" and row.get("value") == "unavailable"
        for row in views["kpis"]
    )


def test_app_wires_wireframe_247_sections_in_order() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    body = source[source.index("def screen_compare") :]
    tokens = [
        "WIREFRAME_MOCKUP_LABEL",
        "wireframe_compare_view_models",
        "wireframe_compare_empty_state_markdown",
        "COMPARE_WIREFRAME_COMPONENTS_SECTION",
        "WIREFRAME_DELTAS_SECTION",
        "delta_table_markdown",
        "WIREFRAME_CHANGE_LEGEND",
        "WIREFRAME_OVERRIDES_SECTION",
        "COMPARE_WIREFRAME_FOOTNOTE",
        'st.json(views["raw"])',
    ]
    indices = [body.index(token) for token in tokens]
    assert indices == sorted(indices)


def test_theme_has_compare_wireframe_css() -> None:
    source = Path("ui/theme.py").read_text(encoding="utf-8")
    assert ".genai-diff-cards" in source
    assert ".genai-compare-chip" in source
    assert ".genai-compare-empty" in source


def test_docs_record_wireframe_247_delivery() -> None:
    source = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 247" in source
    assert "#331" in source


def test_ui_modules_remain_http_only() -> None:
    forbidden = ("app" + ".pipeline", "import " + "core", "from " + "core")
    for path in sorted(Path("ui").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            module = ""
            if isinstance(node, ast.Import):
                module = " ".join(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
            assert not any(token in module for token in forbidden), path
