"""Admin RBAC: roles, users, superusers and organizations (issue #301)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from core.repositories import build_repositories
from core.services.access_control import AccessController
from core.services.admin import AdminActor, AdminError, AdminService
from core.services.audit_log import AuditLogger
from core.services.identity import IdentityResolver, ScimDirectory
from core.services.observability import SensitiveDataRedactor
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
  viewer:
    capabilities: [query]
api_keys:
  admin-key: admin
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


def _client(tmp_path: Path, access_yaml: str = ACCESS_YAML) -> TestClient:
    models = _write(tmp_path / "models.yaml", MODELS_YAML)
    retrieval = _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML)
    prompt = _write(
        tmp_path / "prompt_config.yaml",
        REPO_PROMPT.read_text(encoding="utf-8"),
    )
    access = _write(tmp_path / "access_control.yaml", access_yaml)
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
                "viewer": {"capabilities": ["query"]},
                "tenant_admin": {
                    "capabilities": [
                        "identity_read",
                        "identity_write",
                        "role_read",
                        "role_write",
                        "tenant_admin",
                    ]
                },
                "org_admin": {
                    "capabilities": [
                        "identity_read",
                        "identity_write",
                        "role_read",
                        "role_write",
                        "tenant_admin",
                        "org_admin",
                    ]
                },
                "root": {"capabilities": ["global_superuser", "role_read"]},
            },
        }
    )


def _service(
    repositories=None,
    *,
    superusers=None,
    organizations=None,
    identity=None,
    audit=None,
    redactor=None,
) -> AdminService:
    tenancy = TenantResolver.from_config(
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
    if identity is None:
        identity = IdentityResolver(
            enabled=False,
            directory=ScimDirectory(),
            access=_access(),
        )
    return AdminService(
        _access(),
        repositories=repositories,
        identity=identity,
        tenancy=tenancy,
        audit=audit,
        redactor=redactor,
        superusers=superusers if superusers is not None else ["root-user"],
        organizations=organizations
        if organizations is not None
        else {
            "org-a": {"name": "Org A", "tenant_ids": ["t1", "t2"]},
            "org-b": {"name": "Org B", "tenant_ids": ["t3"]},
        },
    )


def test_api_lists_builtin_roles_and_admin_hierarchy(tmp_path):
    with _client(tmp_path) as client:
        response = client.get("/v1/admin/roles", headers={"X-API-Key": "admin-key"})
    assert response.status_code == 200, response.text
    roles = {row["role"]: row for row in response.json()["roles"]}
    assert {"viewer", "operator", "tenant_admin", "org_admin", "global_superuser"} <= set(roles)
    assert "role_write" in roles["tenant_admin"]["capabilities"]
    assert "global_superuser" in roles["global_superuser"]["capabilities"]


def test_api_requires_admin_capability_when_rbac_enabled(tmp_path):
    with _client(tmp_path) as client:
        denied = client.get("/v1/admin/roles", headers={"X-API-Key": "viewer-key"})
        allowed = client.get("/v1/admin/roles", headers={"X-API-Key": "admin-key"})
    assert denied.status_code == 403
    assert "forbidden_role_read" in denied.json()["failure_tags"]
    assert allowed.status_code == 200


def test_api_role_crud_custom_role(tmp_path):
    with _client(tmp_path) as client:
        created = client.post(
            "/v1/admin/roles",
            headers={"X-API-Key": "admin-key"},
            json={"name": "tenant_auditor", "capabilities": ["query", "audit"]},
        )
        assert created.status_code == 200, created.text
        assert created.json()["role"]["capabilities"] == ["query", "audit"]
        patched = client.patch(
            "/v1/admin/roles",
            headers={"X-API-Key": "admin-key"},
            json={"name": "tenant_auditor", "capabilities": ["query"], "top_k_max": 2},
        )
        assert patched.status_code == 200
        assert patched.json()["role"]["top_k_max"] == 2
        deleted = client.delete(
            "/v1/admin/roles",
            params={"name": "tenant_auditor"},
            headers={"X-API-Key": "admin-key"},
        )
        assert deleted.status_code == 200
        listed = client.get("/v1/admin/roles", headers={"X-API-Key": "admin-key"})
        assert "tenant_auditor" not in {row["role"] for row in listed.json()["roles"]}


def test_api_rejects_reserved_or_unknown_roles(tmp_path):
    with _client(tmp_path) as client:
        reserved = client.post(
            "/v1/admin/roles",
            headers={"X-API-Key": "admin-key"},
            json={"name": "viewer", "capabilities": ["query"]},
        )
        unknown = client.post(
            "/v1/admin/roles",
            headers={"X-API-Key": "admin-key"},
            json={"name": "custom", "capabilities": ["not-a-capability"]},
        )
    assert reserved.status_code == 400
    assert "admin_reserved_role" in reserved.json()["failure_tags"]
    assert unknown.status_code == 400
    assert "admin_unknown_capability" in unknown.json()["failure_tags"]


def test_api_tenant_user_lifecycle(tmp_path):
    with _client(tmp_path) as client:
        created = client.post(
            "/v1/admin/tenants/t1/users",
            headers={"X-API-Key": "admin-key"},
            json={"user_id": "u1", "user_name": "User One", "roles": ["viewer"]},
        )
        assert created.status_code == 200, created.text
        assert created.json()["roles"] == ["viewer"]
        assigned = client.post(
            "/v1/admin/tenants/t1/users/u1/roles",
            headers={"X-API-Key": "admin-key"},
            json={"roles": ["operator"], "groups": ["g1"]},
        )
        assert assigned.status_code == 200
        assert assigned.json()["roles"] == ["operator"]
        assert assigned.json()["groups"] == ["g1"]
        listed = client.get(
            "/v1/admin/tenants/t1/users", headers={"X-API-Key": "admin-key"}
        )
        assert [row["user_id"] for row in listed.json()["users"]] == ["u1"]
        deleted = client.delete(
            "/v1/admin/tenants/t1/users/u1", headers={"X-API-Key": "admin-key"}
        )
        assert deleted.status_code == 200


def test_api_superuser_lifecycle_and_last_guard(tmp_path):
    with _client(tmp_path) as client:
        headers = {"X-API-Key": "admin-key"}
        added = client.post(
            "/v1/admin/superusers", headers=headers, json={"subject": "alice"}
        )
        assert added.status_code == 200
        listed = client.get("/v1/admin/superusers", headers=headers)
        assert "alice" in {row["subject"] for row in listed.json()["superusers"]}
        last = client.delete(
            "/v1/admin/superusers", params={"subject": "alice"}, headers=headers
        )
        assert last.status_code == 400
        assert "admin_last_superuser" in last.json()["failure_tags"]
        client.post("/v1/admin/superusers", headers=headers, json={"subject": "bob"})
        removed = client.delete(
            "/v1/admin/superusers", params={"subject": "alice"}, headers=headers
        )
        assert removed.status_code == 200
        missing = client.delete(
            "/v1/admin/superusers", params={"subject": "alice"}, headers=headers
        )
    assert missing.status_code == 404
    assert "admin_unknown_superuser" in missing.json()["failure_tags"]


def test_api_organizations_include_tenant_membership(tmp_path):
    with _client(tmp_path) as client:
        response = client.get(
            "/v1/admin/organizations", headers={"X-API-Key": "admin-key"}
        )
    assert response.status_code == 200
    orgs = {row["id"]: row for row in response.json()["organizations"]}
    assert orgs["org-a"]["tenant_ids"] == ["t1", "t2"]
    assert orgs["org-b"]["tenant_ids"] == ["t3"]


def test_tenant_admin_cannot_manage_other_tenant():
    service = _service()
    actor = AdminActor(role="tenant_admin", tenant="t1")
    with pytest.raises(AdminError) as exc:
        service.list_users(actor, "t2")
    assert exc.value.status == 403
    assert exc.value.tag == "forbidden_tenant_scope"


def test_org_admin_can_manage_only_own_organization():
    service = _service()
    actor = AdminActor(role="org_admin", tenant="t1", organization="org-a")
    assert [row["tenant"] for row in service.list_users(actor, "t2")] == []
    with pytest.raises(AdminError) as exc:
        service.list_users(actor, "t3")
    assert exc.value.tag == "forbidden_tenant_scope"


def test_tenant_admin_cannot_escalate_to_superuser():
    service = _service()
    actor = AdminActor(role="tenant_admin", tenant="t1")
    with pytest.raises(AdminError) as exc:
        service.assign_roles(actor, "t1", "missing", ["global_superuser"])
    assert exc.value.status == 403
    assert exc.value.tag == "forbidden_role_escalation"


def test_non_superuser_cannot_create_role_with_privileged_capability():
    service = _service()
    actor = AdminActor(role="org_admin", tenant="t1", organization="org-a")
    with pytest.raises(AdminError) as exc:
        service.upsert_role(actor, "shadow-admin", ["tenant_admin"])
    assert exc.value.status == 403
    assert exc.value.tag == "forbidden_capability_grant"


def test_scim_assigned_role_drives_identity_resolution():
    access = _access()
    directory = ScimDirectory()
    directory.upsert_user("u1", "user@example.test", roles=["tenant_admin"])
    resolver = IdentityResolver(enabled=False, directory=directory, access=access)
    assert resolver.role_for([], None, subject="u1") == "tenant_admin"


def test_persisted_roles_and_users_reload_from_repositories(tmp_path):
    persistence = _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML)
    repositories = build_repositories(config_path=str(persistence))
    actor = AdminActor(role="root", subject="root-user")
    first = _service(repositories)
    first.upsert_role(actor, "tenant_auditor", ["query", "audit"])
    first.create_user(actor, "t1", "persisted", roles=["viewer"])
    second = _service(repositories)
    assert "tenant_auditor" in {row["role"] for row in second.list_roles(actor)}
    users = second.list_users(actor, "t1")
    assert [row["user_id"] for row in users] == ["persisted"]


def test_persisted_superusers_reload_from_repositories(tmp_path):
    persistence = _write(tmp_path / "persistence.yaml", PERSISTENCE_YAML)
    repositories = build_repositories(config_path=str(persistence))
    actor = AdminActor(role="root", subject="root-user")
    first = _service(repositories)
    first.add_superuser(actor, "alice")
    second = _service(repositories)
    assert "alice" in {row["subject"] for row in second.list_superusers(actor)}


def test_rbac_disabled_still_lists_custom_role_preview_and_mutates():
    access = AccessController.from_config(
        {
            "enabled": False,
            "default_role": "viewer",
            "roles": {"custom": {"capabilities": ["query"]}},
        }
    )
    service = AdminService(access)
    actor = AdminActor(role="viewer")
    roles = {row["role"]: row for row in service.list_roles(actor)}
    assert roles["custom"]["capabilities"] == ["query"]
    created = service.create_user(actor, "default", "u1", roles=["viewer"])
    assert created["user_id"] == "u1"
    assert service.list_users(actor, "default")[0]["roles"] == ["viewer"]


def test_audit_details_are_redacted():
    redactor = SensitiveDataRedactor(patterns=["sk-[A-Za-z0-9-]+"])
    audit = AuditLogger(redactor=redactor)
    service = _service(audit=audit, redactor=redactor)
    actor = AdminActor(role="root", subject="root-user")
    service.upsert_role(actor, "sk-secret-role", ["query"])
    events = audit.events(event_type="rbac")
    assert events
    assert "sk-secret-role" not in json.dumps(events)
    assert "[REDACTED]" in json.dumps(events)


def test_superusers_and_organizations_seed_from_config_and_env(monkeypatch):
    monkeypatch.setenv("GENAI_SUPERUSERS", "env-root")
    service = _service(
        superusers=["config-root"],
        organizations={
            "org-a": {"name": "Org A", "tenant_ids": ["t1", "t2"]},
            "org-x": {"name": "Org X", "tenant_ids": ["t1"]},
        },
    )
    actor = AdminActor(role="root", subject="config-root")
    subjects = {row["subject"] for row in service.list_superusers(actor)}
    assert {"config-root", "env-root"} <= subjects
    orgs = {row["id"]: row for row in service.list_organizations(actor)}
    assert orgs["org-x"]["name"] == "Org X"
    assert orgs["org-x"]["tenant_ids"] == ["t1"]


def test_tenant_admin_cannot_mutate_global_scim_directory():
    directory = ScimDirectory()
    directory.upsert_user("u1", "u1@example.test", roles=["viewer"])
    identity = IdentityResolver(enabled=False, directory=directory, access=_access())
    service = _service(identity=identity)
    tenant_actor = AdminActor(role="tenant_admin", tenant="t1")
    service.assign_roles(tenant_actor, "t1", "u1", ["operator"])
    assert directory.get_user("u1").roles == ["viewer"]
    super_actor = AdminActor(role="root", subject="root-user")
    service.assign_roles(super_actor, "t1", "u1", ["tenant_admin"])
    assert directory.get_user("u1").roles == ["tenant_admin"]


def test_admin_openapi_exposes_typed_schemas(tmp_path):
    with _client(tmp_path) as client:
        spec = client.get("/openapi.json").json()
    for path in (
        "/v1/admin/roles",
        "/v1/admin/tenants/{tenant_id}/users",
        "/v1/admin/tenants/{tenant_id}/users/{user_id}/roles",
        "/v1/admin/superusers",
        "/v1/admin/organizations",
    ):
        assert path in spec["paths"]
    schemas = spec["components"]["schemas"]
    for name in (
        "RolesResponse",
        "RoleUpsertRequest",
        "AdminUsersResponse",
        "AdminUserCreateRequest",
        "UserRolesRequest",
        "SuperusersResponse",
        "OrganizationsResponse",
    ):
        assert name in schemas
