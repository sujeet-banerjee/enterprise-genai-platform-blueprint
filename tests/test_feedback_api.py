"""Tests for the public console feedback API (issue #319)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from core.services.feedback import FeedbackService, FeedbackSettings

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


def _api_yaml(*, max_comment_chars: int = 2000, enabled: bool = True) -> str:
    return (
        "require_api_key: false\n"
        "allow_rebuild: false\n"
        "history_max_runs: 50\n"
        "trace_store_max: 50\n"
        "feedback:\n"
        f"  enabled: {'true' if enabled else 'false'}\n"
        "  categories: [general, bug, feature, safety, other]\n"
        f"  max_comment_chars: {max_comment_chars}\n"
        "  max_screen_chars: 20\n"
        "  max_request_id_chars: 30\n"
        "  default_page_size: 5\n"
        "  page_size_max: 10\n"
    )


def _configs(
    tmp_path: Path,
    *,
    tenancy: bool = False,
    max_comment_chars: int = 2000,
    enabled: bool = True,
) -> dict:
    paths = {
        "models_config_path": _write(tmp_path / "models.yaml", MODELS_YAML),
        "retrieval_config_path": _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML),
        "prompt_config_path": REPO_PROMPT,
        "observability_config_path": _write(
            tmp_path / "observability.yaml",
            "log_level: INFO\nredact_sensitive_data: true\n"
            "sensitive_patterns:\n  - 'sk-[A-Za-z0-9-]+'\n",
        ),
        "api_config_path": _write(
            tmp_path / "api.yaml",
            _api_yaml(max_comment_chars=max_comment_chars, enabled=enabled),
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


def _client(tmp_path: Path, **overrides) -> TestClient:
    client = TestClient(create_app(**_configs(tmp_path, **overrides)))
    client.__enter__()
    return client


def _submit(client: TestClient, **kwargs):
    headers = kwargs.pop("headers", None)
    return client.post("/v1/feedback", json=kwargs, headers=headers)


# -- service unit ---------------------------------------------------------


def test_service_bounds_and_redacts_without_repository():
    service = FeedbackService(
        None,
        settings=FeedbackSettings(max_comment_chars=12, categories=("general",)),
    )
    item = service.submit(
        category="general",
        comment="token sk-secret-123456789",
        screen="x" * 500,
        request_id="req-1$bad",
        rating=4,
    )
    assert "sk-secret" not in item["comment"]
    assert len(item["comment"]) <= 12
    assert len(item["screen"]) <= service.settings.max_screen_chars
    assert item["request_id"] == "req-1bad"
    assert service.summary()["average_rating"] == 4.0


def test_service_rejects_unknown_category_and_disabled_capture():
    service = FeedbackService(None, settings=FeedbackSettings())
    try:
        service.submit(category="nope")
    except Exception as exc:
        assert getattr(exc, "tag", "") == "feedback_invalid"
    else:  # pragma: no cover - defensive
        raise AssertionError("expected feedback error")
    disabled = FeedbackService(None, settings=FeedbackSettings(enabled=False))
    try:
        disabled.submit(category="general")
    except Exception as exc:
        assert getattr(exc, "tag", "") == "feedback_disabled"
        assert getattr(exc, "status", 0) == 503
    else:  # pragma: no cover - defensive
        raise AssertionError("expected disabled error")


# -- API ------------------------------------------------------------------


def test_submit_list_and_summary(tmp_path):
    client = _client(tmp_path)
    headers = {"X-Client-Session": "session-a"}
    first = _submit(
        client,
        category="bug",
        rating=2,
        screen="Query Studio",
        comment="answer was stale",
        request_id="req-abc",
        headers=headers,
    )
    assert first.status_code == 200, first.text
    item = first.json()["item"]
    assert item["category"] == "bug"
    assert item["rating"] == 2
    assert item["request_id"] == "req-abc"
    assert item["tenant"] == "default"
    _submit(client, category="general", rating=4, headers=headers)

    listed = client.get("/v1/feedback", headers=headers).json()
    assert listed["total"] == 2
    assert listed["page"] == 1
    assert len(listed["items"]) == 2

    summary = client.get("/v1/feedback/summary", headers=headers).json()
    assert summary["total"] == 2
    assert summary["ratings_count"] == 2
    assert summary["average_rating"] == 3.0
    assert summary["by_category"] == {"bug": 1, "general": 1}


def test_list_filters_and_pagination_bounds(tmp_path):
    client = _client(tmp_path)
    headers = {"X-Client-Session": "session-b"}
    for index in range(7):
        resp = _submit(
            client,
            category="general" if index % 2 else "bug",
            screen="Traces" if index < 3 else "Review",
            request_id=f"req-{index}",
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
    page = client.get(
        "/v1/feedback?category=bug&page=1&page_size=2", headers=headers
    ).json()
    assert page["total"] == 4
    assert len(page["items"]) == 2
    assert page["has_more"] is True
    assert all(row["category"] == "bug" for row in page["items"])
    by_request = client.get(
        "/v1/feedback?request_id=req-3", headers=headers
    ).json()
    assert by_request["total"] == 1
    too_big = client.get("/v1/feedback?page_size=11", headers=headers)
    assert too_big.status_code == 400
    assert too_big.json()["failure_type"] == "invalid_request"


def test_comment_is_redacted_and_truncated(tmp_path):
    client = _client(tmp_path, max_comment_chars=16)
    resp = _submit(
        client,
        category="safety",
        comment="leaked sk-private-token-999 and more text",
        headers={"X-Client-Session": "session-c"},
    )
    assert resp.status_code == 200, resp.text
    comment = resp.json()["item"]["comment"]
    assert "sk-private-token-999" not in comment
    assert len(comment) <= 16
    listed = client.get(
        "/v1/feedback", headers={"X-Client-Session": "session-c"}
    ).text
    assert "sk-private-token-999" not in listed


def test_owner_isolation(tmp_path):
    client = _client(tmp_path)
    _submit(
        client,
        category="general",
        comment="owner-a note",
        headers={"X-Client-Session": "session-a"},
    )
    other = client.get(
        "/v1/feedback", headers={"X-Client-Session": "session-b"}
    ).json()
    assert other["total"] == 0
    mirror = client.get("/v1/feedback/summary", headers={"X-Client-Session": "session-b"})
    assert mirror.json()["total"] == 0


def test_tenant_isolation(tmp_path):
    client = _client(tmp_path, tenancy=True)
    acme = {"X-Client-Session": "same", "X-Tenant-ID": "acme"}
    beta = {"X-Client-Session": "same", "X-Tenant-ID": "beta"}
    _submit(client, category="general", comment="acme only", headers=acme)
    assert client.get("/v1/feedback", headers=acme).json()["total"] == 1
    beta_rows = client.get("/v1/feedback", headers=beta).json()
    assert beta_rows["total"] == 0


def test_invalid_category_and_rating(tmp_path):
    client = _client(tmp_path)
    bad = _submit(client, category="unknown", headers={"X-Client-Session": "s"})
    assert bad.status_code == 400
    body = bad.json()
    assert body["failure_type"] == "invalid_request"
    assert "feedback_invalid" in body["failure_tags"]
    rating = _submit(
        client, category="bug", rating=6, headers={"X-Client-Session": "s"}
    )
    assert rating.status_code == 422


def test_disabled_feedback_returns_service_unavailable(tmp_path):
    client = _client(tmp_path, enabled=False)
    resp = _submit(client, category="general", headers={"X-Client-Session": "s"})
    assert resp.status_code == 503
    assert resp.json()["failure_type"] == "not_ready"
    assert "feedback_disabled" in resp.json()["failure_tags"]


def test_no_raw_payload_leakage_in_summary(tmp_path):
    client = _client(tmp_path)
    marker = "query-marker-4b1d"
    _submit(
        client,
        category="bug",
        comment=f"the query {marker} failed",
        headers={"X-Client-Session": "s"},
    )
    summary = client.get("/v1/feedback/summary", headers={"X-Client-Session": "s"})
    assert marker not in summary.text
    assert set(summary.json()["by_category"]) == {"bug"}


def test_openapi_and_contract_expose_feedback_paths(tmp_path):
    client = _client(tmp_path)
    paths = client.get("/openapi.json").json()["paths"]
    assert "/v1/feedback" in paths
    assert "/v1/feedback/summary" in paths
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    for name in (
        "FeedbackSubmitRequest",
        "FeedbackSubmitResponse",
        "FeedbackRecord",
        "FeedbackListResponse",
        "FeedbackSummaryResponse",
    ):
        assert name in schemas


def test_redaction_config_is_used_for_comments(tmp_path):
    client = _client(tmp_path)
    resp = _submit(
        client,
        category="general",
        comment="token sk-env-secret-42 here",
        headers={"X-Client-Session": "s"},
    )
    assert "sk-env-secret-42" not in resp.text
    assert "[REDACTED]" in resp.json()["item"]["comment"]