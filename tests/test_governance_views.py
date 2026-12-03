"""Tests for issue #312: filterable governance views, CSV export and model series.

Acceptance covered here:
- ``/v1/governance/status``, ``/v1/metrics`` and ``/v1/attribution`` honor
  ``window_seconds``/``since``/``until``/``app``/``user``/``model`` filters
  while keeping their previous payload shape when no filters are supplied,
- rolling windows are clamped by ``api.metrics.window_max_seconds``,
- ``GET /v1/governance/export.csv`` is bounded, redacted and formula-safe,
- ``GET /v1/metrics/models`` returns per-model totals plus a bounded series,
- invalid time filters return standard 400 envelopes,
- tenant scoping and OpenAPI contracts remain intact.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

REPO_BASE = Path(__file__).resolve().parents[1]
REPO_PROMPT = REPO_BASE / "config" / "prompt_config.yaml"
BASE_TS = 1_700_000_000.0

MODELS_YAML = """
active_model: dummy
active_embedding_model: emb-a
models:
  dummy:
    provider: dummy
    context_window: 4096
  other:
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
guardrails:
  max_query_chars: 8000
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

API_YAML = """
require_api_key: false
allow_rebuild: false
history_max_runs: 100
trace_store_max: 100
metrics:
  window_max_seconds: 600
  export_max_rows: 2
  series_bucket_seconds: 60
  series_max_points: 3
  series_max_models: 2
"""


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _configs(tmp_path: Path, *, tenancy: bool = False) -> dict:
    paths = {
        "models_config_path": _write(tmp_path / "models.yaml", MODELS_YAML),
        "retrieval_config_path": _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML),
        "prompt_config_path": REPO_PROMPT,
        "observability_config_path": _write(
            tmp_path / "observability.yaml",
            "log_level: INFO\nredact_sensitive_data: true\n"
            "sensitive_patterns:\n  - 'sk-[A-Za-z0-9]+'\n",
        ),
        "api_config_path": _write(tmp_path / "api.yaml", API_YAML),
        "persistence_config_path": _write(
            tmp_path / "persistence.yaml", "backend: memory\n"
        ),
    }
    if tenancy:
        paths["tenants_config_path"] = _write(
            tmp_path / "tenants.yaml", TENANTS_YAML
        )
    return paths


def _result(
    model: str = "dummy",
    *,
    cost: float = 0.01,
    total_ms: float = 10.0,
    success: bool = True,
) -> dict:
    result = {
        "observability": {
            "llm_model": model,
            "stages": [
                {
                    "name": "llm_generation",
                    "start_ms": 0.0,
                    "duration_ms": 1.0,
                    "share_pct": 100.0,
                    "status": "success",
                }
            ],
        },
        "cost": {"estimated_cost_usd": cost},
        "latency": {"llm_generation_ms": total_ms, "total_ms": total_ms},
        "cache_hit": False,
    }
    if not success:
        result["failure_type"] = "unknown_failure"
        result["failure_tags"] = ["sample_failure"]
    return result


def _seed(
    history,
    request_id: str,
    *,
    timestamp: float,
    tenant: str = "acme",
    app: str = "app-a",
    user: str = "alice",
    model: str = "dummy",
    cost: float = 0.01,
    total_ms: float = 10.0,
    success: bool = True,
) -> None:
    history.record(
        request_id,
        _result(model, cost=cost, total_ms=total_ms, success=success),
        tenant=tenant,
        attribution={
            "tenant": tenant,
            "workspace": "ws",
            "app": app,
            "user": user,
            "cost_center": "cc",
        },
        timestamp=timestamp,
    )


def _client(tmp_path: Path, **kwargs):
    app = create_app(**_configs(tmp_path, **kwargs))
    return app, TestClient(app)


# -- governance status ----------------------------------------------------


def test_governance_status_window_filter_and_echo(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        history = client.app.state.history
        _seed(history, "old", timestamp=BASE_TS - 1000)
        _seed(history, "new", timestamp=BASE_TS - 10)

        response = client.get(
            "/v1/governance/status",
            params={"window_seconds": 300, "until": BASE_TS},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["window"]["requests"] == 1
        assert body["window_seconds"] == pytest.approx(300.0)
        assert body["since"] == pytest.approx(BASE_TS - 300)
        assert body["until"] == pytest.approx(BASE_TS)

        unfiltered = client.get("/v1/governance/status").json()
        assert unfiltered["window"]["requests"] == 2
        assert unfiltered["window_seconds"] is None


def test_governance_status_window_is_clamped(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        _seed(client.app.state.history, "old", timestamp=BASE_TS - 500)
        _seed(client.app.state.history, "new", timestamp=BASE_TS)
        body = client.get(
            "/v1/governance/status",
            params={"window_seconds": 999999, "until": BASE_TS},
        ).json()
        assert body["window_seconds"] == pytest.approx(600.0)
        assert body["since"] == pytest.approx(BASE_TS - 600)


def test_governance_status_app_user_model_filters(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        history = client.app.state.history
        _seed(history, "a", timestamp=BASE_TS, app="app-a", user="alice", model="dummy")
        _seed(history, "b", timestamp=BASE_TS, app="app-b", user="bob", model="other")
        _seed(history, "c", timestamp=BASE_TS, app="app-a", user="bob", model="other")

        body = client.get(
            "/v1/governance/status",
            params={"app": "app-a", "until": BASE_TS},
        ).json()
        assert body["window"]["requests"] == 2
        assert body["app"] == "app-a"

        body = client.get(
            "/v1/governance/status",
            params={"user": "bob", "model": "other", "until": BASE_TS},
        ).json()
        assert body["window"]["requests"] == 2
        assert body["user"] == "bob"
        assert body["model"] == "other"


# -- metrics --------------------------------------------------------------


def test_metrics_filters_and_backward_compatibility(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        history = client.app.state.history
        _seed(history, "a", timestamp=BASE_TS, model="dummy")
        _seed(history, "b", timestamp=BASE_TS, model="other", success=False)

        legacy = client.get("/v1/metrics").json()
        assert legacy["total_runs"] == 2
        assert legacy["failure_count"] == 1
        assert legacy["window_seconds"] is None
        assert legacy["filters"] == {}

        filtered = client.get(
            "/v1/metrics", params={"model": "dummy", "until": BASE_TS}
        ).json()
        assert filtered["total_runs"] == 1
        assert filtered["failure_count"] == 0
        assert filtered["filters"] == {"model": "dummy"}
        assert filtered["until"] == pytest.approx(BASE_TS)


def test_attribution_filters_by_app_and_user(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        history = client.app.state.history
        _seed(history, "a", timestamp=BASE_TS, app="app-a", user="alice", cost=0.5)
        _seed(history, "b", timestamp=BASE_TS, app="app-b", user="bob", cost=1.5)
        _seed(history, "c", timestamp=BASE_TS, app="app-a", user="bob", cost=0.25)

        body = client.get(
            "/v1/attribution",
            params={"app": "app-a", "until": BASE_TS},
        ).json()
        assert body["total_requests"] == 2
        assert body["total_cost_usd"] == pytest.approx(0.75)
        assert set(body["by_user"]) == {"alice", "bob"}

        body = client.get(
            "/v1/attribution",
            params={"user": "bob", "until": BASE_TS},
        ).json()
        assert body["user"] == "bob"
        assert body["total_requests"] == 2
        assert body["total_cost_usd"] == pytest.approx(1.75)


def test_metrics_models_series_is_bounded(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        history = client.app.state.history
        for index in range(5):
            _seed(
                history,
                f"r{index}",
                timestamp=BASE_TS - (4 - index) * 60,
                model="dummy",
                cost=0.1,
            )
        body = client.get("/v1/metrics/models", params={"until": BASE_TS}).json()
        assert len(body["models"]) == 1
        entry = body["models"][0]
        assert entry["model"] == "dummy"
        assert entry["requests"] == 5
        assert entry["cost_usd"] == pytest.approx(0.5)
        assert entry["latency_ms"]["mean"] == pytest.approx(10.0)
        assert len(entry["series"]) <= 3
        assert body["max_points"] == 3
        assert body["bucket_seconds"] >= 60.0


def test_metrics_models_respects_max_models(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        history = client.app.state.history
        _seed(history, "a", timestamp=BASE_TS, model="m1", cost=0.01)
        _seed(history, "b", timestamp=BASE_TS, model="m2", cost=1.0)
        _seed(history, "c", timestamp=BASE_TS, model="m3", cost=5.0)
        body = client.get("/v1/metrics/models", params={"until": BASE_TS}).json()
        assert len(body["models"]) == 2
        assert [entry["model"] for entry in body["models"]] == ["m3", "m2"]


def test_metrics_models_rejects_invalid_bucket(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        response = client.get("/v1/metrics/models", params={"bucket_seconds": 0})
        assert response.status_code == 400
        assert response.json()["failure_tags"] == ["invalid_bucket"]


# -- CSV export -----------------------------------------------------------


def test_export_csv_is_bounded_redacted_and_formula_safe(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        history = client.app.state.history
        _seed(history, "=cmd", timestamp=BASE_TS - 20)
        _seed(history, "sk-secret-token", timestamp=BASE_TS - 10)

        response = client.get(
            "/v1/governance/export.csv",
            params={"window_seconds": 120, "until": BASE_TS},
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert "attachment" in response.headers["content-disposition"]
        assert response.headers["x-request-id"]

        rows = list(csv.reader(io.StringIO(response.text)))
        header, *data = rows
        assert header[0] == "request_id"
        assert len(data) == 2  # export_max_rows
        assert data[0][0].startswith("'")  # formula-safe prefix is preserved
        assert data[0][0].lstrip("'") == "=cmd"
        assert "sk-secret-token" not in response.text
        assert "REDACTED" in response.text


def test_export_csv_is_tenant_scoped(tmp_path: Path):
    app, client = _client(tmp_path, tenancy=True)
    with client:
        history = client.app.state.history
        _seed(history, "acme", timestamp=BASE_TS, tenant="acme")
        _seed(history, "beta", timestamp=BASE_TS, tenant="beta")

        response = client.get(
            "/v1/governance/export.csv",
            params={"tenant": "acme", "until": BASE_TS},
            headers={"X-Tenant-ID": "acme"},
        )
        assert response.status_code == 200
        assert "acme" in response.text
        assert "beta" not in response.text

        forbidden = client.get(
            "/v1/governance/export.csv",
            params={"tenant": "beta", "until": BASE_TS},
            headers={"X-Tenant-ID": "acme"},
        )
        assert forbidden.status_code == 403
        assert forbidden.json()["failure_tags"] == ["forbidden_tenant_scope"]


# -- validation + contract ------------------------------------------------


def test_invalid_time_filters_return_400(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        bad_time = client.get("/v1/governance/status", params={"since": "nope"})
        assert bad_time.status_code == 400
        assert bad_time.json()["failure_tags"] == ["invalid_time_filter"]

        bad_window = client.get("/v1/metrics", params={"window_seconds": -1})
        assert bad_window.status_code == 400
        assert bad_window.json()["failure_tags"] == ["invalid_window"]

        reversed_range = client.get(
            "/v1/metrics/models",
            params={"since": BASE_TS, "until": BASE_TS - 60},
        )
        assert reversed_range.status_code == 400
        assert reversed_range.json()["failure_tags"] == ["invalid_time_filter"]


def test_openapi_includes_new_governance_views(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        spec = client.get("/openapi.json").json()
        assert "/v1/metrics/models" in spec["paths"]
        assert "/v1/governance/export.csv" in spec["paths"]
        models_path = spec["paths"]["/v1/metrics/models"]["get"]
        assert "200" in models_path["responses"]
