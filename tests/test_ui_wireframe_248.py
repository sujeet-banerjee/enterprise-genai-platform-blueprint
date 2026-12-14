"""Wireframe 248 Evaluation view tests (#332)."""

from __future__ import annotations

import ast
from pathlib import Path

from ui import evaluation_view

RUNS = [
    {
        "id": "run-a",
        "evaluator": "semantic",
        "ground_truth_used": True,
        "metrics": {
            "context_precision": 0.83,
            "answer_relevance": 0.71,
            "faithfulness": 0.66,
        },
    },
    {
        "id": "run-b",
        "evaluator": "llm_judge",
        "ground_truth_used": False,
        "metrics": {
            "context_precision": 0.75,
            "answer_relevance": 0.89,
            "faithfulness": 0.74,
        },
    },
]


def test_wireframe_labels_match_approved_mockup() -> None:
    assert evaluation_view.WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert evaluation_view.WIREFRAME_SECTIONS_LABEL == "Dataset / Run / Results cards"
    assert evaluation_view.WIREFRAME_JOB_SECTION == "Background job progress and status"
    assert (
        evaluation_view.WIREFRAME_MATRIX_SECTION
        == "Comparison matrix with highlighted best metrics"
    )
    assert (
        evaluation_view.WIREFRAME_MATRIX_LEGEND
        == "Green cells mark the best numeric value per metric."
    )
    assert evaluation_view.WIREFRAME_CHART_SECTION == "Average metric chart"
    assert (
        evaluation_view.WIREFRAME_EXPERIMENT_SECTION
        == "Experiment status before raw JSON"
    )
    assert evaluation_view.WIREFRAME_RAW_LABEL.startswith("Raw payload (redacted) expander")


def test_wireframe_dataset_caption_shortens_counts() -> None:
    assert (
        evaluation_view.wireframe_dataset_caption(
            {"docs_count": 6, "cases_count": 6}
        )
        == "Docs 6 | Cases 6"
    )
    assert evaluation_view.wireframe_dataset_caption({}) == "Docs - | Cases -"


def test_wireframe_run_caption_summarizes_evaluator_query_and_ground_truth() -> None:
    caption = evaluation_view.wireframe_run_caption(
        {"evaluator": "semantic", "query": "What is RAG?", "ground_truth": True}
    )
    assert caption.startswith("Evaluator semantic | Query What is RAG? | GT yes")
    no_gt = evaluation_view.wireframe_run_caption(
        {"evaluator": "dummy", "query": "x" * 200, "ground_truth": False}
    )
    assert "GT no" in no_gt
    assert len(no_gt) < 120


def test_wireframe_results_caption_includes_retrieval_gt_and_leading_metrics() -> None:
    caption = evaluation_view.wireframe_results_caption(
        {
            "num_retrieved_docs": 3,
            "ground_truth_used": True,
            "metrics": {
                "context_precision": 0.83,
                "answer_relevance": 0.71,
                "faithfulness": 0.66,
            },
        }
    )
    assert caption.startswith("Retrieved 3 | GT used yes |")
    assert "Context precision 0.83" in caption
    assert "Answer relevance 0.71" in caption
    assert "Faithfulness 0.66" in caption
    assert "Retrieved - | GT used -" == evaluation_view.wireframe_results_caption({})


def test_wireframe_job_empty_state_is_safe_and_has_no_stale_backend_ref() -> None:
    html = evaluation_view.wireframe_job_empty_state_markdown()
    assert "genai-eval-empty" in html
    assert "Pick a dataset above" in html
    assert "#318" not in html


def test_wireframe_comparison_rows_abbreviate_metrics_and_keep_best_flags() -> None:
    base_rows = evaluation_view.comparison_matrix_rows(RUNS)
    rows = evaluation_view.wireframe_comparison_rows(base_rows)
    assert [row["run"] for row in rows] == ["run-a", "run-b"]
    assert rows[0]["CP"] == 0.83
    assert rows[1]["AR__best"] is True
    assert rows[0]["CP__best"] is True
    assert rows[1]["Faith__best"] is True
    assert "GT sim" in rows[0]


def test_wireframe_comparison_markdown_highlights_best_and_escapes_html() -> None:
    rows = evaluation_view.wireframe_comparison_rows(
        evaluation_view.comparison_matrix_rows(
            [{"id": "<run>", "evaluator": "semantic", "metrics": {"faithfulness": 0.8}}]
        )
    )
    html = evaluation_view.wireframe_comparison_markdown(rows)
    assert "genai-eval-wireframe" in html
    assert "<th>CP</th>" in html
    assert "<th>AR</th>" in html
    assert "<th>Faith</th>" in html
    assert "<th>GT sim</th>" in html
    assert "genai-metric-best" in html
    assert "&lt;run&gt;" in html
    assert "<run>" not in html
    assert evaluation_view.WIREFRAME_MATRIX_EMPTY_STATE in (
        evaluation_view.wireframe_comparison_markdown([])
    )


def test_wireframe_comparison_view_bundles_table_chart_and_empty_state() -> None:
    view = evaluation_view.wireframe_comparison_view(RUNS)
    assert view["empty"] is False
    assert len(view["base_rows"]) == 2
    assert len(view["rows"]) == 2
    assert "genai-eval-wireframe" in view["markdown"]
    assert view["chart"]["Answer relevance"] == 0.8
    empty = evaluation_view.wireframe_comparison_view([])
    assert empty["empty"] is True
    assert empty["rows"] == []
    assert empty["chart"] == {}


def test_wireframe_experiment_caption_structures_id_state_metrics() -> None:
    view = evaluation_view.experiment_status_view(
        {
            "id": "exp-7f3a",
            "status": "completed",
            "metrics": {"context_precision": 0.83},
            "api_key": "sk-should-not-leak",
        }
    )
    caption = evaluation_view.wireframe_experiment_caption(view)
    assert caption.startswith("Experiment ID exp-7f3a | State completed | Metrics")
    assert "context_precision" in caption
    assert "sk-should-not-leak" not in caption


def test_evaluation_screen_wires_wireframe_248_contract() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    start = source.index("def screen_evaluation")
    end = source.index("\ndef ", start + 1)
    body = source[start:end]
    for token in (
        "WIREFRAME_MOCKUP_LABEL",
        "WIREFRAME_SECTIONS_LABEL",
        "wireframe_dataset_caption",
        "wireframe_run_caption",
        "wireframe_results_caption",
        "WIREFRAME_JOB_SECTION",
        "WIREFRAME_MATRIX_SECTION",
        "wireframe_comparison_rows",
        "wireframe_comparison_markdown",
        "WIREFRAME_MATRIX_LEGEND",
        "WIREFRAME_CHART_SECTION",
        "WIREFRAME_EXPERIMENT_SECTION",
        "wireframe_experiment_caption",
        "WIREFRAME_RAW_LABEL",
        "comparison_matrix_rows",
        "comparison_matrix_markdown",
        "comparison_chart_data",
        "experiment_status_view(launch.data)",
        "experiment_status_view(poll.data)",
    ):
        assert token in body
    assert "wireframe_job_empty_state_markdown" in source
    assert source.index("WIREFRAME_MOCKUP_LABEL", start) < source.index(
        "WIREFRAME_SECTIONS_LABEL", start
    )
    assert source.index("WIREFRAME_JOB_SECTION", start) < source.index(
        "WIREFRAME_MATRIX_SECTION", start
    )
    assert source.index("WIREFRAME_EXPERIMENT_SECTION", start) < source.index(
        "WIREFRAME_RAW_LABEL", start
    )


def test_theme_and_docs_index_wireframe_248() -> None:
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert "genai-eval-wireframe" in theme
    assert "genai-eval-empty" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 248 `Illustrative mock-up` caption" in docs
    assert "#332 (`ui/wireframes-240-256`)" in docs


def test_evaluation_view_wireframe_helpers_stay_pure() -> None:
    source = Path("ui/evaluation_view.py").read_text(encoding="utf-8")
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
