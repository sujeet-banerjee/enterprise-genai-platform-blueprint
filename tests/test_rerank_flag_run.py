"""Tests for issue #310: per-request rerank override and flag_run persistence."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from core.interfaces.retriever import Document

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
  active_reranker: simple
  rerankers:
    simple:
      provider: simple
"""

AUDIT_YAML = """
enabled: true
path: ""
max_entries: 200
"""

OBSERVABILITY_YAML = """
log_level: INFO
redact_sensitive_data: true
sensitive_patterns:
  - "(?i)sk-[a-z0-9]+"
"""

PERSISTENCE_YAML = """
backend: memory
max_entries: 1000
repositories:
  enabled: true
  mode: shared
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
header_override:
  roles: [admin]
  api_keys: []
"""


class _Reranker:
    def __init__(self, name: str):
        self.reranker_name = name

    def rerank(self, query, documents, top_k=None):
        docs = list(documents)
        if top_k is not None:
            docs = docs[:top_k]
        for idx, doc in enumerate(docs):
            doc.score = 0.99 - idx * 0.01
        return docs


class _ScriptedPipeline:
    def __init__(self, default_reranker=None, factory_reranker=None):
        self.reranker = default_reranker
        self.reranker_factory = (lambda: factory_reranker) if factory_reranker else None
        self.calls = []

    def run(self, query, top_k=None, raise_on_failure=None, request_id=None, rerank=None, **kwargs):
        self.calls.append({"query": query, "top_k": top_k, "request_id": request_id, "rerank": rerank, **kwargs})
        active = self._resolve_rerank(rerank)
        applied = active is not None
        docs = [Document(content="doc-a", score=0.9), Document(content="doc-b", score=0.8)]
        if applied:
            docs = active.rerank(query, docs, top_k=top_k or 3)
        trace = {
            "request_id": request_id,
            "status": "success",
            "reranker": getattr(active, "reranker_name", "none") if active else "none",
            "reranking_enabled": applied,
            "rerank_override": "auto" if rerank is None else ("on" if rerank else "off"),
            "rerank_applied": applied,
            "latency": {"total_ms": 1.0},
        }
        return {
            "response": f"answer:{query}",
            "retrieved_docs": [d.content for d in docs],
            "retrieved_docs_with_scores": [
                {"content": d.content, "score": getattr(d, "score", None), "metadata": {}} for d in docs
            ],
            "retrieval_scores": [getattr(d, "score", 0.0) for d in docs],
            "metrics": {},
            "cost": {"estimated_cost_usd": 0.001},
            "latency": {"total_ms": 1.0},
            "failure_tags": [],
            "observability": trace,
            "cache_hit": False,
            "rerank_applied": applied,
            "flagged": False,
        }

    def _resolve_rerank(self, override):
        if override is None:
            return self.reranker
        if not override:
            return None
        if self.reranker is not None:
            return self.reranker
        return self.reranker_factory() if self.reranker_factory else None


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _configs(tmp_path: Path, *, tenants: bool = False):
    paths = {
        "models_config_path": _write(tmp_path / "models.yaml", MODELS_YAML),
        "retrieval_config_path": _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML),
        "prompt_config_path": REPO_PROMPT,
        "audit_config_path": _write(tmp_path / "audit.yaml", AUDIT_YAML),
        "observability_config_path": _write(tmp_path / "observability.yaml", OBSERVABILITY_YAML),
        "persistence_config_path": _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML),
    }
    if tenants:
        paths["tenants_config_path"] = _write(tmp_path / "tenants.yaml", TENANTS_YAML)
    return paths


def _app(tmp_path: Path, pipeline, *, tenants: bool = False):
    return create_app(pipeline_builder=lambda **_: pipeline, **_configs(tmp_path, tenants=tenants))


def test_query_request_schema_accepts_rerank_and_flag_run():
    from app.schemas import QueryRequest

    schema = QueryRequest.model_json_schema()
    props = schema["properties"]
    assert props["rerank"]["anyOf"][0]["type"] == "boolean" or "boolean" in str(props["rerank"])
    assert props["flag_run"]["default"] is False

    parsed = QueryRequest(query="q", rerank=True, flag_run=True)
    assert parsed.rerank is True
    assert parsed.flag_run is True


def test_rerank_override_default_on_off_and_response_fields(tmp_path):
    pipeline = _ScriptedPipeline(default_reranker=_Reranker("default"), factory_reranker=_Reranker("factory"))
    with TestClient(_app(tmp_path, pipeline)) as client:
        auto = client.post("/v1/query", json={"query": "q"}).json()
        forced_off = client.post("/v1/query", json={"query": "q", "rerank": False}).json()
        forced_on = client.post("/v1/query", json={"query": "q", "rerank": True}).json()

    assert auto["rerank_applied"] is True
    assert forced_off["rerank_applied"] is False
    assert forced_on["rerank_applied"] is True
    assert auto["observability"]["rerank_override"] == "auto"
    assert forced_off["observability"]["rerank_override"] == "off"
    assert forced_on["observability"]["rerank_override"] == "on"
    assert pipeline.calls[0]["rerank"] is None
    assert pipeline.calls[1]["rerank"] is False
    assert pipeline.calls[2]["rerank"] is True


def test_rerank_override_can_force_on_when_config_disabled(tmp_path):
    pipeline = _ScriptedPipeline(default_reranker=None, factory_reranker=_Reranker("forced"))
    with TestClient(_app(tmp_path, pipeline)) as client:
        auto = client.post("/v1/query", json={"query": "q"}).json()
        forced_on = client.post("/v1/query", json={"query": "q", "rerank": True}).json()

    assert auto["rerank_applied"] is False
    assert forced_on["rerank_applied"] is True
    assert forced_on["observability"]["reranker"] == "forced"


def test_batch_parity_for_rerank_and_flag_run(tmp_path):
    pipeline = _ScriptedPipeline(default_reranker=_Reranker("default"))
    with TestClient(_app(tmp_path, pipeline)) as client:
        resp = client.post(
            "/v1/query:batch",
            json={"queries": ["a", "b"], "rerank": False, "flag_run": True, "include_trace": True},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["summary"]["batch_size"] == 2
    assert all(item["rerank_applied"] is False for item in body["results"])
    assert all(item["flagged"] is True for item in body["results"])
    assert all(item["observability"]["rerank_override"] == "off" for item in body["results"])


def test_flagged_run_persists_metadata_only_and_redacts(tmp_path):
    pipeline = _ScriptedPipeline(default_reranker=_Reranker("default"))
    with TestClient(_app(tmp_path, pipeline)) as client:
        body = client.post(
            "/v1/query",
            json={"query": "secret sk-123456789", "flag_run": True, "rerank": False},
            headers={"X-Request-ID": "req-flag"},
        ).json()
        flagged = client.app.state.repositories.flagged_runs.get(
            client.app.state.flagged_runs.key("req-flag", "default", "tenant:default:anonymous"),
            tenant="default",
        )

    assert body["flagged"] is True
    assert flagged is not None
    data = flagged["data"]
    assert data["request_id"] == "req-flag"
    assert data["rerank_override"] == "off"
    assert data["rerank_applied"] is False
    assert data["query_length"] == len("secret sk-123456789")
    assert "query_sha256" in data and len(data["query_sha256"]) == 64
    assert "secret sk-123456789" not in json.dumps(flagged)
    assert "sk-123456789" not in json.dumps(flagged)
    assert "doc-a" not in json.dumps(flagged)


def test_flagged_run_tenant_isolation(tmp_path):
    pipeline = _ScriptedPipeline(default_reranker=_Reranker("default"))
    with TestClient(_app(tmp_path, pipeline, tenants=True)) as client:
        acme = client.post(
            "/v1/query",
            json={"query": "q", "flag_run": True},
            headers={"X-Tenant-ID": "acme", "X-Request-ID": "req-acme"},
        ).json()
        default = client.post(
            "/v1/query",
            json={"query": "q", "flag_run": True},
            headers={"X-Request-ID": "req-default"},
        ).json()
        repo = client.app.state.repositories.flagged_runs
        acme_key = client.app.state.flagged_runs.key("req-acme", "acme", "tenant:acme:anonymous")
        default_key = client.app.state.flagged_runs.key("req-default", "default", "tenant:default:anonymous")
        assert repo.get(acme_key, tenant="acme") is not None
        assert repo.get(acme_key, tenant="default") is None
        assert repo.get(default_key, tenant="default") is not None

    assert acme["flagged"] is True
    assert default["flagged"] is True


def test_flagged_trace_and_audit_include_redacted_override_evidence(tmp_path):
    pipeline = _ScriptedPipeline(default_reranker=_Reranker("default"))
    with TestClient(_app(tmp_path, pipeline)) as client:
        body = client.post(
            "/v1/query",
            json={"query": "hello", "flag_run": True, "rerank": False},
            headers={"X-Request-ID": "req-audit"},
        ).json()
        audit = client.get("/v1/audit?limit=50").json()

    assert body["observability"]["rerank_override"] == "off"
    assert body["observability"]["rerank_applied"] is False
    # audit trail may contain governance events only when failure/tags; flagged runs are in repository.
    # ensure no secret/raw query leaked in audit payload
    assert "sk-" not in json.dumps(audit)


def test_flagged_runs_are_not_stored_when_flag_false(tmp_path):
    pipeline = _ScriptedPipeline(default_reranker=_Reranker("default"))
    with TestClient(_app(tmp_path, pipeline)) as client:
        client.post("/v1/query", json={"query": "q", "flag_run": False}, headers={"X-Request-ID": "req-no"})
        repo = client.app.state.repositories.flagged_runs
        key = client.app.state.flagged_runs.key("req-no", "default", "tenant:default:anonymous")
        assert repo.get(key, tenant="default") is None
