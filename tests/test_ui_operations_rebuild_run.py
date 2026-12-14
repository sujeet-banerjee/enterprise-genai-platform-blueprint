"""Tests for the #317 rebuild-and-run operations UI parity."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict

import pytest

from ui.client import ApiClient
from ui.journeys import demo_fixture
from ui.operations import (
    normalize_operation,
    rebuild_run_result,
    rebuild_run_result_rows,
    rebuild_run_result_table_markdown,
)

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "ui" / "app.py"
CLIENT = REPO / "ui" / "client.py"
OPERATIONS = REPO / "ui" / "operations.py"


class _FakeResponse:
    status_code = 202
    headers: Dict[str, str] = {}
    text = "{}"

    def __init__(self, payload: Dict[str, Any]):
        self.payload = payload

    def json(self) -> Dict[str, Any]:
        return self.payload


def _capture_request(
    monkeypatch: pytest.MonkeyPatch, payload: Dict[str, Any]
) -> Dict[str, Any]:
    calls: Dict[str, Any] = {}

    def fake_request(method, url, headers=None, timeout=None, **kwargs):
        calls.update(
            {
                "method": method,
                "url": url,
                "headers": headers or {},
                "timeout": timeout,
                "kwargs": kwargs,
            }
        )
        return _FakeResponse(payload)

    monkeypatch.setattr("ui.client.requests.request", fake_request)
    return calls


def test_client_posts_rebuild_and_run_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture_request(monkeypatch, {"id": "op-1", "kind": "rebuild_and_run"})
    client = ApiClient(client_session="ui-session")
    result = client.rebuild_and_run(
        "how do refunds work?",
        top_k=5,
        include_trace=True,
        rerank=True,
        flag_run=True,
        overrides={"similarity_metric": "cosine"},
        governance={"max_cost_usd": 1},
        allow_governance_override=True,
    )
    assert result.ok
    assert calls["method"] == "POST"
    assert calls["url"].endswith("/v1/operations:rebuild-and-run")
    assert calls["headers"]["X-Client-Session"] == "ui-session"
    assert calls["kwargs"]["json"] == {
        "query": "how do refunds work?",
        "include_trace": True,
        "top_k": 5,
        "rerank": True,
        "flag_run": True,
        "overrides": {"similarity_metric": "cosine"},
        "governance": {"max_cost_usd": 1},
        "allow_governance_override": True,
    }


def test_client_omits_unset_rebuild_and_run_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _capture_request(monkeypatch, {"id": "op-1"})
    client = ApiClient(client_session="ui-session")
    client.rebuild_and_run("query")
    assert calls["kwargs"]["json"] == {"query": "query", "include_trace": True}


def test_normalize_operation_clamps_progress_percent() -> None:
    assert normalize_operation(
        {"kind": "rebuild_and_run", "progress": {"stage": "query", "percent": 150}}
    )["percent"] == 100
    assert normalize_operation(
        {"kind": "rebuild_and_run", "progress": {"stage": "query", "percent": -5}}
    )["percent"] == 0
    assert normalize_operation({"progress": {"percent": "bad"}})["percent"] is None
    assert (
        normalize_operation(
            {"progress": {"stage": "component_build", "percent": 60}}
        )["stage"]
        == "component_build"
    )


def test_rebuild_result_rows_render_metadata_without_raw_query() -> None:
    operation = {
        "id": "op-1",
        "kind": "rebuild_and_run",
        "status": "completed",
        "progress": {"stage": "completed", "percent": 100},
        "result": {
            "config_revision": 7,
            "components": {"llm": "demo-llm", "retriever": "faiss"},
            "applied_overrides": {"similarity_metric": "cosine"},
            "governance_overrides_applied": True,
            "query_status": 200,
            "query": {"query": "SECRET QUERY", "response": "RAW ANSWER"},
        },
    }
    summary = rebuild_run_result(operation)
    assert summary["config_revision"] == 7
    assert summary["query_status"] == 200
    assert summary["has_query_result"] is True
    rows = rebuild_run_result_rows(operation)
    assert {"field": "Config revision", "value": 7} in rows
    html = rebuild_run_result_table_markdown(operation)
    assert "demo-llm" in html
    assert "cosine" in html
    assert "SECRET QUERY" not in html
    assert "RAW ANSWER" not in html


def test_app_wires_tracked_rebuild_and_operation_progress() -> None:
    source = APP.read_text(encoding="utf-8")
    for token in (
        '"Track rebuild & run"',
        "api.rebuild_and_run(",
        "st.session_state.ops_selected_id = op_id",
        "rebuild_run_result_rows(selected)",
        "rebuild_run_result_table_markdown(selected)",
        'progress_kind = (\n            "rebuild" if selected.get("kind") == "rebuild_and_run" else "query"\n        )',
        "done=selected[\"percent\"]",
    ):
        assert token in source


def test_demo_fixture_supports_rebuild_and_run() -> None:
    submitted = demo_fixture("/v1/operations:rebuild-and-run", "POST")
    assert submitted["kind"] == "rebuild_and_run"
    assert submitted["progress"]["stage"] == "component_build"
    assert submitted["progress"]["percent"] == 60

    completed = demo_fixture("/v1/operations/demo-rebuild-0001")
    assert completed["kind"] == "rebuild_and_run"
    assert completed["result"]["config_revision"] == 7
    assert completed["progress"]["percent"] == 100


def test_operations_modules_stay_backend_free() -> None:
    for path in (APP, CLIENT, OPERATIONS):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("app.")
                assert not node.module.startswith("core.")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("app.")
                    assert not alias.name.startswith("core.")
