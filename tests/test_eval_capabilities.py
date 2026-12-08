"""RBAC capability mapping for evaluation trend/alert routes (issue #320)."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app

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

ACCESS_YAML = """
enabled: true
default_role: viewer
roles:
  admin:
    capabilities: ["query", "batch", "evaluate", "experiment", "introspect", "governance", "audit"]
  analyst:
    capabilities: ["query", "evaluate", "introspect"]
  viewer:
    capabilities: ["query", "introspect"]
api_keys:
  admin-key: admin
  analyst-key: analyst
  viewer-key: viewer
"""


class _DummyPipeline:
    def run(self, query, top_k=None, raise_on_failure=None, request_id=None):
        return {
            "response": f"answer:{query}",
            "failure_tags": [],
            "cost": {"estimated_cost_usd": 0.0},
            "latency": {"total_ms": 1.0},
            "observability": {"status": "success"},
        }


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _configs(tmp_path: Path) -> dict:
    return {
        "models_config_path": _write(tmp_path / "models.yaml", MODELS_YAML),
        "retrieval_config_path": _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML),
        "prompt_config_path": REPO_PROMPT,
        "observability_config_path": _write(
            tmp_path / "observability.yaml", "redact_sensitive_data: true\n"
        ),
        "governance_config_path": _write(
            tmp_path / "governance.yaml", "enabled: false\n"
        ),
        "api_config_path": _write(
            tmp_path / "api.yaml",
            "require_api_key: false\napi_key: \"\"\nallow_rebuild: false\n"
            "history_max_runs: 1000\ntrace_store_max: 500\nmax_batch_size: 25\n",
        ),
        "audit_config_path": _write(tmp_path / "audit.yaml", "enabled: false\n"),
        "access_control_config_path": _write(
            tmp_path / "access_control.yaml", ACCESS_YAML
        ),
    }


def _client(tmp_path: Path) -> TestClient:
    def builder(**_ignored):
        return _DummyPipeline()

    return TestClient(create_app(pipeline_builder=builder, **_configs(tmp_path)))


def _headers(key: str) -> dict:
    return {"X-API-Key": key}


def test_admin_can_read_eval_trends(tmp_path):
    with _client(tmp_path) as client:
        response = client.get("/v1/eval/trends", headers=_headers("admin-key"))
    assert response.status_code == 200
    assert "series" in response.json()


def test_analyst_can_read_eval_trends(tmp_path):
    with _client(tmp_path) as client:
        response = client.get("/v1/eval/trends", headers=_headers("analyst-key"))
    assert response.status_code == 200


def test_viewer_is_denied_eval_trends(tmp_path):
    with _client(tmp_path) as client:
        response = client.get("/v1/eval/trends", headers=_headers("viewer-key"))
    assert response.status_code == 403
    assert response.json()["failure_type"] == "forbidden"
    assert response.json()["failure_tags"] == ["forbidden_evaluate"]


def test_admin_and_analyst_can_read_eval_alerts(tmp_path):
    with _client(tmp_path) as client:
        admin = client.get("/v1/eval/alerts", headers=_headers("admin-key"))
        analyst = client.get("/v1/eval/alerts", headers=_headers("analyst-key"))
    assert admin.status_code == 200
    assert analyst.status_code == 200
    assert "alerts" in admin.json()


def test_viewer_is_denied_eval_alerts(tmp_path):
    with _client(tmp_path) as client:
        response = client.get("/v1/eval/alerts", headers=_headers("viewer-key"))
    assert response.status_code == 403
    assert response.json()["failure_tags"] == ["forbidden_evaluate"]


def test_future_eval_children_are_capability_gated(tmp_path):
    with _client(tmp_path) as client:
        denied = client.get("/v1/eval/future-report", headers=_headers("viewer-key"))
        allowed = client.get("/v1/eval/future-report", headers=_headers("analyst-key"))
    assert denied.status_code == 403
    assert denied.json()["failure_tags"] == ["forbidden_evaluate"]
    assert allowed.status_code == 404


def test_existing_mapped_routes_are_not_regressed(tmp_path):
    with _client(tmp_path) as client:
        query = client.post(
            "/v1/query", json={"query": "hi"}, headers=_headers("viewer-key")
        )
        models = client.get("/v1/models", headers=_headers("viewer-key"))
        audit = client.get("/v1/audit", headers=_headers("viewer-key"))
        admin_audit = client.get("/v1/audit", headers=_headers("admin-key"))
    assert query.status_code == 200
    assert models.status_code == 200
    assert audit.status_code == 403
    assert audit.json()["failure_tags"] == ["forbidden_audit"]
    assert admin_audit.status_code == 200


def test_openapi_lists_eval_routes(tmp_path):
    with _client(tmp_path) as client:
        paths = client.get("/openapi.json").json()["paths"]
    assert "/v1/eval/trends" in paths
    assert "/v1/eval/alerts" in paths


def test_docs_matrix_records_eval_capability():
    docs = (REPO_BASE / "docs" / "ux-and-api.md").read_text(encoding="utf-8")
    trends_row = next(line for line in docs.splitlines() if line.startswith("| 11a |"))
    alerts_row = next(line for line in docs.splitlines() if line.startswith("| 11b |"))
    assert "`GET /v1/eval/trends`" in trends_row and "RBAC `evaluate`" in trends_row
    assert "`GET /v1/eval/alerts`" in alerts_row and "RBAC `evaluate`" in alerts_row
