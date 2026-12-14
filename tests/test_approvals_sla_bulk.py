"""HITL approval SLA, evidence, decision history and bulk decisions (#314)."""

from pathlib import Path
from typing import Optional

from fastapi.testclient import TestClient

from app.main import create_app
from core.services.approval import ApprovalService

REPO = Path(__file__).resolve().parents[1]
PROMPT_CONFIG = REPO / "config" / "prompt_config.yaml"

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

POLICIES_YAML = """
enabled: true
engine: noop
dry_run: false
hitl:
  enabled: true
  require_approval_for: ['*']
  sla_seconds: 60
"""

TENANTS_YAML = """
enabled: true
default_tenant: default
tenants:
  default:
    workspace: default
    app: platform
  acme:
    workspace: acme-prod
    app: support-copilot
  beta:
    workspace: beta-dev
    app: beta-app
"""

OBSERVABILITY_YAML = """
log_level: INFO
redact_sensitive_data: true
sensitive_patterns:
  - 'sk-[A-Za-z0-9-]+'
  - '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+'
"""


class _Clock:
    def __init__(self, value: float = 1000.0):
        self.value = value

    def __call__(self) -> float:
        return self.value


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _service(tmp_path: Path, clock: Optional[_Clock] = None, sla: Optional[str] = None) -> ApprovalService:
    text = POLICIES_YAML if sla is None else POLICIES_YAML.replace("sla_seconds: 60", f"sla_seconds: {sla}")
    return ApprovalService(config_path=str(_write(tmp_path / "policies.yaml", text)), clock=clock or _Clock())


def _client(
    tmp_path: Path,
    *,
    tenants: Optional[str] = None,
    access: Optional[str] = None,
    bulk_max: int = 5,
) -> TestClient:
    tmp_path.mkdir(parents=True, exist_ok=True)
    models = _write(tmp_path / "models.yaml", MODELS_YAML)
    retrieval = _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML)
    prompt = _write(tmp_path / "prompt_config.yaml", PROMPT_CONFIG.read_text(encoding="utf-8"))
    observability = _write(tmp_path / "observability.yaml", OBSERVABILITY_YAML)
    api = _write(tmp_path / "api.yaml", f"approvals_bulk_max: {bulk_max}\n")
    audit = _write(tmp_path / "audit.yaml", "enabled: true\nmax_entries: 100\n")
    kwargs = {}
    if tenants is not None:
        kwargs["tenants_config_path"] = _write(tmp_path / "tenants.yaml", tenants)
    if access is not None:
        kwargs["access_control_config_path"] = _write(tmp_path / "access_control.yaml", access)
    app = create_app(
        models_config_path=models,
        retrieval_config_path=retrieval,
        prompt_config_path=prompt,
        observability_config_path=observability,
        api_config_path=api,
        audit_config_path=audit,
        pipeline_builder=lambda **_: None,
        **kwargs,
    )
    return TestClient(app)


# -- SLA -------------------------------------------------------------------


def test_sla_due_and_remaining_are_computed(tmp_path):
    svc = _service(tmp_path, clock=_Clock(1000.0))
    req = svc.create_request("rebuild")
    sla = svc.sla_for(req, now=1010.0)
    assert sla["due_at"] == 1060.0
    assert sla["breached"] is False
    assert sla["remaining_seconds"] == 50.0


def test_sla_breached_when_deadline_passes(tmp_path):
    svc = _service(tmp_path, clock=_Clock(1000.0))
    req = svc.create_request("rebuild")
    sla = svc.sla_for(req, now=1060.0)
    assert sla["breached"] is True
    assert sla["remaining_seconds"] == 0.0


def test_sla_can_be_disabled(tmp_path):
    svc = _service(tmp_path, clock=_Clock(1000.0), sla="0")
    req = svc.create_request("rebuild")
    assert svc.sla_for(req) == {"due_at": None, "breached": False, "remaining_seconds": None}


# -- evidence and response contract ---------------------------------------


def test_api_returns_typed_evidence_only(tmp_path):
    client = _client(tmp_path)
    with client as c:
        c.app.state.approvals = _service(tmp_path, clock=_Clock(1000.0))
        req = c.app.state.approvals.create_request(
            "rebuild",
            context={
                "trace_id": "tr-1",
                "trace_ids": ["tr-2", "tr-1"],
                "audit_request_id": "aud-1",
                "run_id": "run-1",
                "raw_payload": "must-not-leak",
                "nested": {"token": "sk-secret-token"},
            },
        )
        body = c.get(f"/v1/approvals/{req.request_id}").json()
        assert body["sla"] == {"due_at": 1060.0, "breached": False, "remaining_seconds": 60.0}
        kinds = [item["kind"] for item in body["evidence"]]
        assert kinds == ["trace_id", "trace_id", "audit_request", "run_id"]
        assert {item["ref"] for item in body["evidence"]} == {"tr-1", "tr-2", "aud-1", "run-1"}
        assert all(item["label"] for item in body["evidence"])
        assert "must-not-leak" not in str(body["evidence"])


def test_email_in_evidence_reference_is_redacted(tmp_path):
    client = _client(tmp_path)
    with client as c:
        c.app.state.approvals = _service(tmp_path)
        req = c.app.state.approvals.create_request("rebuild", context={"trace_id": "user@example.com"})
        body = c.get(f"/v1/approvals/{req.request_id}").json()
        assert body["evidence"][0]["kind"] == "trace_id"
        assert "user@example.com" not in body["evidence"][0]["ref"]


# -- decision history ------------------------------------------------------


def test_history_is_empty_before_decision_and_ordered_after(tmp_path):
    client = _client(tmp_path)
    with client as c:
        svc = _service(tmp_path, clock=_Clock(1000.0))
        c.app.state.approvals = svc
        req = svc.create_request("rebuild")
        empty = c.get(f"/v1/approvals/{req.request_id}/history")
        assert empty.status_code == 200
        assert empty.json()["count"] == 0 and empty.json()["decisions"] == []

        svc.decide(req.request_id, "approved", decided_by="alice", note="looks good")
        history = c.get(f"/v1/approvals/{req.request_id}/history").json()
        assert history["count"] == 1
        entry = history["decisions"][0]
        assert entry["request_id"] == req.request_id
        assert entry["decision"] == "approved"
        assert entry["decided_by"] == "alice"
        assert entry["decided_at"] == 1000.0


def test_history_note_is_redacted(tmp_path):
    client = _client(tmp_path)
    with client as c:
        svc = _service(tmp_path, clock=_Clock(1000.0))
        c.app.state.approvals = svc
        req = svc.create_request("rebuild")
        svc.decide(req.request_id, "rejected", decided_by="bob", note="token sk-secret-token")
        text = c.get(f"/v1/approvals/{req.request_id}/history").text
        assert "sk-secret-token" not in text
        assert "[REDACTED]" in text


def test_history_missing_and_cross_tenant_are_not_found(tmp_path):
    client = _client(tmp_path, tenants=TENANTS_YAML)
    with client as c:
        svc = _service(tmp_path)
        c.app.state.approvals = svc
        other = svc.create_request("rebuild", tenant="beta")
        assert c.get("/v1/approvals/nope/history").status_code == 404
        hidden = c.get(f"/v1/approvals/{other.request_id}/history", headers={"X-Tenant-ID": "acme"})
        assert hidden.status_code == 404


# -- bulk decisions --------------------------------------------------------


def test_bulk_decision_applies_to_all_and_audits_each(tmp_path):
    client = _client(tmp_path, bulk_max=5)
    with client as c:
        svc = _service(tmp_path, clock=_Clock(1000.0))
        c.app.state.approvals = svc
        ids = [svc.create_request("rebuild").request_id for _ in range(3)]
        response = c.post(
            "/v1/approvals:bulk-decision",
            json={"request_ids": ids, "decision": "approved", "decided_by": "alice", "reason": "batch"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 3 and body["applied"] == 3
        assert body["skipped"] == 0 and body["failed"] == 0
        assert all(item["applied"] for item in body["results"])
        assert all(svc.get(item).status == "approved" for item in ids)
        events = [e for e in c.app.state.audit.events(limit=50) if e.get("action") == "approval_decision"]
        assert len(events) == 3


def test_bulk_decision_returns_partial_failures(tmp_path):
    client = _client(tmp_path, bulk_max=5)
    with client as c:
        svc = _service(tmp_path, clock=_Clock(1000.0))
        c.app.state.approvals = svc
        pending = svc.create_request("rebuild")
        already = svc.create_request("rebuild")
        svc.decide(already.request_id, "approved")
        response = c.post(
            "/v1/approvals:bulk-decision",
            json={"request_ids": [pending.request_id, already.request_id, "missing"], "decision": "rejected"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["applied"] == 1 and body["skipped"] == 1 and body["failed"] == 1
        by_id = {item["request_id"]: item for item in body["results"]}
        assert by_id[pending.request_id]["status"] == "rejected"
        assert by_id[already.request_id]["status"] == "approved"
        assert by_id["missing"]["failure_type"] == "approval_not_found"


def test_bulk_decision_rejects_too_many_ids(tmp_path):
    client = _client(tmp_path, bulk_max=2)
    with client as c:
        c.app.state.approvals = _service(tmp_path)
        response = c.post(
            "/v1/approvals:bulk-decision",
            json={"request_ids": ["a", "b", "c"], "decision": "approved"},
        )
        assert response.status_code == 400
        assert response.json()["failure_type"] == "approval_invalid"
        assert "approval_bulk_too_large" in response.json()["failure_tags"]


def test_bulk_decision_requires_non_empty_ids(tmp_path):
    client = _client(tmp_path)
    with client as c:
        c.app.state.approvals = _service(tmp_path)
        response = c.post(
            "/v1/approvals:bulk-decision",
            json={"request_ids": [], "decision": "approved"},
        )
        assert response.status_code == 422


def test_bulk_decision_blocks_cross_tenant_probe(tmp_path):
    client = _client(tmp_path, tenants=TENANTS_YAML)
    with client as c:
        svc = _service(tmp_path)
        c.app.state.approvals = svc
        own = svc.create_request("rebuild", tenant="acme")
        other = svc.create_request("rebuild", tenant="beta")
        response = c.post(
            "/v1/approvals:bulk-decision",
            json={"request_ids": [own.request_id, other.request_id], "decision": "approved"},
            headers={"X-Tenant-ID": "acme"},
        )
        assert response.status_code == 403
        assert "forbidden_tenant_scope" in response.json()["failure_tags"]
        assert svc.get(own.request_id).status == "pending"


def test_bulk_decision_requires_approve_capability(tmp_path):
    denied_cfg = "enabled: true\ndefault_role: viewer\nroles:\n  viewer:\n    capabilities: [query]\n"
    client = _client(tmp_path, access=denied_cfg)
    with client as c:
        c.app.state.approvals = _service(tmp_path)
        response = c.post(
            "/v1/approvals:bulk-decision",
            json={"request_ids": ["x"], "decision": "approved"},
        )
        assert response.status_code == 403
        assert "forbidden_approve" in response.json()["failure_tags"]
