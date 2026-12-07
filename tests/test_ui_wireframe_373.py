"""Tests for issue #373: Traces consumes server stages[] timeline and evidence.

The console must render the shipped #311 server stage timeline with the legacy
``latency.stages`` fallback and fetch ``/v1/audit/evidence`` for the pack.
"""

from __future__ import annotations

import ast
from pathlib import Path

from ui import traces

APP = Path("ui/app.py")

SERVER_TRACE = {
    "request_id": "rid-373",
    "stages": [
        {
            "name": "embedding",
            "start_ms": 0.0,
            "duration_ms": 12.5,
            "share_pct": 12.5,
            "status": "success",
            "span_id": "span-e",
        },
        {
            "name": "llm_generation",
            "start_ms": 20.0,
            "duration_ms": 80.0,
            "share_pct": 80.0,
            "status": "success",
            "span_id": "span-l",
        },
    ],
}


def _function_body(name: str) -> str:
    source = APP.read_text(encoding="utf-8")
    start = source.index(f"def {name}")
    end = source.index("\ndef ", start + 1)
    return source[start:end]


def test_server_stages_drive_the_timeline() -> None:
    rows = traces.build_timeline(SERVER_TRACE)
    assert [row["stage"] for row in rows] == ["embedding", "llm_generation"]
    assert rows[0]["ms"] == 12.5
    assert rows[0]["share_pct"] == 12.5
    assert rows[0]["status"] == "success"
    assert rows[1]["span_id"] == "span-l"


def test_timeline_falls_back_to_legacy_latency_stages() -> None:
    legacy = {
        "latency": {
            "total_ms": 100.0,
            "stages": {
                "embedding": {"ms": 10},
                "llm_generation": {"ms": 60},
            },
        }
    }
    rows = traces.build_timeline(legacy)
    by_stage = {row["stage"]: row for row in rows}
    assert by_stage["embedding"]["pct"] == 10.0
    assert by_stage["llm_generation"]["pct"] == 60.0
    assert by_stage["llm_generation"]["status"] is None


def test_waterfall_uses_server_start_and_duration() -> None:
    rows = traces.build_waterfall(SERVER_TRACE)
    by_stage = {row["stage"]: row for row in rows}
    assert by_stage["embedding"]["start_ms"] == 0.0
    assert by_stage["embedding"]["end_ms"] == 12.5
    assert by_stage["llm_generation"]["start_ms"] == 20.0
    assert by_stage["llm_generation"]["end_ms"] == 100.0
    assert by_stage["llm_generation"]["status"] == "success"
    assert by_stage["llm_generation"]["span_id"] == "span-l"
    assert "#" in by_stage["llm_generation"]["bar"]


def test_waterfall_legacy_fallback_still_works() -> None:
    legacy = {
        "latency": {
            "total_ms": 30.0,
            "stages": {"embedding": {"ms": 10}, "retrieval": {"ms": 20}},
        }
    }
    rows = traces.build_waterfall(legacy)
    assert [row["stage"] for row in rows] == ["embedding", "retrieval"]
    assert rows[1]["start_ms"] == 10.0


def test_evidence_pack_fetches_server_endpoint_and_redacts() -> None:
    body = _function_body("_render_evidence_pack")
    assert "api.audit_evidence(" in body
    assert "server_pack = redact_payload(evidence_res.data)" in body
    assert 'pack["server_evidence"] = server_pack' in body
    assert "st.json(server_pack)" in body
    assert "request_id=rid" in body


def test_evidence_pack_keeps_local_fallback_for_errors() -> None:
    body = _function_body("_render_evidence_pack")
    assert "if evidence_res is not None and evidence_res.ok:" in body
    assert "build_evidence_pack(" in body


def test_empty_state_no_longer_claims_missing_backend() -> None:
    empty = traces.WIREFRAME_EMPTY_STATE
    assert "#311" in empty
    assert "server stage timeline" in empty
    assert "remain backend issue" not in empty


def test_traces_module_stays_http_only() -> None:
    tree = ast.parse(Path("ui/traces.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(("app.", "core.")), node.module
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("app.", "core.")), alias.name
