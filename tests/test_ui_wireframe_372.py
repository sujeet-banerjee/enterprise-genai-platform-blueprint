"""Tests for issue #372: Query Studio rerank override and flag_run wiring.

The console must send ``rerank``/``flag_run`` on ``POST /v1/query`` (and the
batch/operation variants) and render ``rerank_override``/``flagged`` from the
response instead of advertising #310 as missing.
"""

from __future__ import annotations

import ast
from pathlib import Path

import ui.client as client_module
from ui import query_studio
from ui.client import ApiClient

APP = Path("ui/app.py")


class _FakeResponse:
    status_code = 200
    headers: dict = {}

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _capture(monkeypatch, payload=None):
    captured: dict = {}

    def fake_request(method, url, headers=None, timeout=None, **kwargs):
        captured["method"] = method
        captured["url"] = url
        captured["json"] = kwargs.get("json")
        return _FakeResponse(payload or {})

    monkeypatch.setattr(client_module.requests, "request", fake_request)
    return captured


def _function_body(name: str) -> str:
    source = APP.read_text(encoding="utf-8")
    start = source.index(f"def {name}")
    end = source.index("\ndef ", start + 1)
    return source[start:end]


def test_query_payload_includes_rerank_and_flag_run(monkeypatch) -> None:
    captured = _capture(monkeypatch)
    ApiClient(base_url="http://test").query(
        "hello", top_k=3, rerank=False, flag_run=True
    )
    body = captured["json"]
    assert captured["url"].endswith("/v1/query")
    assert body["query"] == "hello"
    assert body["rerank"] is False
    assert body["flag_run"] is True


def test_query_payload_omits_unset_options(monkeypatch) -> None:
    captured = _capture(monkeypatch)
    ApiClient(base_url="http://test").query("hello")
    assert "rerank" not in captured["json"]
    assert "flag_run" not in captured["json"]


def test_batch_and_operation_payloads_carry_rerank_and_flag(monkeypatch) -> None:
    captured = _capture(monkeypatch)
    client = ApiClient(base_url="http://test")
    client.batch_query(["a", "b"], rerank=True, flag_run=True)
    assert captured["url"].endswith("/v1/query:batch")
    assert captured["json"]["rerank"] is True
    assert captured["json"]["flag_run"] is True

    captured = _capture(monkeypatch)
    client.submit_query_operation("a", rerank=False, flag_run=True)
    assert captured["url"].endswith("/v1/operations/query")
    assert captured["json"]["rerank"] is False
    assert captured["json"]["flag_run"] is True


def test_result_badges_surface_rerank_and_flagged() -> None:
    off = query_studio.result_badges(
        {"rerank_override": False, "rerank_applied": False, "flagged": True}
    )
    labels = [badge["label"] for badge in off]
    assert "Rerank off" in labels
    assert "Flagged for review" in labels

    on = query_studio.result_badges(
        {"rerank_override": True, "rerank_applied": True}
    )
    assert "Rerank on" in [badge["label"] for badge in on]
    default = query_studio.result_badges({"rerank_applied": False})
    assert "Rerank off" in [badge["label"] for badge in default]


def test_answer_card_shows_rerank_and_flagged_run() -> None:
    html = query_studio.answer_card_markdown(
        "hello",
        {
            "request_id": "rid-372",
            "response": "answer",
            "rerank_override": True,
            "rerank_applied": True,
            "flagged": True,
        },
    )
    assert "Rerank" in html
    assert "on (override)" in html
    assert "Flagged run" in html
    assert "rid-372" in html


def test_query_screen_wires_rerank_and_flag_controls() -> None:
    body = _function_body("screen_query_studio")
    for token in (
        "qs_rerank",
        "qs_flag_run",
        "rerank_override",
        "rerank=rerank_override",
        "flag_run=flag_run",
    ):
        assert token in body, token


def test_flag_run_action_sends_flag_run_payload() -> None:
    body = _function_body("_render_query_result")
    assert "flag_run=True" in body
    assert "client().query(" in body
    assert "rerank=override" in body


def test_rerank_help_advertises_shipped_contract() -> None:
    help_text = query_studio.WIREFRAME_RERANK_HELP
    assert "#310" in help_text
    assert "requires the query API contract" not in help_text


def test_query_studio_stays_http_only() -> None:
    tree = ast.parse(Path("ui/query_studio.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(("app.", "core.")), node.module
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("app.", "core.")), alias.name
