"""Tests for server-backed dataset evaluation runs (#318/#399)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Dict

import pytest

from ui.client import ApiClient
from ui.eval_server import (
    dataset_catalog_rows,
    dataset_choices,
    server_aggregate_rows,
    server_case_rows,
    server_event_rows,
    server_run_snapshot,
)
from ui.journeys import demo_fixture

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "ui" / "app.py"
CLIENT = REPO / "ui" / "client.py"
EVAL_SERVER = REPO / "ui" / "eval_server.py"


class _FakeResponse:
    status_code = 200
    headers: Dict[str, str] = {}
    text = "{}"

    def __init__(self, payload: Dict[str, Any]):
        self.payload = payload

    def json(self) -> Dict[str, Any]:
        return self.payload


def _capture(monkeypatch: pytest.MonkeyPatch, payload: Dict[str, Any]) -> Dict[str, Any]:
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


def test_client_lists_and_submits_server_dataset_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _capture(monkeypatch, {"job_id": "job-1"})
    client = ApiClient(client_session="ui-session")
    assert client.eval_datasets().ok
    assert calls["method"] == "GET"
    assert calls["url"].endswith("/v1/eval/datasets")
    assert calls["headers"]["X-Client-Session"] == "ui-session"

    assert client.run_eval_dataset(
        "benchmark",
        top_k=5,
        evaluator="semantic",
        max_cases=25,
        include_case_results=True,
    ).ok
    assert calls["method"] == "POST"
    assert calls["url"].endswith("/v1/eval/datasets/benchmark:run")
    assert calls["kwargs"]["json"] == {
        "include_case_results": True,
        "top_k": 5,
        "evaluator": "semantic",
        "max_cases": 25,
    }


def test_client_polls_and_controls_server_dataset_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _capture(monkeypatch, {"status": "cancelled"})
    client = ApiClient()
    client.eval_dataset_run("job 1")
    assert calls["url"].endswith("/v1/eval/datasets/runs/job%201")
    client.cancel_eval_dataset_run("job-1")
    assert calls["method"] == "POST"
    assert calls["url"].endswith("/v1/eval/datasets/runs/job-1:cancel")
    client.retry_eval_dataset_run("job-1")
    assert calls["url"].endswith("/v1/eval/datasets/runs/job-1:retry")
    client.resume_eval_dataset_run("job-1")
    assert calls["url"].endswith("/v1/eval/datasets/runs/job-1:resume")


def test_dataset_catalog_rows_and_choices() -> None:
    catalog = {
        "default_dataset": "benchmark",
        "datasets": [
            {
                "id": "benchmark",
                "name": "Built-in benchmark",
                "kind": "retrieval",
                "domain": "support",
                "num_cases": 12,
                "num_docs": 4,
                "available": True,
            },
            {
                "id": "missing",
                "name": "Missing",
                "num_cases": 0,
                "num_docs": 0,
                "available": False,
            },
        ],
    }
    rows = dataset_catalog_rows(catalog)
    assert rows[0] == {
        "dataset": "benchmark",
        "name": "Built-in benchmark",
        "kind": "retrieval",
        "domain": "support",
        "cases": 12,
        "docs": 4,
        "available": "yes",
    }
    assert rows[1]["available"] == "no"
    choices = dataset_choices(catalog)
    assert choices[0]["default"] is True
    assert choices[1]["available"] is False
    assert "unavailable" in choices[1]["label"]


def test_server_run_snapshot_normalizes_progress_and_actions() -> None:
    snap = server_run_snapshot(
        {
            "job_id": "job-1",
            "dataset_id": "benchmark",
            "status": "running",
            "stage": "running_cases",
            "progress": {"stage": "running_cases", "percent": 155, "message": "Running"},
            "total_cases": 4,
            "completed_cases": 2,
            "failed_cases": 1,
            "tenant": "acme",
        }
    )
    assert snap["done"] == 2
    assert snap["succeeded"] == 1
    assert snap["failed"] == 1
    assert snap["remaining"] == 2
    assert snap["percent"] == 100
    assert snap["progress"] == 1.0
    assert snap["can_cancel"] is True
    assert snap["can_retry"] is False
    assert snap["can_resume"] is False

    failed = server_run_snapshot(
        {
            "job_id": "job-2",
            "dataset_id": "benchmark",
            "status": "failed",
            "total_cases": 2,
            "completed_cases": 1,
            "failed_cases": 1,
            "progress": {"percent": 50},
        }
    )
    assert failed["can_retry"] is True
    assert failed["can_resume"] is True
    assert failed["can_cancel"] is False

    completed = server_run_snapshot(
        {"job_id": "job-3", "status": "completed", "total_cases": 2,
         "completed_cases": 2, "failed_cases": 0}
    )
    assert completed["can_resume"] is False
    assert completed["can_retry"] is True


def test_server_case_rows_are_metadata_only() -> None:
    status = {
        "case_results": [
            {
                "case_index": 0,
                "status": "completed",
                "metrics": {"context_precision": 0.81, "answer_relevance": 0.9},
                "num_retrieved_docs": 3,
                "cost_usd": 0.0002,
                "latency_ms": 421.0,
                "query": "SECRET QUERY",
                "response": "RAW ANSWER",
            },
            {
                "case_index": 1,
                "status": "failed",
                "metrics": {},
                "failure_type": "retrieval_failure",
                "error": "no documents",
                "query": "SECRET QUERY",
            },
        ]
    }
    rows = server_case_rows(status)
    assert rows[0]["case"] == 1
    assert rows[0]["status"] == "ok"
    assert rows[0]["context_precision"] == 0.81
    assert rows[0]["docs"] == 3
    assert rows[1]["status"] == "error"
    assert rows[1]["failure_type"] == "retrieval_failure"
    encoded = json.dumps(rows)
    assert "SECRET QUERY" not in encoded
    assert "RAW ANSWER" not in encoded


def test_server_events_and_aggregates_are_allowlisted() -> None:
    events = server_event_rows(
        {
            "events": [
                {
                    "timestamp": 10,
                    "status": "running",
                    "stage": "running_cases",
                    "message": "Running",
                    "percent": 140,
                    "query": "SECRET",
                    "response": "RAW",
                }
            ]
        }
    )
    assert events[0]["percent"] == 100
    assert "query" not in events[0]
    assert "response" not in events[0]

    rows = server_aggregate_rows(
        {
            "aggregates": {
                "metrics": {"context_precision": 0.81, "ignored": "x"},
                "total_cost_usd": 0.00042,
                "total_latency_ms": 842.0,
            }
        }
    )
    assert {"metric": "context_precision", "value": 0.81} in rows
    assert {"metric": "Total cost (USD)", "value": 0.00042} in rows
    assert all(row["metric"] != "ignored" for row in rows)


def test_app_wires_server_dataset_catalog_and_actions() -> None:
    source = APP.read_text(encoding="utf-8")
    for token in (
        "api.eval_datasets()",
        "api.run_eval_dataset(",
        "api.eval_dataset_run(",
        "api.cancel_eval_dataset_run(",
        "api.retry_eval_dataset_run(",
        "api.resume_eval_dataset_run(",
        '"**Server-backed dataset runs**"',
        '"**Console-local jobs (fallback)**"',
        "_render_server_dataset_section(api, options)",
        "server_eval_job_select",
        "server_eval_focus",
        "_remember_server_job(new_id)",
    ):
        assert token in source


def test_demo_fixtures_cover_server_dataset_run_lifecycle() -> None:
    catalog = demo_fixture("/v1/eval/datasets")
    assert catalog["default_dataset"] == "benchmark"
    assert catalog["datasets"][0]["num_cases"] == 2

    submitted = demo_fixture("/v1/eval/datasets/benchmark:run", "POST")
    assert submitted["job_id"] == "demo-dataset-run-0001"
    assert submitted["status"] == "queued"

    failed = demo_fixture("/v1/eval/datasets/runs/demo-dataset-run-0001")
    assert failed["status"] == "failed"
    assert failed["failed_cases"] == 1
    assert failed["case_results"][1]["status"] == "failed"

    retried = demo_fixture(
        "/v1/eval/datasets/runs/demo-dataset-run-0001:retry", "POST"
    )
    assert retried["job_id"] == "demo-dataset-run-0002"
    assert retried["retry_of"] == "demo-dataset-run-0001"
    completed = demo_fixture("/v1/eval/datasets/runs/demo-dataset-run-0002")
    assert completed["status"] == "completed"
    assert completed["failed_cases"] == 0

    resumed = demo_fixture(
        "/v1/eval/datasets/runs/demo-dataset-run-0001:resume", "POST"
    )
    assert resumed["resume_of"] == "demo-dataset-run-0001"

    cancelled = demo_fixture(
        "/v1/eval/datasets/runs/demo-dataset-run-0001:cancel", "POST"
    )
    assert cancelled["status"] == "cancelled"


def test_eval_server_modules_stay_backend_free() -> None:
    for path in (APP, CLIENT, EVAL_SERVER):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("app.")
                assert not node.module.startswith("core.")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("app.")
                    assert not alias.name.startswith("core.")
