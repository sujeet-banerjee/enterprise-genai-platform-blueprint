"""Tests for issue #300: per-tenant API keys and unified authentication."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from core.repositories import build_repositories
from core.services.access_control import AccessController
from core.services.api_keys import ApiKeyError, ApiKeySettings, TenantApiKeyService

REPO_BASE = Path(__file__).resolve().parents[1]
REPO_PROMPT = REPO_BASE / "config" / "prompt_config.yaml"
HMAC_SECRET = "api-key-hmac-secret-0123456789abcdef"
JWT_SECRET = "jwt-secret-0123456789abcdef"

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
    capabilities: [query, batch, evaluate, experiment, rebuild, introspect, governance, audit]
  analyst:
    capabilities: [query, introspect]
  viewer:
    capabilities: [query, introspect]
api_keys:
  admin-key: admin
"""

TENANTS_YAML = """
enabled: true
default_tenant: default
tenants:
  default:
    workspace: default
    app: platform
  tenant-a:
    workspace: ws-a
    app: app-a
  tenant-b:
    workspace: ws-b
    app: app-b
header_override:
  roles: [admin]
  api_keys: []
"""

PERSISTENCE_YAML = """
backend: memory
max_entries: 1000
repositories:
  enabled: true
  mode: shared
"""

AUDIT_YAML = """
enabled: true
path: ""
max_entries: 200
"""

OBSERVABILITY_YAML = """
log_level: INFO
redact_sensitive_data: true
"""

API_ENABLED_YAML = """
require_api_key: false
api_key: ""
api_keys:
  enabled: true
  hmac_secret_env: TEST_HMAC_SECRET
  key_prefix: gak_
  default_roles: []
  max_page_size: 50
allow_rebuild: true
"""

API_DISABLED_YAML = """
require_api_key: false
api_key: ""
api_keys:
  enabled: false
  hmac_secret_env: TEST_HMAC_SECRET
  key_prefix: gak_
  default_roles: []
  max_page_size: 50
allow_rebuild: true
"""

IDENTITY_DISABLED_YAML = """
enabled: false
"""

IDENTITY_ENABLED_YAML = """
enabled: true
issuer: https://issuer.example.test/
audience: genai-platform
algorithms: [HS256]
secret: env:JWT_SECRET
subject_claim: sub
role_claim: role
tenant_claim: tenant
"""


class _DummyPipeline:
    def run(self, query, top_k=None, raise_on_failure=None, request_id=None, **kwargs):
        return {
            "response": f"answer:{query}",
            "retrieved_docs": [],
            "retrieval_scores": [],
            "metrics": {},
            "cost": {"estimated_cost_usd": 0.0},
            "latency": {"total_ms": 0.0},
            "failure_tags": [],
            "observability": {"request_id": request_id, "status": "success"},
        }


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    api_yaml: str = API_ENABLED_YAML,
    tenants_yaml: str = TENANTS_YAML,
    identity_yaml: str = IDENTITY_DISABLED_YAML,
) -> TestClient:
    monkeypatch.setenv("TEST_HMAC_SECRET", HMAC_SECRET)
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    models = _write(tmp_path / "models.yaml", MODELS_YAML)
    retrieval = _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML)
    prompt = _write(tmp_path / "prompt_config.yaml", REPO_PROMPT.read_text(encoding="utf-8"))
    observability = _write(tmp_path / "observability.yaml", OBSERVABILITY_YAML)
    access = _write(tmp_path / "access_control.yaml", ACCESS_YAML)
    tenants = _write(tmp_path / "tenants.yaml", tenants_yaml)
    api = _write(tmp_path / "api.yaml", api_yaml)
    persistence = _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML)
    audit = _write(tmp_path / "audit.yaml", AUDIT_YAML)
    identity = _write(tmp_path / "identity.yaml", identity_yaml)
    app = create_app(
        models_config_path=models,
        retrieval_config_path=retrieval,
        prompt_config_path=prompt,
        observability_config_path=observability,
        access_control_config_path=access,
        tenants_config_path=tenants,
        api_config_path=api,
        persistence_config_path=persistence,
        audit_config_path=audit,
        identity_config_path=identity,
        pipeline_builder=lambda **_: _DummyPipeline(),
    )
    return TestClient(app)


def _service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TenantApiKeyService:
    monkeypatch.setenv("TEST_HMAC_SECRET", HMAC_SECRET)
    persistence = _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML)
    repositories = build_repositories(config_path=str(persistence))
    access = AccessController.from_config(
        {
            "enabled": True,
            "default_role": "viewer",
            "roles": {
                "admin": {
                    "capabilities": [
                        "query",
                        "batch",
                        "evaluate",
                        "experiment",
                        "rebuild",
                        "introspect",
                        "governance",
                        "audit",
                    ]
                },
                "analyst": {"capabilities": ["query", "introspect"]},
                "viewer": {"capabilities": ["query", "introspect"]},
            },
        }
    )
    return TenantApiKeyService(
        repositories.tenant_api_keys,
        ApiKeySettings(
            enabled=True,
            hmac_secret_env="TEST_HMAC_SECRET",
            key_prefix="gak_",
            max_page_size=50,
        ),
        access=access,
    )


def _create(client: TestClient, tenant: str, name: str, **payload: Any):
    body = {"name": name, **payload}
    return client.post(
        f"/v1/admin/tenants/{tenant}/api-keys",
        json=body,
        headers={"X-API-Key": "admin-key"},
    )


def _token(tenant: str = "default", role: str = "admin") -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": "user@example.test",
        "iss": "https://issuer.example.test/",
        "aud": "genai-platform",
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "role": role,
        "tenant": tenant,
    }
    return jwt.encode(claims, JWT_SECRET, algorithm="HS256")


def test_settings_default_to_disabled():
    settings = ApiKeySettings.from_config({})
    assert settings.enabled is False
    assert settings.hmac_secret_env == "GENAI_API_KEYS_HMAC_SECRET"
    assert settings.key_prefix == "gak_"


def test_create_stores_digest_but_never_the_raw_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = _service(tmp_path, monkeypatch)
    record, raw = service.create(
        "tenant-a", "ci", roles=["analyst"], created_by="admin@example.test"
    )
    stored = json.dumps(
        service.repository.store.list(prefix="tenant:apikey:"), default=str
    )
    assert raw.startswith("gak_")
    assert raw not in stored
    assert record["visible_prefix"] in stored
    assert "digest" in stored
    assert "digest" not in record


def test_authenticate_updates_last_used_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = _service(tmp_path, monkeypatch)
    _, raw = service.create("tenant-a", "ci", roles=["analyst"])
    key_id = service.list("tenant-a")[0]["key_id"]
    assert service.get("tenant-a", key_id)["last_used_at"] is None
    principal = service.authenticate(raw)
    assert principal is not None
    assert service.list("tenant-a")[0]["last_used_at"] is not None


def test_authenticate_rejects_revoked_and_expired_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = _service(tmp_path, monkeypatch)
    record, raw = service.create("tenant-a", "ci", roles=["analyst"])
    service.revoke("tenant-a", record["key_id"])
    with pytest.raises(ApiKeyError) as revoked:
        service.authenticate(raw)
    assert revoked.value.code == "revoked"

    _, expired = service.create("tenant-a", "expired", roles=["analyst"], expires_at=1.0)
    with pytest.raises(ApiKeyError) as exc:
        service.authenticate(expired)
    assert exc.value.code == "expired"


def test_create_rejects_capability_escalation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = _service(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="exceed owner permissions"):
        service.create(
            "tenant-a",
            "escalate",
            roles=["viewer"],
            capabilities=["rebuild"],
            created_by_role="viewer",
        )


def test_api_lifecycle_rotate_revoke_and_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    with _client(tmp_path, monkeypatch) as client:
        created = _create(client, "tenant-a", "ci", roles=["analyst"])
        assert created.status_code == 201
        key = created.json()["key"]
        raw = created.json()["api_key"]
        assert raw.startswith("gak_")
        assert "digest" not in created.text

        listed = client.get(
            "/v1/admin/tenants/tenant-a/api-keys", headers={"X-API-Key": "admin-key"}
        )
        assert listed.status_code == 200
        assert len(listed.json()["keys"]) == 1
        assert "digest" not in listed.text
        assert raw not in listed.text

        rotated = client.post(
            f"/v1/admin/tenants/tenant-a/api-keys/{key['key_id']}:rotate",
            json={},
            headers={"X-API-Key": "admin-key"},
        )
        assert rotated.status_code == 200
        new_raw = rotated.json()["api_key"]
        assert new_raw != raw

        assert client.post("/v1/query", json={"query": "old"}).status_code == 200
        assert client.post(
            "/v1/query", json={"query": "old"}, headers={"X-API-Key": raw}
        ).status_code == 401
        assert client.post(
            "/v1/query", json={"query": "new"}, headers={"X-API-Key": new_raw}
        ).status_code == 200

        revoked = client.delete(
            f"/v1/admin/tenants/tenant-a/api-keys/{key['key_id']}",
            headers={"X-API-Key": "admin-key"},
        )
        assert revoked.status_code == 200
        assert revoked.json()["key"]["status"] == "revoked"
        assert client.post(
            "/v1/query", json={"query": "gone"}, headers={"X-API-Key": new_raw}
        ).status_code == 401

        audit = client.get(
            "/v1/audit",
            params={"event_type": "api_key", "tenant": "tenant-a"},
            headers={"X-API-Key": "admin-key", "X-Tenant-ID": "tenant-a"},
        )
        assert audit.status_code == 200
        actions = [event["action"] for event in audit.json()["events"]]
        assert {"create", "list", "rotate", "revoke"}.issubset(actions)
        assert raw not in audit.text
        assert new_raw not in audit.text


def test_api_key_binds_tenant_and_access_reports_auth_method(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    with _client(tmp_path, monkeypatch) as client:
        created = _create(client, "tenant-a", "bound", roles=["analyst"])
        raw = created.json()["api_key"]
        headers = {"X-API-Key": raw, "X-Tenant-ID": "tenant-a"}

        query = client.post("/v1/query", json={"query": "hello"}, headers=headers)
        assert query.status_code == 200
        access = client.get("/v1/access", headers=headers)
        assert access.status_code == 200
        body = access.json()
        assert body["auth_method"] == "tenant_api_key"
        assert body["role"] == "analyst"
        assert body["tenant"]["id"] == "tenant-a"
        assert "rebuild" not in body["capabilities"]


def test_tenant_header_mismatch_is_rejected_for_tenant_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    with _client(tmp_path, monkeypatch) as client:
        raw = _create(client, "tenant-a", "bound", roles=["analyst"]).json()["api_key"]
        response = client.post(
            "/v1/query",
            json={"query": "hello"},
            headers={"X-API-Key": raw, "X-Tenant-ID": "tenant-b"},
        )
        assert response.status_code == 403
        assert "forbidden_tenant_scope" in response.json()["failure_tags"]


def test_bearer_takes_precedence_over_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    with _client(tmp_path, monkeypatch, identity_yaml=IDENTITY_ENABLED_YAML) as client:
        response = client.post(
            "/v1/query",
            json={"query": "hello"},
            headers={"Authorization": f"Bearer {_token()}", "X-API-Key": "gak_bogus"},
        )
        assert response.status_code == 200


def test_limited_key_cannot_use_admin_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    with _client(tmp_path, monkeypatch) as client:
        raw = _create(client, "tenant-a", "reader", roles=["viewer"]).json()["api_key"]
        response = client.get(
            "/v1/admin/tenants/tenant-a/api-keys", headers={"X-API-Key": raw}
        )
        assert response.status_code == 403
        assert "forbidden_rebuild" in response.json()["failure_tags"]


def test_api_keys_disabled_keep_legacy_compatibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    with _client(tmp_path, monkeypatch, api_yaml=API_DISABLED_YAML) as client:
        assert client.post("/v1/query", json={"query": "hello"}).status_code == 200
        access = client.get("/v1/access")
        assert access.status_code == 200
        assert access.json()["auth_method"] == "anonymous"
        denied = client.get(
            "/v1/admin/tenants/default/api-keys", headers={"X-API-Key": "admin-key"}
        )
        assert denied.status_code == 503
        assert denied.json()["failure_type"] == "not_ready"


def test_unknown_managed_key_prefix_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    with _client(tmp_path, monkeypatch) as client:
        response = client.post(
            "/v1/query", json={"query": "hello"}, headers={"X-API-Key": "gak_invalid"}
        )
        assert response.status_code == 401
        assert "api_key_unknown" in response.json()["failure_tags"]


def test_missing_hmac_secret_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("TEST_HMAC_SECRET", raising=False)
    persistence = _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML)
    repositories = build_repositories(config_path=str(persistence))
    with pytest.raises(ValueError, match="TEST_HMAC_SECRET"):
        TenantApiKeyService(
            repositories.tenant_api_keys,
            ApiKeySettings(
                enabled=True, hmac_secret_env="TEST_HMAC_SECRET", key_prefix="gak_"
            ),
        )
