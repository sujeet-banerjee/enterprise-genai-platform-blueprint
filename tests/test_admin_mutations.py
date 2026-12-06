"""Admin persistence and user mutations (issue #316)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from core.repositories import build_repositories
from core.services.access_control import AccessController
from core.services.admin import AdminActor, AdminError, AdminService
from core.services.audit_log import AuditLogger
from core.services.identity import IdentityResolver, ScimDirectory
from core.services.observability import SensitiveDataRedactor
from core.services.store_backends import MemoryStore
from core.services.tenancy import TenantResolver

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
    capabilities:
      - query
      - identity_read
      - identity_write
      - role_read
      - role_write
      - tenant_admin
      - global_superuser
  t1_admin:
    capabilities:
      - query
      - identity_read
      - identity_write
      - tenant_admin
  viewer:
    capabilities: [query]
api_keys:
  admin-key: admin
  tenant-key: t1_admin
  viewer-key: viewer
"""

TENANTS_YAML = """
enabled: true
default_tenant: t1
tenants:
  t1:
    organization_id: org-a
  t2:
    organization_id: org-a
  t3:
    organization_id: org-b
"""

PERSISTENCE_YAML = """
backend: memory
max_entries: 200
repositories:
  enabled: true
  mode: shared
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


def _client(tmp_path: Path) -> TestClient:
    models = _write(tmp_path / "models.yaml", MODELS_YAML)
    retrieval = _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML)
    prompt = _write(
        tmp_path / "prompt_config.yaml",
        REPO_PROMPT.read_text(encoding="utf-8"),
    )
    access = _write(tmp_path / "access_control.yaml", ACCESS_YAML)
    tenants = _write(tmp_path / "tenants.yaml", TENANTS_YAML)
    persistence = _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML)
    app = create_app(
        models_config_path=models,
        retrieval_config_path=retrieval,
        prompt_config_path=prompt,
        access_control_config_path=access,
        tenants_config_path=tenants,
        persistence_config_path=persistence,
        pipeline_builder=lambda **_: _DummyPipeline(),
    )
    return TestClient(app)


def _access() -> AccessController:
    return AccessController.from_config(
        {
            "enabled": True,
            "default_role": "viewer",
            "roles": {
                "admin": {
                    "capabilities": [
                        "query",
                        "identity_read",
                        "identity_write",
                        "role_read",
                        "role_write",
                        "tenant_admin",
                        "global_superuser",
                    ]
                },
                "viewer": {"capabilities": ["query"]},
            },
        }
    )


def _tenancy() -> TenantResolver:
    return TenantResolver.from_config(
        {
            "enabled": True,
            "default_tenant": "t1",
            "tenants": {
                "t1": {"organization_id": "org-a"},
                "t2": {"organization_id": "org-a"},
                "t3": {"organization_id": "org-b"},
            },
        }
    )


def _admin() -> AdminActor:
    return AdminActor(role="admin", subject="admin@example.com", tenant="t1")


def _repositories():
    return build_repositories(store=MemoryStore(max_entries=500))


def test_tenant_update_persists_to_typed_repository(tmp_path):
    with _client(tmp_path) as client:
        response = client.post(
            "/v1/admin/tenants/t1",
            headers={"X-API-Key": "admin-key", "X-Tenant-ID": "t1"},
            json={"budget_cap_usd": 12.5, "top_k_max": 4},
        )
        assert response.status_code == 200, response.text
        record = client.app.state.repositories.tenants.get("t1")
        listed = client.get(
            "/v1/admin/tenants", headers={"X-API-Key": "admin-key"}
        ).json()
    assert record is not None
    assert record["data"]["budget_cap_usd"] == 12.5
    assert record["data"]["top_k_max"] == 4
    assert {row["id"]: row for row in listed["tenants"]}["t1"]["budget_cap_usd"] == 12.5


def test_tenant_updates_survive_service_restart():
    repositories = _repositories()
    first = AdminService(_access(), repositories=repositories, tenancy=_tenancy())
    updated = first.update_tenant(_admin(), "t1", {"budget_cap_usd": 7.0})
    assert updated["budget_cap_usd"] == 7.0

    resolver = _tenancy()
    AdminService(_access(), repositories=repositories, tenancy=resolver)
    tenant = resolver.get("t1")
    assert tenant is not None
    assert tenant.budget_cap_usd == 7.0


def test_tenant_update_rejects_cross_tenant_admin(tmp_path):
    with _client(tmp_path) as client:
        response = client.post(
            "/v1/admin/tenants/t2",
            headers={"X-API-Key": "tenant-key", "X-Tenant-ID": "t1"},
            json={"budget_cap_usd": 2.0},
        )
    assert response.status_code == 403
    assert "forbidden_tenant_scope" in response.json()["failure_tags"]


def test_tenant_update_unknown_tenant_returns_404(tmp_path):
    with _client(tmp_path) as client:
        response = client.post(
            "/v1/admin/tenants/missing",
            headers={"X-API-Key": "admin-key"},
            json={"budget_cap_usd": 2.0},
        )
    assert response.status_code == 404
    assert "admin_unknown_tenant" in response.json()["failure_tags"]


def test_tenant_update_organization_requires_superuser(tmp_path):
    with _client(tmp_path) as client:
        response = client.post(
            "/v1/admin/tenants/t1",
            headers={"X-API-Key": "tenant-key", "X-Tenant-ID": "t1"},
            json={"organization_id": "org-b"},
        )
    assert response.status_code == 403
    assert "forbidden_organization_scope" in response.json()["failure_tags"]


def test_tenant_update_empty_payload_is_rejected(tmp_path):
    with _client(tmp_path) as client:
        response = client.post(
            "/v1/admin/tenants/t1",
            headers={"X-API-Key": "admin-key"},
            json={},
        )
    assert response.status_code == 400
    assert "admin_invalid" in response.json()["failure_tags"]


def test_get_user_returns_tenant_record(tmp_path):
    with _client(tmp_path) as client:
        created = client.post(
            "/v1/admin/tenants/t1/users",
            headers={"X-API-Key": "admin-key"},
            json={
                "user_id": "u1",
                "user_name": "User One",
                "roles": ["viewer"],
                "cost_center": "cc-1",
            },
        )
        assert created.status_code == 200, created.text
        fetched = client.get(
            "/v1/admin/users/u1",
            headers={"X-API-Key": "admin-key"},
            params={"tenant": "t1"},
        )
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["user_id"] == "u1"
    assert fetched.json()["cost_center"] == "cc-1"


def test_patch_user_updates_active_roles_groups_and_cost_center(tmp_path):
    with _client(tmp_path) as client:
        client.post(
            "/v1/admin/tenants/t1/users",
            headers={"X-API-Key": "admin-key"},
            json={"user_id": "u1", "roles": ["viewer"]},
        )
        patched = client.patch(
            "/v1/admin/users/u1",
            headers={"X-API-Key": "admin-key"},
            params={"tenant": "t1"},
            json={
                "active": False,
                "roles": ["viewer"],
                "groups": ["g1", "g1"],
                "cost_center": "cc-2",
            },
        )
        record = client.app.state.repositories.identity_users.get("t1:u1")
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["active"] is False
    assert body["groups"] == ["g1"]
    assert body["cost_center"] == "cc-2"
    assert record is not None
    assert record["data"]["active"] is False
    assert record["data"]["cost_center"] == "cc-2"


def test_patch_user_cross_tenant_admin_is_denied(tmp_path):
    with _client(tmp_path) as client:
        client.post(
            "/v1/admin/tenants/t2/users",
            headers={"X-API-Key": "admin-key", "X-Tenant-ID": "t2"},
            json={"user_id": "u2"},
        )
        response = client.patch(
            "/v1/admin/users/u2",
            headers={"X-API-Key": "tenant-key", "X-Tenant-ID": "t1"},
            params={"tenant": "t2"},
            json={"active": False},
        )
    assert response.status_code == 403
    assert "forbidden_tenant_scope" in response.json()["failure_tags"]


def test_patch_user_role_escalation_is_denied(tmp_path):
    with _client(tmp_path) as client:
        client.post(
            "/v1/admin/tenants/t1/users",
            headers={"X-API-Key": "admin-key"},
            json={"user_id": "u1"},
        )
        response = client.patch(
            "/v1/admin/users/u1",
            headers={"X-API-Key": "tenant-key", "X-Tenant-ID": "t1"},
            params={"tenant": "t1"},
            json={"roles": ["admin"]},
        )
    assert response.status_code == 403
    assert "forbidden_role_escalation" in response.json()["failure_tags"]


def test_patch_user_unknown_and_empty_payload(tmp_path):
    with _client(tmp_path) as client:
        missing = client.patch(
            "/v1/admin/users/missing",
            headers={"X-API-Key": "admin-key"},
            params={"tenant": "t1"},
            json={"active": False},
        )
        empty = client.patch(
            "/v1/admin/users/missing",
            headers={"X-API-Key": "admin-key"},
            params={"tenant": "t1"},
            json={},
        )
    assert missing.status_code == 404
    assert "admin_unknown_user" in missing.json()["failure_tags"]
    assert empty.status_code == 400
    assert "admin_invalid" in empty.json()["failure_tags"]


def test_superuser_patch_updates_scim_directory():
    access = _access()
    directory = ScimDirectory()
    directory.upsert_user("u1", "user-one", active=True, roles=["viewer"])
    identity = IdentityResolver.from_config({}, directory=directory)
    service = AdminService(access, identity=identity, tenancy=_tenancy())
    updated = service.update_user(
        _admin(), "t1", "u1", {"active": False, "roles": ["admin"]}
    )
    assert updated["active"] is False
    assert directory.get_user("u1").active is False
    assert directory.get_user("u1").roles == ["admin"]


def test_admin_mutations_emit_redacted_audit_events():
    redactor = SensitiveDataRedactor(patterns=[r"[\w.+-]+@[\w.-]+"])
    audit = AuditLogger(enabled=True, redactor=redactor)
    service = AdminService(
        _access(),
        tenancy=_tenancy(),
        audit=audit,
        redactor=redactor,
    )
    actor = AdminActor(
        role="admin",
        subject="alice@example.com",
        tenant="t1",
    )
    service.update_tenant(actor, "t1", {"budget_cap_usd": 3.0}, request_id="req-1")
    service.create_user(
        actor,
        "t1",
        "u1",
        user_name="User One",
        request_id="req-2",
    )
    service.update_user(
        actor, "t1", "u1", {"active": False}, request_id="req-3"
    )
    events = audit.events()
    actions = [event["action"] for event in events]
    serialized = json.dumps(events)
    assert {"tenant_update", "user_create", "user_update"}.issubset(set(actions))
    assert "alice@example.com" not in serialized
    assert "[REDACTED]" in serialized


def test_admin_mutation_errors_carry_tags_and_status():
    service = AdminService(_access(), tenancy=_tenancy())
    try:
        service.update_tenant(_admin(), "t1", {"budget_cap_usd": 1.0})
    except AdminError as exc:  # pragma: no cover - should not raise
        raise AssertionError(f"unexpected error: {exc}") from exc
    try:
        service.update_user(_admin(), "t1", "missing", {"active": False})
    except AdminError as exc:
        assert exc.status == 404
        assert exc.tag == "admin_unknown_user"
    else:  # pragma: no cover - defensive
        raise AssertionError("expected AdminError")
