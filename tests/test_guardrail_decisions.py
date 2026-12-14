"""Tests for issue #313: bounded per-guardrail decision history."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.ops_api import RunHistory
from core.services.observability import SensitiveDataRedactor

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


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _configs(tmp_path: Path, *, tenancy: bool = False, max_decisions: int = 2) -> dict:
    api = f"""
require_api_key: false
history_max_runs: 20
trace_store_max: 20
guardrail_history:
  max_decisions: {max_decisions}
  page_size_max: 2
"""
    paths = {
        "models_config_path": _write(tmp_path / "models.yaml", MODELS_YAML),
        "retrieval_config_path": _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML),
        "prompt_config_path": REPO_PROMPT,
        "observability_config_path": _write(
            tmp_path / "observability.yaml",
            "log_level: INFO\nredact_sensitive_data: true\n"
            "sensitive_patterns:\n  - 'sk-[A-Za-z0-9-]+'\n",
        ),
        "api_config_path": _write(tmp_path / "api.yaml", api),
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
    decisions: list[dict] | None = None,
    *,
    cache_hit: bool = False,
) -> dict:
    return {
        "observability": {"llm_model": "dummy"},
        "cost": {"estimated_cost_usd": 0.01},
        "latency": {"total_ms": 10.0},
        "cache_hit": cache_hit,
        "guardrail_decisions": decisions or [],
    }


def _seed(
    history: RunHistory,
    request_id: str,
    *,
    timestamp: float = BASE_TS,
    tenant: str = "acme",
    decisions: list[dict] | None = None,
    cache_hit: bool = False,
) -> None:
    history.record(
        request_id,
        _result(decisions, cache_hit=cache_hit),
        tenant=tenant,
        attribution={
            "tenant": tenant,
            "workspace": "ws",
            "app": "app",
            "user": "alice",
            "cost_center": "cc",
        },
        timestamp=timestamp,
    )


def _decision(
    *,
    guardrail: str = "injection",
    decision: str = "allow",
    stage: str = "input",
    labels: list[str] | None = None,
    reason: str | None = None,
) -> dict:
    return {
        "guardrail": guardrail,
        "decision": decision,
        "stage": stage,
        "labels": labels or [],
        "reason": reason,
    }


def _client(tmp_path: Path, **kwargs):
    app = create_app(**_configs(tmp_path, **kwargs))
    return app, TestClient(app)


def test_decision_history_filters_and_paginates(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        history = client.app.state.history
        _seed(
            history,
            "r1",
            timestamp=BASE_TS,
            decisions=[_decision(guardrail="injection", decision="allow")],
        )
        _seed(
            history,
            "r2",
            timestamp=BASE_TS + 1,
            decisions=[
                _decision(guardrail="pii", decision="redact", stage="output"),
                _decision(guardrail="deny_list", decision="block", stage="output"),
            ],
        )
        _seed(
            history,
            "r3",
            timestamp=BASE_TS + 2,
            decisions=[_decision(guardrail="pii", decision="block", stage="input")],
        )

        body = client.get(
            "/v1/guardrails/decisions",
            params={"until": BASE_TS + 10, "page": 1, "page_size": 2},
        ).json()
        assert body["total"] == 2
        assert body["page"] == 1
        assert body["page_size"] == 2
        assert body["pages"] == 1
        assert body["has_more"] is False
        assert [item["request_id"] for item in body["decisions"]] == ["r3", "r2"]

        by_request = client.get(
            "/v1/guardrails/decisions", params={"request_id": "r2"}
        ).json()
        assert by_request["total"] == 2
        assert {item["guardrail"] for item in by_request["decisions"]} == {
            "pii",
            "deny_list",
        }

        by_outcome = client.get(
            "/v1/guardrails/decisions",
            params={"decision": "block", "stage": "output"},
        ).json()
        assert by_outcome["total"] == 1
        assert by_outcome["decisions"][0]["guardrail"] == "deny_list"


def test_decision_history_redacts_labels_and_reason(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        _seed(
            client.app.state.history,
            "secret-run",
            decisions=[
                _decision(
                    decision="block",
                    labels=["pii:email", "sk-secret-token"],
                    reason="blocked because sk-secret-token was supplied",
                )
            ],
        )
        response = client.get("/v1/guardrails/decisions")
        assert response.status_code == 200
        assert "sk-secret-token" not in response.text
        item = response.json()["decisions"][0]
        assert item["labels"] == ["pii:email", "[REDACTED]"]
        assert "sk-secret-token" not in item["reason"]
        assert "[REDACTED]" in item["reason"]


def test_cache_hit_decisions_are_marked_replayed_and_excluded_from_metrics():
    history = RunHistory(
        max_runs=10,
        max_decisions=10,
        redactor=SensitiveDataRedactor(patterns=["sk-[A-Za-z0-9-]+"]),
    )
    _seed(
        history,
        "cached",
        decisions=[_decision(decision="block", labels=["pii:email"])],
        cache_hit=True,
    )

    body = history.guardrail_decisions("acme")
    assert body["total"] == 1
    assert body["decisions"][0]["replayed"] is True
    assert body["decisions"][0]["decision"] == "block"

    metrics = history.metrics("acme")
    assert metrics["guardrails"]["total_decisions"] == 0
    assert metrics["guardrails"]["total_blocks"] == 0


def test_decision_store_is_bounded_by_config():
    history = RunHistory(
        max_runs=10,
        max_decisions=2,
        redactor=SensitiveDataRedactor(),
    )
    for index in range(4):
        _seed(
            history,
            f"r{index}",
            timestamp=BASE_TS + index,
            decisions=[_decision()],
        )
    body = history.guardrail_decisions("acme")
    assert body["total"] == 2
    assert [item["request_id"] for item in body["decisions"]] == ["r3", "r2"]


def test_decision_history_is_tenant_scoped(tmp_path: Path):
    app, client = _client(tmp_path, tenancy=True)
    with client:
        history = client.app.state.history
        _seed(history, "acme-run", tenant="acme", decisions=[_decision()])
        _seed(history, "beta-run", tenant="beta", decisions=[_decision()])

        response = client.get(
            "/v1/guardrails/decisions", headers={"X-Tenant-ID": "acme"}
        )
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 1
        assert body["decisions"][0]["request_id"] == "acme-run"

        forbidden = client.get(
            "/v1/guardrails/decisions",
            params={"tenant": "beta"},
            headers={"X-Tenant-ID": "acme"},
        )
        assert forbidden.status_code == 403
        assert forbidden.json()["failure_tags"] == ["forbidden_tenant_scope"]


def test_decision_history_rejects_invalid_params(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        assert (
            client.get("/v1/guardrails/decisions", params={"page": 0}).json()[
                "failure_tags"
            ]
            == ["invalid_pagination"]
        )
        assert (
            client.get("/v1/guardrails/decisions", params={"page_size": 99}).json()[
                "failure_tags"
            ]
            == ["invalid_pagination"]
        )
        assert (
            client.get(
                "/v1/guardrails/decisions", params={"decision": "drop"}
            ).json()["failure_tags"]
            == ["invalid_decision"]
        )
        assert (
            client.get(
                "/v1/guardrails/decisions", params={"since": "not-a-date"}
            ).json()["failure_tags"]
            == ["invalid_time_filter"]
        )
        assert (
            client.get(
                "/v1/guardrails/decisions",
                params={"since": BASE_TS + 1, "until": BASE_TS},
            ).json()["failure_tags"]
            == ["invalid_time_filter"]
        )


def test_decision_history_disabled_mode_is_empty(tmp_path: Path):
    app, client = _client(tmp_path, max_decisions=0)
    with client:
        _seed(client.app.state.history, "r1", decisions=[_decision()])
        response = client.get("/v1/guardrails/decisions")
        assert response.status_code == 200
        assert response.json()["total"] == 0
        assert response.json()["decisions"] == []


def test_decision_history_openapi_contract(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        spec = client.get("/openapi.json").json()
        assert "/v1/guardrails/decisions" in spec["paths"]
        operation = spec["paths"]["/v1/guardrails/decisions"]["get"]
        assert "200" in operation["responses"]
        assert any(
            "GuardrailDecisionRecord" in ref
            for ref in str(spec.get("components", {})).split()
        ) or "GuardrailDecisionRecord" in str(spec)


def test_decision_history_unknown_filters_return_empty(tmp_path: Path):
    app, client = _client(tmp_path)
    with client:
        _seed(client.app.state.history, "r1", decisions=[_decision()])
        body = client.get(
            "/v1/guardrails/decisions",
            params={"guardrail": "does-not-exist", "request_id": "missing"},
        ).json()
        assert body["total"] == 0
        assert body["pages"] == 0


def test_single_run_history_is_capped_per_run():
    history = RunHistory(
        max_runs=10,
        max_decisions=2,
        decision_page_size_max=10,
        redactor=SensitiveDataRedactor(),
    )
    _seed(
        history,
        "multi",
        decisions=[
            _decision(guardrail="injection", decision="allow"),
            _decision(guardrail="pii", decision="redact"),
            _decision(guardrail="deny_list", decision="block"),
        ],
    )
    body = history.guardrail_decisions("acme")
    assert body["total"] == 2
    assert [item["guardrail"] for item in body["decisions"]] == [
        "pii",
        "injection",
    ]
