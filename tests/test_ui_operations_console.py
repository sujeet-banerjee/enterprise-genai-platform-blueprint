"""Tests for the #303 ongoing operations console slice."""

import ast
from pathlib import Path
from typing import Any, Dict

import pytest

from ui.client import ApiClient
from ui.journeys import demo_fixture
from ui.operations import (
    operation_can_cancel,
    operation_cancel_confirmation,
    operation_list_params,
    operation_page_model,
    operation_rows,
    operation_timeline_markdown,
    operations_table_markdown,
)

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "ui" / "app.py"
CLIENT = REPO / "ui" / "client.py"
OPERATIONS = REPO / "ui" / "operations.py"
JOURNEYS = REPO / "ui" / "journeys.py"


class _FakeResponse:
    status_code = 200
    headers: Dict[str, str] = {}
    text = "{}"

    def __init__(self, payload: Dict[str, Any]):
        self.payload = payload

    def json(self) -> Dict[str, Any]:
        return self.payload


def _capture_requests(monkeypatch: pytest.MonkeyPatch, payload: Dict[str, Any]) -> Dict[str, Any]:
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


def test_operation_client_paths_and_client_session_header(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture_requests(monkeypatch, {"events": [], "count": 0})
    client = ApiClient(client_session="ui-session")

    assert client.operation_events("op-1").ok
    assert calls["method"] == "GET"
    assert calls["url"].endswith("/v1/operations/op-1:events")
    assert calls["headers"]["X-Client-Session"] == "ui-session"

    calls = _capture_requests(monkeypatch, {"id": "op-1", "status": "cancelled"})
    assert client.cancel_operation("op-1").ok
    assert calls["method"] == "POST"
    assert calls["url"].endswith("/v1/operations/op-1:cancel")
    assert calls["headers"]["X-Client-Session"] == "ui-session"


def test_operations_list_maps_filters_sort_and_pagination(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture_requests(monkeypatch, {"operations": [], "count": 0, "total": 0})
    client = ApiClient(client_session="ui-session")
    result = client.operations(
        status="queued",
        kind="query",
        sort_by="created_at",
        order="asc",
        page=2,
        page_size=25,
    )
    assert result.ok
    assert calls["url"].endswith("/v1/operations")
    assert calls["kwargs"]["params"] == {
        "mine": True,
        "status": "queued",
        "kind": "query",
        "sort_by": "created_at",
        "order": "asc",
        "page": 2,
        "page_size": 25,
    }

    params = operation_list_params("failed", "experiment", "Oldest", 3, 50)
    assert params["mine"] is True
    assert params["status"] == "failed"
    assert params["kind"] == "experiment"
    assert params["sort_by"] == "created_at"
    assert params["order"] == "asc"
    assert params["page"] == 3
    assert params["page_size"] == 50


def test_operation_events_and_timeline_are_redacted_and_bounded() -> None:
    html = operation_timeline_markdown(
        [
            {
                "timestamp": 0,
                "status": "queued",
                "stage": "queued",
                "message": "<script>alert(1)</script>",
                "request_id": "op-1",
                "kind": "query",
                "tenant": "demo",
                "query": "SECRET QUERY",
                "result": {"api_key": "sk-live"},
            }
        ]
    )
    assert "SECRET QUERY" not in html
    assert "sk-live" not in html
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "queued" in html


def test_cancel_operation_only_allows_queued_query_or_rebuild() -> None:
    assert operation_can_cancel({"kind": "query", "status": "queued"})
    assert operation_can_cancel({"kind": "rebuild_and_run", "status": "queued"})
    assert not operation_can_cancel({"kind": "query", "status": "running"})
    assert not operation_can_cancel({"kind": "experiment", "status": "queued"})
    confirm = operation_cancel_confirmation({"id": "op-9", "kind": "query", "status": "queued"})
    assert "op-9" in confirm
    assert "cannot be undone" in confirm.lower()


def test_operations_table_renders_badges_links_and_pagination() -> None:
    table = operations_table_markdown(
        [
            {
                "id": "op-1",
                "request_id": "req-<1>",
                "kind": "query",
                "status": "running",
                "stage": "retrieval",
                "tenant": "demo",
                "updated_at": 0,
            }
        ]
    )
    assert "Request ID" in table
    assert "genai-status--info" in table
    assert "&lt;1&gt;" in table
    assert "<script>" not in table

    page = operation_page_model(
        {"operations": [{"id": "op-1"}], "count": 1, "total": 30, "page": 2, "page_size": 10, "has_more": True},
        1,
        25,
    )
    rows = operation_rows(page["operations"])
    assert page["page"] == 2
    assert page["page_size"] == 10
    assert page["total"] == 30
    assert page["has_more"] is True
    assert rows[0]["owner"] == "this session"


def test_operations_panel_wires_filters_progress_cancel_and_auto_refresh() -> None:
    source = APP.read_text(encoding="utf-8")
    for token in (
        'st.selectbox("Status", list(OPERATION_STATUS_OPTIONS), key="ops_status")',
        'st.selectbox("Kind", list(OPERATION_KIND_OPTIONS), key="ops_kind")',
        'st.selectbox("Sort", list(OPERATION_SORT_OPTIONS.keys()), key="ops_sort")',
        'st.selectbox("Page size", list(OPERATION_PAGE_SIZES), key="ops_page_size")',
        'st.spinner("Loading operations...")',
        "operation_progress_markdown(selected)",
        "operation_timeline_markdown(events)",
        "_render_evidence_links(",
        'st.form_submit_button("Cancel queued operation", disabled=not confirmed)',
        "api.cancel_operation(selected_id)",
        "api.operation_events(selected_id)",
        "_failure_taxonomy(result)",
        "No operations match the current filters.",
        "st.fragment(run_every=2.0)(_operations_panel_body)",
    ):
        assert token in source


def test_operations_panel_handles_failure_taxonomy_for_error_envelopes() -> None:
    source = APP.read_text(encoding="utf-8")
    assert "_failure_taxonomy(result)" in source
    assert "_failure_taxonomy(events_result)" in source
    assert "_failure_taxonomy(cancel)" in source
    assert "Operations could not be loaded." in source


def test_demo_fixture_supports_cancel_and_events() -> None:
    cancelled = demo_fixture("/v1/operations/op-1:cancel", "POST")
    events = demo_fixture("/v1/operations/op-1:events")
    assert cancelled["status"] == "cancelled"
    assert cancelled["id"] == "op-1"
    assert events["count"] == 2
    assert events["events"][0]["stage"] == "queued"
    assert events["events"][1]["stage"] == "retrieval"


def test_client_and_ui_operations_modules_remain_http_only() -> None:
    for path in (APP, CLIENT, OPERATIONS, JOURNEYS):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("app.")
                assert not node.module.startswith("core.")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("app.")
                    assert not alias.name.startswith("core.")
