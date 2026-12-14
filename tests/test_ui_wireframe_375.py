"""Tests for issue #375: Guardrails reads the shipped #313 decision history."""

from __future__ import annotations

from pathlib import Path

from ui import guardrails
from ui.demo import DemoApi

CLIENT = Path("ui/client.py")
APP = Path("ui/app.py")

DECISIONS = [
    {
        "request_id": "req-0001",
        "guardrail": "injection",
        "stage": "input",
        "decision": "block",
        "allowed": False,
        "reason": "instruction override",
        "labels": ["prompt_injection"],
        "timestamp": 1794560400.0,
        "replayed": False,
        "authorization": "Bearer sk-should-not-leak",
    },
    {
        "request_id": "req-0001",
        "guardrail": "deny_list",
        "stage": "output",
        "decision": "redact",
        "allowed": True,
        "reason": "email detected",
        "labels": ["pii:email"],
        "timestamp": 1794560401.0,
        "replayed": True,
        "api_key": "sk-should-not-leak",
    },
    {
        "request_id": "req-0002",
        "guardrail": "pii",
        "stage": "output",
        "decision": "allow",
        "allowed": True,
        "reason": "no policy match",
        "labels": [],
        "timestamp": 1794560402.0,
        "replayed": False,
    },
]


def _screen_guardrails_body() -> str:
    source = APP.read_text(encoding="utf-8")
    start = source.index("def screen_guardrails")
    end = source.index("\ndef ", start + 1)
    return source[start:end]


def test_client_exposes_bounded_decision_history_method() -> None:
    source = CLIENT.read_text(encoding="utf-8")
    assert "def guardrail_decisions(" in source
    assert '"/v1/guardrails/decisions"' in source
    for key in ("request_id", "guardrail", "decision", "stage", "page", "page_size"):
        assert f'"{key}"' in source or f"params[{key!r}]" in source


def test_decision_filter_params_are_bounded_and_omit_blank_values() -> None:
    params = guardrails.decision_filter_params(
        "Last hour",
        " req-0001 ",
        " injection ",
        "block",
        " input ",
        page=0,
        page_size=500,
        now=10000.0,
    )
    assert params == {
        "page": 1,
        "page_size": 100,
        "request_id": "req-0001",
        "guardrail": "injection",
        "decision": "block",
        "stage": "input",
        "since": 6400.0,
    }
    assert guardrails.decision_filter_params("All", " ", "", "all", "") == {
        "page": 1,
        "page_size": 25,
    }


def test_decision_rows_expose_server_fields_and_mark_replays() -> None:
    rows = guardrails.decision_rows(DECISIONS)
    assert [row["request_id"] for row in rows] == ["req-0001", "req-0001", "req-0002"]
    assert [row["replay"] for row in rows] == ["-", "replay", "-"]
    assert rows[0]["time"] == "2026-11-13 09:00:00Z"
    assert rows[0]["labels"] == "prompt_injection"
    assert "sk-should-not-leak" not in str(rows)
    assert "sk-should-not-leak" not in str(rows[1]["raw"])


def test_decision_history_markdown_marks_replays_and_keeps_raw_redacted() -> None:
    html = guardrails.decision_history_markdown(guardrails.decision_rows(DECISIONS))
    assert "genai-decision-table" in html
    assert "<th>Request</th>" in html and "<th>Replay</th>" in html
    assert "genai-replay-marker" in html
    assert "req-0001" in html
    assert "<summary>Raw</summary>" in html
    assert "sk-should-not-leak" not in html


def test_decision_history_stats_exclude_cache_replays_from_hit_rate() -> None:
    stats = guardrails.decision_history_stats(DECISIONS)
    assert stats == {
        "fetched": 3,
        "replays": 1,
        "total": 2,
        "blocks": 1,
        "redactions": 0,
        "allow_rate": 50.0,
    }
    assert guardrails.decision_history_stats([]) == {
        "fetched": 0,
        "replays": 0,
        "total": 0,
        "blocks": 0,
        "redactions": 0,
        "allow_rate": 0.0,
    }


def test_guardrails_screen_uses_server_history_filters_and_pagination() -> None:
    body = _screen_guardrails_body()
    assert "decision_filter_params(" in body
    assert "api.guardrail_decisions(**params)" in body
    assert "decision_history_stats(" in body
    assert "guardrail_history_request" in body
    assert "guardrail_history_name" in body
    assert "guardrail_history_decision" in body
    assert "guardrail_history_stage" in body
    assert "guardrail_history_time" in body
    assert "Previous page" in body and "Next page" in body
    assert "Run to inspect decisions" in body


def test_guardrails_copy_replaces_the_stale_313_placeholder() -> None:
    assert "#313" not in guardrails.WIREFRAME_EMPTY_STATE
    assert "GET /v1/guardrails/decisions" in guardrails.WIREFRAME_EMPTY_STATE
    assert "replay" in guardrails.WIREFRAME_DECISIONS_FILTERS


def test_demo_api_serves_guardrail_decisions_with_replay_marker() -> None:
    api = DemoApi()
    result = api.guardrail_decisions(page=1, page_size=25)
    assert result.ok
    assert result.data["total"] == 2
    assert result.data["decisions"][1]["replayed"] is True


def test_guardrails_helpers_and_client_stay_http_only() -> None:
    for path in (Path("ui/guardrails.py"), CLIENT):
        source = path.read_text(encoding="utf-8")
        assert "import streamlit" not in source
        assert "from app." not in source
        assert "from core." not in source
        assert "import app." not in source
        assert "import core." not in source
