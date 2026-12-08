"""UI approvals server parity tests (#376, on top of #314)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import pytest

from ui import approval_view
from ui.approvals import (
    ANY_VALUE,
    approval_filter_options,
    approval_server_params,
    approval_sort_params,
    bulk_decision_payload,
    bulk_result_from_server,
    bulk_summary,
    evidence_links,
    server_pagination,
    sla_bucket,
)
from ui.journeys import DEMO_REQUEST_ID, demo_fixture

REPO_BASE = Path(__file__).resolve().parents[1]
APP_PATH = REPO_BASE / "ui" / "app.py"
NOW = 1_700_000_000.0

POLICIES_YAML = """
enabled: false
engine: cel
bundles: []
dry_run: false
hitl:
  enabled: true
  require_approval_for: ["pipeline_rebuild", "model_swap"]
  sla_seconds: 86400
"""

TENANTS_YAML = """
enabled: true
default_tenant: acme
tenants:
  acme:
    workspace: acme-prod
    app: console
  beta:
    workspace: beta-dev
    app: beta-app
"""


class _FakePipeline:
    def run(self, query, top_k=None, raise_on_failure=None, request_id=None):
        return {
            "response": f"echo:{query}",
            "failure_tags": [],
            "retrieved_docs": [],
            "retrieved_docs_with_scores": [],
            "cost": {"estimated_cost_usd": 0.0},
            "latency": {"total_ms": 1.0},
            "observability": {"status": "success"},
        }


def _policy_path(tmp_path: Path) -> Path:
    path = tmp_path / "policies.yaml"
    path.write_text(POLICIES_YAML, encoding="utf-8")
    return path


def _service(tmp_path: Path):
    from core.services.approval import ApprovalService

    return ApprovalService(config_path=str(_policy_path(tmp_path)), clock=lambda: NOW)


def _seed(service):
    first = service.create_request(
        "pipeline_rebuild",
        context={"trace_id": "trace-1", "audit_request_id": "audit-1"},
        reason="Canary promotion",
        tenant="tenant-a",
        requester="alice",
        workspace="ws-1",
        app="console",
    )
    second = service.create_request(
        "model_swap",
        context={"run_id": "run-2"},
        reason="Model change",
        tenant="tenant-a",
        requester="bob",
        workspace="ws-1",
        app="console",
    )
    decided = service.create_request(
        "pipeline_rebuild",
        reason="Already reviewed",
        tenant="tenant-a",
        requester="alice",
    )
    service.decide(decided.request_id, "approved", decided_by="reviewer", note="ok")
    return first, second, decided


@pytest.fixture()
def approvals_api(tmp_path, monkeypatch):
    pytest.importorskip("requests")
    from fastapi.testclient import TestClient

    import ui.client as client_module
    from app.main import create_app

    app = create_app(pipeline_builder=lambda **_ignored: _FakePipeline())
    test_client = TestClient(app)
    test_client.__enter__()
    service = _service(tmp_path)
    first, second, decided = _seed(service)
    test_client.app.state.approvals = service

    def fake_request(method, url, headers=None, timeout=None, **kwargs):
        path = urlparse(url).path
        return test_client.request(method, path, headers=headers or {}, **kwargs)

    monkeypatch.setattr(client_module.requests, "request", fake_request)
    client = client_module.ApiClient(base_url="http://testserver")
    yield client, service, first, second, decided
    test_client.__exit__(None, None, None)


@pytest.fixture()
def tenant_api(tmp_path, monkeypatch):
    pytest.importorskip("requests")
    from fastapi.testclient import TestClient

    import ui.client as client_module
    from app.main import create_app

    tenants = tmp_path / "tenants.yaml"
    tenants.write_text(TENANTS_YAML, encoding="utf-8")
    app = create_app(
        tenants_config_path=str(tenants),
        pipeline_builder=lambda **_ignored: _FakePipeline(),
    )
    test_client = TestClient(app)
    test_client.__enter__()
    service = _service(tmp_path)
    acme = service.create_request("pipeline_rebuild", tenant="acme", requester="amy")
    beta = service.create_request("pipeline_rebuild", tenant="beta", requester="bob")
    test_client.app.state.approvals = service

    def fake_request(method, url, headers=None, timeout=None, **kwargs):
        path = urlparse(url).path
        scoped = dict(headers or {})
        scoped["X-Tenant-ID"] = "acme"
        return test_client.request(method, path, headers=scoped, **kwargs)

    monkeypatch.setattr(client_module.requests, "request", fake_request)
    client = client_module.ApiClient(base_url="http://testserver")
    yield client, acme, beta
    test_client.__exit__(None, None, None)


def test_server_filter_and_pagination_helpers() -> None:
    assert approval_sort_params("Oldest first") == {
        "sort_by": "created_at",
        "order": "asc",
    }
    params = approval_server_params(
        status="pending",
        action="pipeline_rebuild",
        policy="p-1",
        requester="alice",
        tenant="tenant-a",
        age="> 4 hours",
        sort="Longest pending first",
        page=2,
        page_size=25,
        now=NOW,
    )
    assert params == {
        "status": "pending",
        "action": "pipeline_rebuild",
        "policy": "p-1",
        "requester": "alice",
        "tenant": "tenant-a",
        "created_before": NOW - 4 * 3600,
        "sort_by": "created_at",
        "order": "asc",
        "page": 2,
        "page_size": 25,
    }
    all_params = approval_server_params(
        status="all", action=ANY_VALUE, page=0, page_size=1000
    )
    assert "status" not in all_params
    assert all_params["page"] == 1
    assert all_params["page_size"] == 100

    page = server_pagination(
        {
            "requests": [{"request_id": f"r-{index}"} for index in range(2)],
            "total": 5,
            "page": 2,
            "page_size": 2,
            "pages": 3,
        }
    )
    assert page == {
        "items": [{"request_id": "r-0"}, {"request_id": "r-1"}],
        "page": 2,
        "page_size": 2,
        "total": 5,
        "pages": 3,
        "start": 2,
        "end": 4,
        "has_prev": True,
        "has_next": True,
    }

    options = approval_filter_options(
        [{"policy": {"policy_id": "p-1", "bundle": "core"}}]
    )
    assert options["policy_ids"] == ["p-1"]
    assert options["policies"] == ["core", "p-1"]


def test_server_sla_precedes_age_thresholds() -> None:
    base = {"status": "pending", "created_at": NOW - 30 * 3600}
    assert (
        sla_bucket(
            {**base, "sla": {"breached": True, "remaining_seconds": 0}}, NOW
        )
        == "critical"
    )
    assert (
        sla_bucket(
            {**base, "sla": {"breached": False, "remaining_seconds": 3600}}, NOW
        )
        == "warning"
    )
    assert (
        sla_bucket(
            {**base, "sla": {"breached": False, "remaining_seconds": 20_000}}, NOW
        )
        == "ok"
    )
    assert (
        sla_bucket(
            {**base, "sla": {"due_at": None, "breached": False, "remaining_seconds": None}},
            NOW,
        )
        == "critical"
    )


def test_server_evidence_and_decision_history_render() -> None:
    record = {
        "request_id": "apr-1",
        "status": "approved",
        "decided_by": "alice",
        "evidence": [
            {"kind": "trace_id", "ref": "trace-1", "label": "Trace"},
            {"kind": "audit_request", "ref": "audit-1", "label": "Audit"},
            {"kind": "run_id", "ref": "run-1", "label": "Run"},
        ],
        "history": {
            "count": 1,
            "decisions": [
                {
                    "request_id": "apr-1",
                    "decision": "approved",
                    "decided_by": "alice",
                    "note": "<script>x</script>",
                    "decided_at": NOW,
                }
            ],
        },
    }
    links = evidence_links(record)
    assert {(row["kind"], row["value"]) for row in links} == {
        ("trace_id", "trace-1"),
        ("audit_request_id", "audit-1"),
        ("run_id", "run-1"),
    }
    evidence_html = approval_view.wireframe_evidence_markdown(record, links)
    assert "audit-1" in evidence_html
    assert "?screen=Audit" in evidence_html
    history_html = approval_view.decision_history_markdown(record)
    assert "Decision 1: approved" in history_html
    assert "alice" in history_html
    assert "&lt;script&gt;" in history_html
    assert "<script>" not in history_html


def test_bulk_server_results_and_payload() -> None:
    payload = bulk_decision_payload(
        ["a", "a", "b"], "approved", "alice", "batch review"
    )
    assert payload == {
        "request_ids": ["a", "b"],
        "decision": "approved",
        "decided_by": "alice",
        "reason": "batch review",
    }
    with pytest.raises(ValueError):
        bulk_decision_payload([], "approved")

    rows = [
        bulk_result_from_server(
            {"request_id": "a", "status": "approved", "applied": True}, "approved"
        ),
        bulk_result_from_server(
            {
                "request_id": "b",
                "status": "approved",
                "applied": False,
                "message": "Approval request is not pending.",
            },
            "approved",
        ),
        bulk_result_from_server(
            {
                "request_id": "c",
                "status": "not_found",
                "failure_type": "approval_not_found",
                "message": "token sk-leak",
            },
            "approved",
        ),
    ]
    assert rows[0]["outcome"] == "succeeded"
    assert rows[1]["outcome"] == "failed"
    assert rows[1]["failure_type"] == "not_applied"
    assert "not pending" in rows[1]["detail"]
    assert "sk-leak" not in rows[2]["detail"]
    assert bulk_summary(rows) == {
        "total": 3,
        "succeeded": 1,
        "failed": 2,
        "failed_ids": ["b", "c"],
    }


def test_client_consumes_server_filters_sla_evidence_history_and_bulk(
    approvals_api,
) -> None:
    client, _service, first, second, decided = approvals_api

    page = client.approvals(page_size=2, sort_by="created_at", order="asc")
    assert page.ok
    assert page.data["total"] == 3
    assert page.data["count"] == 2
    assert page.data["pages"] == 2
    assert page.data["sort_by"] == "created_at"
    assert page.data["order"] == "asc"
    page_ids = {item["request_id"] for item in page.data["requests"]}
    assert len(page_ids) == 2
    assert page_ids <= {first.request_id, second.request_id, decided.request_id}

    filtered = client.approvals(
        status="pending",
        action="pipeline_rebuild",
        requester="alice",
        tenant="tenant-a",
        created_before=NOW + 1,
        page_size=10,
    )
    assert filtered.ok
    assert [item["request_id"] for item in filtered.data["requests"]] == [
        first.request_id
    ]

    detail = client.approval(first.request_id)
    assert detail.ok
    assert detail.data["sla"]["due_at"] == NOW + 86400
    assert detail.data["sla"]["breached"] is False
    assert {item["kind"] for item in detail.data["evidence"]} == {
        "trace_id",
        "audit_request",
    }

    history = client.approval_history(decided.request_id)
    assert history.ok
    assert history.data["count"] == 1
    decision = history.data["decisions"][0]
    assert decision["decision"] == "approved"
    assert decision["decided_by"] == "reviewer"
    assert decision["note"] == "ok"

    bulk = client.bulk_decide_approvals(
        [first.request_id, second.request_id, "missing-request"],
        "approved",
        decided_by="alice",
        reason="batch",
    )
    assert bulk.ok
    assert bulk.data["total"] == 3
    assert bulk.data["applied"] == 2
    assert bulk.data["failed"] == 1
    by_id = {item["request_id"]: item for item in bulk.data["results"]}
    assert by_id[first.request_id]["applied"] is True
    assert by_id[second.request_id]["applied"] is True
    assert by_id["missing-request"]["failure_type"] == "approval_not_found"


def test_client_tenant_scope_rejects_list_and_bulk_widening(tenant_api) -> None:
    client, _acme, beta = tenant_api
    forbidden_list = client.approvals(tenant="beta")
    assert not forbidden_list.ok
    assert forbidden_list.status_code == 403
    assert forbidden_list.failure_type == "forbidden"
    assert "forbidden_tenant_scope" in forbidden_list.failure_tags

    forbidden_bulk = client.bulk_decide_approvals([beta.request_id], "approved")
    assert not forbidden_bulk.ok
    assert forbidden_bulk.status_code == 403
    assert "forbidden_tenant_scope" in forbidden_bulk.failure_tags


def test_app_wires_server_approval_contract() -> None:
    source = APP_PATH.read_text(encoding="utf-8")
    start = source.index("def screen_approvals")
    end = source.index("\ndef ", start + 1)
    body = source[start:end]
    for token in (
        "approval_server_params(",
        "server_pagination(",
        "api.approval_history(",
        "api.bulk_decide_approvals(",
        "bulk_result_from_server(",
        "bulk_decision_payload(",
        "applied by the server",
        "enforces tenant scoping",
        "non-atomically",
        "per-request outcomes",
    ):
        assert token in body
    assert "Filters are display-only" not in body
    assert "submitted one at a time" not in body


def test_demo_approval_fixtures_cover_server_contract() -> None:
    listing = demo_fixture("/v1/approvals")
    record = listing["requests"][0]
    assert record["sla"]["remaining_seconds"] == 86400
    assert {item["kind"] for item in record["evidence"]} == {
        "trace_id",
        "audit_request",
    }

    history = demo_fixture(f"/v1/approvals/{DEMO_REQUEST_ID}/history")
    assert history["count"] == 1
    assert history["decisions"][0]["decision"] == "approved"

    bulk = demo_fixture(
        "/v1/approvals:bulk-decision",
        method="POST",
        payload={"request_ids": ["a", "b"], "decision": "approved"},
    )
    assert bulk["applied"] == 2
    assert bulk["failed"] == 0
    assert [item["request_id"] for item in bulk["results"]] == ["a", "b"]
