"""Tests for issue #311: trace stage timeline and request-scoped evidence pack.

Acceptance covered here:
- ``GET /v1/traces/{request_id}`` exposes an ordered redacted ``stages[]``
  timeline (name/start/duration/share/status/optional span id),
- percentage math and failure-stage status are accurate,
- traces keep their existing fields (backward compatible),
- ``GET /v1/audit/evidence?request_id=...`` returns the chain segment,
  verification outcome, config revision and redacted trace,
- missing request ids and cross-tenant reads are rejected,
- the evidence pack without ``request_id`` keeps its legacy shape,
- OpenAPI documents the typed trace models.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from core.services.observability import PipelineObservabilityTracker

REPO_BASE = Path(__file__).resolve().parents[1]
REPO_PROMPT = REPO_BASE / "config" / "prompt_config.yaml"

MODELS_YAML = """
active_model: dummy
active_embedding_model: emb-a
models:
  dummy:
    provider: dummy
    context_window: 4096
embedding_models:
  emb-a:
    provider: dummy
    model_name: emb-a
"""

RETRIEVAL_YAML = """
retrieval:
  default_retriever: dummy
  similarity_metric: cosine
  top_k: 3
  retrievers:
    dummy:
      provider: dummy
evaluation:
  enabled: false
  active_evaluator: dummy
  evaluators:
    dummy:
      provider: dummy
reranking:
  enabled: false
"""

TENANTS_YAML = """
enabled: true
default_tenant: default
tenants:
  default:
    workspace: default
    app: platform
  acme:
    workspace: acme-ws
    app: acme-app
  beta:
    workspace: beta-ws
    app: beta-app
"""


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _audit_yaml(tmp_path: Path) -> str:
    return (
        "enabled: true\n"
        'path: ""\n'
        "max_entries: 100\n"
        "immutable:\n"
        "  enabled: true\n"
        f"  path: {json.dumps(str(tmp_path / 'immutable.jsonl'))}\n"
        "  default_region: default\n"
    )


def _configs(
    tmp_path: Path,
    *,
    tenancy: bool = False,
    max_query_chars: int = 8000,
) -> dict:
    retrieval = RETRIEVAL_YAML + f"guardrails:\n  max_query_chars: {max_query_chars}\n"
    paths = {
        "models_config_path": _write(tmp_path / "models.yaml", MODELS_YAML),
        "retrieval_config_path": _write(tmp_path / "retrieval.yaml", retrieval),
        "prompt_config_path": REPO_PROMPT,
        "observability_config_path": _write(
            tmp_path / "observability.yaml",
            "log_level: INFO\nredact_sensitive_data: true\n"
            "sensitive_patterns:\n  - 'sk-[A-Za-z0-9]+'\n",
        ),
        "audit_config_path": _write(tmp_path / "audit.yaml", _audit_yaml(tmp_path)),
        "api_config_path": _write(
            tmp_path / "api.yaml",
            "require_api_key: false\nallow_rebuild: false\n"
            "history_max_runs: 100\ntrace_store_max: 100\n",
        ),
        "persistence_config_path": _write(
            tmp_path / "persistence.yaml", "backend: memory\n"
        ),
    }
    if tenancy:
        paths["tenants_config_path"] = _write(
            tmp_path / "tenants.yaml", TENANTS_YAML
        )
    return paths


def _app(tmp_path: Path, **overrides) -> tuple[TestClient, dict]:
    configs = _configs(tmp_path, **overrides)
    return TestClient(create_app(**configs)), configs


def _run(client: TestClient, request_id: str, *, query: str = "hello", **payload):
    body = {"query": query, **payload}
    return client.post(
        "/v1/query", json=body, headers={"X-Request-ID": request_id}
    )


# -- timeline unit tests --------------------------------------------------


def _tracker() -> PipelineObservabilityTracker:
    return PipelineObservabilityTracker(
        observability_config_path=str(REPO_BASE / "config" / "observability.yaml")
    )


def test_stage_timeline_records_ordered_metadata_only():
    tracker = _tracker()
    with tracker.measure_stage("embedding"):
        time.sleep(0.002)
    with tracker.measure_stage("retrieval"):
        pass

    stages = tracker.get_stage_timeline()
    assert [stage["name"] for stage in stages] == ["embedding", "retrieval"]
    allowed = {
        "name",
        "start_ms",
        "duration_ms",
        "share_pct",
        "status",
        "span_id",
    }
    for stage in stages:
        assert set(stage) == allowed
        assert stage["status"] == "success"
        assert stage["start_ms"] >= 0.0
        assert stage["duration_ms"] >= 0.0
    assert stages[0]["start_ms"] <= stages[1]["start_ms"]


def test_stage_timeline_share_math_is_bounded():
    tracker = _tracker()
    with tracker.measure_stage("embedding"):
        time.sleep(0.01)
    with tracker.measure_stage("retrieval"):
        time.sleep(0.005)

    stages = tracker.get_stage_timeline()
    total_ms = tracker.get_latency_report()["total_ms"]
    assert 0.0 < sum(stage["share_pct"] for stage in stages) <= 100.0
    for stage in stages:
        expected = stage["duration_ms"] / total_ms * 100.0
        assert abs(stage["share_pct"] - expected) < 1.0


def test_stage_timeline_marks_raising_stage_failed():
    tracker = _tracker()
    with pytest.raises(RuntimeError):
        with tracker.measure_stage("embedding"):
            raise RuntimeError("boom")

    stages = tracker.get_stage_timeline()
    assert stages[-1]["name"] == "embedding"
    assert stages[-1]["status"] == "failed"


def test_stage_timeline_never_carries_prompt_text():
    tracker = _tracker()
    with tracker.measure_stage("llm_generation"):
        pass

    serialized = json.dumps(tracker.get_stage_timeline())
    assert "sk-secret" not in serialized
    assert "password" not in serialized


# -- API: trace timeline --------------------------------------------------


def test_trace_includes_ordered_stage_timeline(tmp_path):
    client, _ = _app(tmp_path)
    with client:
        response = _run(client, "rid-stages")
        assert response.status_code == 200
        trace = client.get("/v1/traces/rid-stages").json()

    names = [stage["name"] for stage in trace["stages"]]
    assert names[0] == "query_validation"
    assert names.index("embedding") < names.index("retrieval") < names.index(
        "llm_generation"
    )
    for stage in trace["stages"]:
        assert stage["share_pct"] >= 0.0
        assert stage["duration_ms"] >= 0.0
        assert stage["status"] == "success"


def test_trace_remains_backward_compatible(tmp_path):
    client, _ = _app(tmp_path)
    with client:
        _run(client, "rid-compat", query="legacy fields")
        trace = client.get("/v1/traces/rid-compat").json()

    assert trace["status"] == "success"
    assert trace["query"] == "legacy fields"
    assert "latency" in trace
    assert "stages" in trace


def test_failure_trace_marks_failed_stage(tmp_path):
    client, _ = _app(tmp_path, max_query_chars=100)
    with client:
        response = _run(client, "rid-fail", query="x" * 150)
        assert response.status_code == 400
        trace = client.get("/v1/traces/rid-fail").json()

    assert trace["status"] == "failed"
    assert trace["failed_stage"] == "query_validation"
    failed = [stage for stage in trace["stages"] if stage["status"] == "failed"]
    assert failed and failed[-1]["name"] == "query_validation"


def test_trace_stages_are_redacted(tmp_path):
    client, _ = _app(tmp_path)
    secret = "sk-live-stage-secret"
    with client:
        _run(client, "rid-secret", query=f"use {secret}")
        response = client.get("/v1/traces/rid-secret")

    assert secret not in response.text
    stages = response.json()["stages"]
    allowed = {"name", "start_ms", "duration_ms", "share_pct", "status", "span_id"}
    assert all(set(stage) == allowed for stage in stages)


def test_trace_missing_request_id_returns_404(tmp_path):
    client, _ = _app(tmp_path)
    with client:
        response = client.get("/v1/traces/not-recorded")

    assert response.status_code == 404
    assert "trace_not_found" in response.json()["failure_tags"]


# -- API: request-scoped evidence pack ------------------------------------


def test_evidence_pack_for_single_request(tmp_path):
    client, _ = _app(tmp_path)
    with client:
        response = _run(client, "rid-evidence", flag_run=True)
        assert response.status_code == 200
        pack = client.get(
            "/v1/audit/evidence", params={"request_id": "rid-evidence", "start": "0"}
        ).json()

    assert pack["chain"]["available"] is True
    assert pack["chain"]["valid"] is True
    request = pack["request"]
    assert request["request_id"] == "rid-evidence"
    assert request["event_count"] >= 1
    assert request["first_sequence"] is not None
    segment = request["chain_segment"]
    assert segment and all(entry["hash"] for entry in segment)
    assert request["verification"]["valid"] is True
    assert request["config_revision"] is not None
    assert request["trace"]["request_id"] == "rid-evidence"
    assert request["trace"]["stages"]


def test_evidence_missing_request_id_returns_404(tmp_path):
    client, _ = _app(tmp_path)
    with client:
        response = client.get(
            "/v1/audit/evidence",
            params={"request_id": "does-not-exist", "start": "0"},
        )

    assert response.status_code == 404
    body = response.json()
    assert body["failure_type"] == "unknown_failure"
    assert "evidence_not_found" in body["failure_tags"]


def test_evidence_tenant_isolation(tmp_path):
    client, _ = _app(tmp_path, tenancy=True)
    with client:
        _run(client, "rid-acme")
        forbidden = client.get(
            "/v1/audit/evidence",
            params={"request_id": "rid-acme", "tenant": "acme", "start": "0"},
            headers={"X-Tenant-ID": "beta"},
        )
        trace = client.get(
            "/v1/traces/rid-acme", headers={"X-Tenant-ID": "beta"}
        )

    assert forbidden.status_code == 403
    assert "forbidden_tenant_scope" in forbidden.json()["failure_tags"]
    assert trace.status_code == 404


def test_evidence_pack_without_request_keeps_legacy_shape(tmp_path):
    client, _ = _app(tmp_path)
    with client:
        _run(client, "rid-window", flag_run=True)
        pack = client.get("/v1/audit/evidence", params={"start": "0"}).json()

    assert pack["schema_version"] >= 1
    assert pack["events"]
    assert "chain" in pack
    assert "request" not in pack


def test_openapi_documents_trace_timeline_models(tmp_path):
    client, _ = _app(tmp_path)
    with client:
        openapi = client.get("/openapi.json").json()

    schemas = openapi["components"]["schemas"]
    assert "TraceResponse" in schemas
    assert "TraceStage" in schemas
    stage_props = schemas["TraceStage"]["properties"]
    for field in ("name", "start_ms", "duration_ms", "share_pct", "status"):
        assert field in stage_props
    params = [
        param["name"]
        for param in openapi["paths"]["/v1/audit/evidence"]["get"]["parameters"]
    ]
    assert "request_id" in params
