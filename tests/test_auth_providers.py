"""Tests for issue #299: config-driven identity provider registry."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import jwt
import pytest
from fastapi.testclient import TestClient

from app.introspection import IntrospectionService
from app.main import create_app
from core.repositories import build_repositories
from core.services.auth_providers import (
    AuthProviderError,
    AuthProviderRegistry,
    RepositoryScimDirectory,
)
from core.services.identity import IdentityResolver, JwtVerifier

REPO_BASE = Path(__file__).resolve().parents[1]
REPO_PROMPT = REPO_BASE / "config" / "prompt_config.yaml"
SECRET = "unit-test-secret-value-0123456789abcdef"
ISSUER = "https://idp.example.test/"
AUDIENCE = "genai-platform"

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
    capabilities: [query, batch, evaluate, introspect]
  viewer:
    capabilities: [query, introspect]
api_keys:
  admin-key: admin
"""

PERSISTENCE_YAML = """
backend: memory
max_entries: 1000
repositories:
  enabled: true
  mode: shared
"""

AUTH_ENABLED_YAML = f"""
enabled: true
default_provider: primary
providers:
  primary:
    type: oidc
    preset: generic
    enabled: true
    priority: 10
    tenant_scope: ["*"]
    issuer: {ISSUER}
    audience: {AUDIENCE}
    algorithms: [HS256]
    secret: env:JWT_SECRET
    claims:
      subject: sub
      groups: real_access.roles
      role: role
      tenant: tenant
      workspace: workspace
      app: app
      email: email
      cost_center: cost_center
    group_role_map:
      team-analyst: analyst
    default_role: viewer
  secondary:
    type: oidc
    preset: generic
    enabled: true
    priority: 1
    tenant_scope: ["tenant-b"]
    issuer: {ISSUER}
    audience: {AUDIENCE}
    algorithms: [HS256]
    secret: env:JWT_SECRET
"""

AUTH_DISABLED_YAML = """
enabled: false
default_provider: ""
providers: {}
"""

AUTH_INVALID_YAML = f"""
enabled: true
default_provider: primary
providers:
  primary:
    type: oidc
    enabled: true
    priority: 20
    issuer: {ISSUER}
    audience: {AUDIENCE}
    algorithms: [HS256]
    secret: env:JWT_SECRET
  direct-saml:
    type: saml
    enabled: true
    priority: 1
    issuer: {ISSUER}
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


def _token(
    *,
    subject: str = "user@example.test",
    groups: Optional[list[str]] = None,
    workspace: str = "ws-1",
    app: str = "console",
) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": subject,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + timedelta(seconds=600),
        "real_access": {"roles": groups or ["team-analyst"]},
        "workspace": workspace,
        "app": app,
        "email": "user@example.test",
    }
    return jwt.encode(claims, SECRET, algorithm="HS256")


def _client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    auth_yaml: str = AUTH_DISABLED_YAML,
) -> TestClient:
    monkeypatch.setenv("JWT_SECRET", SECRET)
    models = _write(tmp_path / "models.yaml", MODELS_YAML)
    retrieval = _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML)
    prompt = _write(tmp_path / "prompt_config.yaml", REPO_PROMPT.read_text(encoding="utf-8"))
    observability = _write(
        tmp_path / "observability.yaml", "log_level: INFO\nredact_sensitive_data: true\n"
    )
    access = _write(tmp_path / "access_control.yaml", ACCESS_YAML)
    auth = _write(tmp_path / "auth_providers.yaml", auth_yaml)
    persistence = _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML)
    app = create_app(
        models_config_path=models,
        retrieval_config_path=retrieval,
        prompt_config_path=prompt,
        observability_config_path=observability,
        access_control_config_path=access,
        auth_providers_config_path=auth,
        persistence_config_path=persistence,
        pipeline_builder=lambda **_: _DummyPipeline(),
    )
    return TestClient(app)


def _registry(auth_yaml: str = AUTH_ENABLED_YAML) -> AuthProviderRegistry:
    import yaml

    return AuthProviderRegistry(yaml.safe_load(auth_yaml))


def test_builtin_presets_expose_expected_claim_paths():
    registry = _registry()
    primary = registry.resolve("primary")
    assert primary is not None
    assert primary["claims"]["groups"] == "real_access.roles"
    assert primary["claims"]["workspace"] == "workspace"


def test_priority_and_default_provider_are_deterministic():
    registry = _registry()
    resolved = registry.resolve()
    assert resolved is not None and resolved["id"] == "primary"
    assert registry.describe()["presets"] == sorted(registry.describe()["presets"])


def test_tenant_scope_filters_candidates():
    registry = _registry()
    assert registry.resolve(tenant="tenant-a")["id"] == "primary"
    assert registry.resolve(tenant="tenant-b")["id"] == "primary"
    scoped = registry.resolve("secondary", tenant="tenant-b")
    assert scoped is not None and scoped["id"] == "secondary"
    with pytest.raises(AuthProviderError):
        registry.resolve("secondary", tenant="tenant-a")


def test_validate_rejects_direct_saml_and_accepts_bridge():
    assert _registry(AUTH_INVALID_YAML).validate("direct-saml")["ok"] is False
    bridge = AUTH_ENABLED_YAML.replace(
        "primary:\n    type: oidc",
        "primary:\n    type: saml_bridge\n    bridge_metadata: https://idp.example.test/metadata",
    )
    assert _registry(bridge).validate("primary")["ok"] is True


def test_configured_preset_merges_with_provider_overrides():
    registry = _registry()
    info = registry.describe()
    assert info["default_provider"] == "primary"
    assert len(info["providers"]) == 2


def test_claims_and_group_role_map_build_resolver(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)
    registry = _registry()
    resolver = registry.build_identity_resolver(
        "primary", access=None, directory=None
    )
    assert isinstance(resolver, IdentityResolver)
    assert resolver.subject_claim == "sub"
    assert resolver.group_claim == "real_access.roles"
    assert resolver.workspace_claim == "workspace"
    assert resolver.app_claim == "app"
    principal = resolver.authenticate(f"Bearer {_token()}", None)
    assert principal is not None
    assert principal.role == "analyst"
    assert principal.workspace == "ws-1"
    assert principal.app == "console"


def test_secret_references_are_redacted_and_survive_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)
    path = _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML)
    repositories = build_repositories(str(path))
    registry = AuthProviderRegistry(
        {"enabled": True, "providers": _registry()._seed},
        repository=repositories.auth_providers,
    )
    description = json.dumps(registry.describe())
    assert SECRET not in description
    assert "${" not in description and "env:JWT_SECRET" not in description
    registry._save()
    stored = json.dumps(repositories.auth_providers.list(), default=str)
    assert SECRET not in stored
    assert "env:JWT_SECRET" in stored
    assert registry.build_identity_config("primary")["secret"] == SECRET


def test_literal_secret_in_admin_patch_is_rejected():
    with pytest.raises(AuthProviderError) as exc:
        _registry().upsert_provider("primary", {"secret": SECRET})
    assert "env:VAR" in str(exc.value)


def test_repository_scim_user_token_is_persisted_without_raw_value(tmp_path):
    path = _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML)
    repositories = build_repositories(str(path))
    directory = RepositoryScimDirectory(
        repositories.identity_users,
        repositories.identity_groups,
        repositories.auth_providers,
    )
    user = directory.upsert_user("u1", "user@example.test", token="raw-scim-token")
    assert user.active is True
    authenticated = directory.authenticate_token("raw-scim-token")
    assert authenticated is not None and authenticated.id == "u1"
    stored = json.dumps(repositories.auth_providers.list(), default=str)
    assert "raw-scim-token" not in stored
    assert directory.authenticate_token("wrong-token") is None


def test_oidc_token_sets_workspace_and_app_from_claims(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, auth_yaml=AUTH_ENABLED_YAML) as client:
        response = client.get(
            "/v1/access", headers={"Authorization": f"Bearer {_token()}"}
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == "analyst"
    assert body["workspace"] == "ws-1"
    assert body["app"] == "console"
    assert body["identity_enabled"] is True


def test_identity_disabled_by_default_preserves_api_key_behaviour(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        response = client.get("/v1/access", headers={"X-API-Key": "admin-key"})
    assert response.status_code == 200
    assert response.json()["identity_enabled"] is False


def test_admin_provider_routes_require_rebuild_capability(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        denied = client.get("/v1/admin/auth-providers", headers={"X-API-Key": "bad"})
        allowed = client.get(
            "/v1/admin/auth-providers", headers={"X-API-Key": "admin-key"}
        )
    assert denied.status_code in {401, 403}
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["enabled"] is False


def test_admin_create_patch_test_and_delete_provider(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, auth_yaml=AUTH_ENABLED_YAML) as client:
        created = client.post(
            "/v1/admin/auth-providers",
            headers={"X-API-Key": "admin-key"},
            json={
                "provider_id": "created",
                "config": {
                    "type": "oidc",
                    "issuer": ISSUER,
                    "jwks_uri": "https://idp.example.test/jwks",
                    "priority": 5,
                },
            },
        )
        assert created.status_code == 200, created.text
        names = [item["id"] for item in created.json()["providers"]]
        assert "created" in names

        patched = client.patch(
            "/v1/admin/auth-providers/created",
            headers={"X-API-Key": "admin-key"},
            json={"config": {"priority": 7}},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["priority"] == 7

        tested = client.post(
            "/v1/admin/auth-providers/created:test",
            headers={"X-API-Key": "admin-key"},
        )
        assert tested.status_code == 200
        assert tested.json()["ok"] is True

        deleted = client.delete(
            "/v1/admin/auth-providers/created", headers={"X-API-Key": "admin-key"}
        )
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] == "created"


def test_admin_test_route_reports_direct_saml_failure(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, auth_yaml=AUTH_INVALID_YAML) as client:
        response = client.post(
            "/v1/admin/auth-providers/direct-saml:test",
            headers={"X-API-Key": "admin-key"},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert any("SAML" in error for error in body["errors"])


def test_config_view_redacts_provider_secrets(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, auth_yaml=AUTH_ENABLED_YAML) as client:
        response = client.get(
            "/v1/config", headers={"X-API-Key": "admin-key"}
        )
    assert response.status_code == 200
    text = response.text
    assert SECRET not in text
    assert "env:JWT_SECRET" not in text
    assert "[REDACTED]" in text


def test_introspection_service_exposes_redacted_auth_provider_section(tmp_path):
    models = _write(tmp_path / "models.yaml", MODELS_YAML)
    retrieval = _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML)
    auth = _write(tmp_path / "auth_providers.yaml", AUTH_ENABLED_YAML)
    service = IntrospectionService(
        models_config_path=models,
        retrieval_config_path=retrieval,
        auth_providers_config_path=auth,
    )
    config = service.effective_config()
    assert "auth_providers" in config
    serialized = json.dumps(config)
    assert SECRET not in serialized
    assert "env:JWT_SECRET" not in serialized


def test_jwt_verifier_rejects_expired_and_wrong_audience():
    verifier = JwtVerifier(
        issuer=ISSUER,
        audience=AUDIENCE,
        algorithms=["HS256"],
        secret=SECRET,
        leeway_seconds=0,
    )
    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {
            "sub": "u",
            "iss": ISSUER,
            "aud": AUDIENCE,
            "iat": now - timedelta(seconds=100),
            "exp": now - timedelta(seconds=10),
        },
        SECRET,
        algorithm="HS256",
    )
    wrong_audience = jwt.encode(
        {
            "sub": "u",
            "iss": ISSUER,
            "aud": "other",
            "iat": now,
            "exp": now + timedelta(seconds=60),
        },
        SECRET,
        algorithm="HS256",
    )
    with pytest.raises(Exception):
        verifier.verify(expired)
    with pytest.raises(Exception):
        verifier.verify(wrong_audience)
