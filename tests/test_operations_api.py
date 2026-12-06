"""Tests for async operations API (issue #279)."""

import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import create_app
from app.operations_api import operation_owner
from core.services.operation_jobs import OperationJobsService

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

API_YAML = """require_api_key: false
api_key: ""
operations:
  enabled: true
  max_workers: 1
  max_operations: 100
  recent_window_seconds: 3600
  store_ttl_seconds: 60
  list_limit_default: 50
  list_limit_max: 100
"""


class _Pipeline:
    def __init__(self, delay=0.0, result=None):
        self.delay = delay
        self.result = result
        self.calls = 0

    def run(self, query, top_k=None, raise_on_failure=None, request_id=None, **kwargs):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.result is not None:
            return dict(self.result, request_id=request_id)
        return {
            "response": f"ok:{query}",
            "request_id": request_id,
            "failure_tags": [],
            "cost": {"estimated_cost_usd": 0.001, "model": "dummy"},
            "latency": {"total_ms": 1.0},
            "observability": {"request_id": request_id, "status": "success"},
            "tenant": kwargs.get("tenant"),
        }


class _RaisingPipeline:
    def __init__(self):
        self.calls = 0

    def run(self, *args, **kwargs):
        self.calls += 1
        raise RuntimeError("pipeline exploded")


class _RecordingStore:
    def __init__(self):
        self.writes = []

    def set(self, key, value, ttl_seconds=None):
        self.writes.append((key, value, ttl_seconds))

    def get(self, key):
        return None

    def list(self, prefix="", limit=1000, **filters):
        return []

    def delete(self, key):
        return False


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def _app(
    tmp_path,
    *,
    pipeline=None,
    api_yaml=None,
    access_yaml=None,
    tenants_yaml=None,
):
    models = _write(tmp_path / "models.yaml", MODELS_YAML)
    retrieval = _write(
        tmp_path / "retrieval.yaml",
        "retrieval:\n  default_retriever: dummy\n  top_k: 3\n  retrievers:\n    dummy:\n      provider: dummy\n"
        "evaluation:\n  enabled: false\n  active_evaluator: dummy\n  evaluators:\n    dummy:\n      provider: dummy\n"
        "reranking:\n  enabled: false\n",
    )
    prompt = tmp_path / "prompt.yaml"
    prompt.write_text(
        "active_prompt_profile: default\nprofiles:\n  default:\n    system_prompt: hi\n"
        "    template: '{query}\\n{context}'\n",
        encoding="utf-8",
    )
    obs = _write(tmp_path / "obs.yaml", "log_level: INFO\nredact_sensitive_data: true\n")
    gov = _write(tmp_path / "gov.yaml", "enabled: true\nmax_cost_per_request_usd: 1\n")
    api = _write(tmp_path / "api.yaml", api_yaml or API_YAML)
    tenants = _write(
        tmp_path / "tenants.yaml",
        tenants_yaml
        or "enabled: false\ndefault_tenant: default\ntenants:\n  default:\n    workspace: default\n    app: default\n",
    )
    access = _write(
        tmp_path / "access.yaml",
        access_yaml
        or "enabled: false\ndefault_role: admin\nroles:\n  admin:\n    capabilities: []\n",
    )
    pipeline = pipeline or _Pipeline()

    def builder(**kwargs):
        return pipeline

    return create_app(
        models_config_path=models,
        retrieval_config_path=retrieval,
        prompt_config_path=prompt,
        governance_config_path=gov,
        observability_config_path=obs,
        api_config_path=api,
        tenants_config_path=tenants,
        access_control_config_path=access,
        pipeline_builder=builder,
    )


def _wait_for_terminal(client, op_id, headers=None, timeout=3.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = client.get(f"/v1/operations/{op_id}", headers=headers or {})
        if resp.status_code == 200:
            last = resp.json()
            if last["status"] in {"completed", "failed", "cancelled"}:
                return last
        time.sleep(0.02)
    return last


def _wait_for_status(client, op_id, status, headers=None, timeout=3.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = client.get(f"/v1/operations/{op_id}", headers=headers or {})
        if resp.status_code == 200:
            last = resp.json()
            if last["status"] == status:
                return last
        time.sleep(0.02)
    return last


def test_submit_async_query_returns_immediate_id_and_completes(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline(delay=0.05))) as client:
        submit = client.post(
            "/v1/operations/query",
            json={"query": "hello", "top_k": 2},
            headers={"X-Client-Session": "sess-1"},
        )
        assert submit.status_code == 202
        body = submit.json()
        assert body["id"]
        assert body["request_id"] == body["id"]
        assert body["status"] in {"queued", "running", "completed"}
        final = _wait_for_terminal(
            client, body["id"], headers={"X-Client-Session": "sess-1"}
        )
        assert final["status"] == "completed"
        assert final["stage"] == "completed"
        assert final["result"]["response"] == "ok:hello"
        assert final["result"]["request_id"] == body["id"]


def test_get_operation_owner_scoped_with_client_session(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline(delay=0.05))) as client:
        op = client.post(
            "/v1/operations/query",
            json={"query": "q"},
            headers={"X-Client-Session": "a"},
        ).json()["id"]
        _wait_for_terminal(client, op, headers={"X-Client-Session": "a"})
        forbidden = client.get(
            f"/v1/operations/{op}", headers={"X-Client-Session": "b"}
        )
        assert forbidden.status_code == 404
        assert forbidden.json()["failure_tags"] == ["operation_not_found"]
        allowed = client.get(f"/v1/operations/{op}", headers={"X-Client-Session": "a"})
        assert allowed.status_code == 200


def test_list_operations_filters_by_status_and_mine(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline())) as client:
        h1 = {"X-Client-Session": "a"}
        h2 = {"X-Client-Session": "b"}
        op1 = client.post(
            "/v1/operations/query", json={"query": "q1"}, headers=h1
        ).json()["id"]
        op2 = client.post(
            "/v1/operations/query", json={"query": "q2"}, headers=h2
        ).json()["id"]
        _wait_for_terminal(client, op1, headers=h1)
        _wait_for_terminal(client, op2, headers=h2)
        mine = client.get(
            "/v1/operations?mine=true&status=completed", headers=h1
        )
        assert mine.status_code == 200
        ids = [o["id"] for o in mine.json()["operations"]]
        assert op1 in ids
        assert op2 not in ids


def test_operations_unified_list_includes_own_experiments(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline())) as client:
        headers = {"X-Client-Session": "a"}
        op = client.post(
            "/v1/operations/query", json={"query": "q"}, headers=headers
        ).json()["id"]
        exp = client.post(
            "/v1/experiments",
            json={"kind": "single", "query": "q", "docs": ["d1"], "retriever_backend": "dummy"},
            headers=headers,
        ).json()["id"]
        _wait_for_terminal(client, op, headers=headers)
        deadline = time.time() + 3
        while time.time() < deadline:
            e = client.get(f"/v1/experiments/{exp}", headers=headers)
            if e.status_code == 200 and e.json()["status"] in {"completed", "failed"}:
                break
            time.sleep(0.02)
        listing = client.get("/v1/operations?mine=true", headers=headers)
        assert listing.status_code == 200
        ids = {o["id"] for o in listing.json()["operations"]}
        assert op in ids
        assert exp in ids
        kinds = {o["kind"] for o in listing.json()["operations"]}
        assert "query" in kinds
        assert "experiment" in kinds


def test_cross_owner_listing_requires_governance_capability(tmp_path):
    access = (
        "enabled: true\ndefault_role: viewer\nroles:\n"
        "  viewer:\n    capabilities: [query]\n"
        "  admin:\n    capabilities: [query, governance]\n"
        "api_keys:\n  viewer-key: viewer\n  admin-key: admin\n"
    )
    with TestClient(_app(tmp_path, access_yaml=access)) as client:
        denied = client.get(
            "/v1/operations?mine=false", headers={"X-API-Key": "viewer-key"}
        )
        assert denied.status_code == 403
        assert denied.json()["failure_tags"] == ["forbidden_operation_scope"]
        allowed = client.get(
            "/v1/operations?mine=false", headers={"X-API-Key": "admin-key"}
        )
        assert allowed.status_code == 200


def test_queue_full_returns_429(tmp_path):
    api = API_YAML.replace("max_workers: 1", "max_workers: 1").replace(
        "max_operations: 100", "max_operations: 1"
    )
    with TestClient(
        _app(tmp_path, pipeline=_Pipeline(delay=0.2), api_yaml=api)
    ) as client:
        first = client.post(
            "/v1/operations/query", json={"query": "one"}
        )
        assert first.status_code == 202
        second = client.post(
            "/v1/operations/query", json={"query": "two"}
        )
        assert second.status_code == 429
        assert second.json()["failure_tags"] == [
            "rate_limited",
            "operation_queue_full",
        ]


def test_failed_result_is_reported_and_recorded_once(tmp_path):
    failed = {
        "error": "boom",
        "failure_type": "unknown_failure",
        "failure_tags": ["upstream_failure"],
        "observability": {"status": "failed"},
    }
    with TestClient(_app(tmp_path, pipeline=_Pipeline(result=failed))) as client:
        op = client.post("/v1/operations/query", json={"query": "bad"}).json()["id"]
        final = _wait_for_terminal(client, op)
        assert final["status"] == "failed"
        assert final["failure_type"] == "unknown_failure"
        metrics = client.get("/v1/metrics").json()
        assert metrics["total_runs"] == 1
        assert metrics["failures_by_type"].get("unknown_failure") == 1


def test_runner_exception_is_recorded_as_failed(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_RaisingPipeline())) as client:
        op = client.post("/v1/operations/query", json={"query": "boom"}).json()["id"]
        final = _wait_for_terminal(client, op)
        assert final["status"] == "failed"
        assert "pipeline exploded" in final["error"]
        metrics = client.get("/v1/metrics").json()
        assert metrics["total_runs"] == 1


def test_sync_query_endpoints_unchanged(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline())) as client:
        r1 = client.post("/v1/query", json={"query": "sync"})
        r2 = client.post("/query", json={"query": "legacy"})
        assert r1.status_code == 200
        assert r1.json()["response"] == "ok:sync"
        assert r2.status_code == 200
        assert r2.json()["response"] == "ok:legacy"


def test_async_completion_records_run_history(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline())) as client:
        headers = {"X-Client-Session": "a"}
        op = client.post(
            "/v1/operations/query", json={"query": "history"}, headers=headers
        ).json()["id"]
        final = _wait_for_terminal(client, op, headers=headers)
        assert final["status"] == "completed"
        metrics = client.get("/v1/metrics")
        assert metrics.status_code == 200
        assert metrics.json()["total_runs"] == 1
        assert metrics.json()["operations"]["total"] >= 1


def test_disabled_operations_returns_503(tmp_path):
    api = API_YAML.replace("enabled: true", "enabled: false")
    with TestClient(_app(tmp_path, api_yaml=api)) as client:
        submit = client.post("/v1/operations/query", json={"query": "q"})
        assert submit.status_code == 503
        assert submit.json()["failure_type"] == "not_ready"


def test_recent_window_is_bounded(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline())) as client:
        resp = client.get("/v1/operations?recent_window_seconds=99999999")
        assert resp.status_code == 422


def test_operation_owner_prefers_authenticated_subject():
    request = SimpleNamespace(
        state=SimpleNamespace(subject="alice", tenant_id="tenant-a"),
        headers={"X-Client-Session": "spoof"},
    )
    assert operation_owner(request) == "subject:alice"


def test_operation_owner_session_is_tenant_qualified():
    request = SimpleNamespace(
        state=SimpleNamespace(subject=None, tenant_id="tenant-a"),
        headers={"X-Client-Session": "session-1"},
    )
    assert operation_owner(request) == "session:tenant-a:session-1"


def test_store_persistence_uses_ttl_and_never_stores_payload():
    store = _RecordingStore()
    service = OperationJobsService(
        max_workers=1,
        max_operations=5,
        store=store,
        store_ttl_seconds=12,
    )
    try:
        entry = service.submit_query(
            request_id="op-ttl",
            kind="query",
            owner="session:t:s",
            tenant="t",
            workspace=None,
            app=None,
            payload={"query": "sk-secret-value", "top_k": 1},
            runner=lambda: {"response": "done"},
        )
        assert entry["status"] == "queued"
        deadline = time.time() + 2
        while time.time() < deadline:
            final = service.get("op-ttl")
            if final and final["status"] == "completed":
                break
            time.sleep(0.01)
        assert final["status"] == "completed"
        assert store.writes
        for _key, value, ttl in store.writes:
            assert ttl == 12
            assert "sk-secret-value" not in str(value)
            assert "payload" not in value
    finally:
        service.shutdown()


def test_list_operations_filters_by_kind_and_created_after(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline())) as client:
        headers = {"X-Client-Session": "a"}
        op = client.post(
            "/v1/operations/query", json={"query": "q"}, headers=headers
        ).json()["id"]
        exp = client.post(
            "/v1/experiments",
            json={"kind": "single", "query": "q", "docs": ["d1"], "retriever_backend": "dummy"},
            headers=headers,
        ).json()["id"]
        _wait_for_terminal(client, op, headers=headers)
        _wait_for_terminal(client, exp, headers=headers)
        created = client.get(f"/v1/operations/{op}", headers=headers).json()["created_at"]

        after = client.get(
            f"/v1/operations?kind=query&created_after={created + 0.001}",
            headers=headers,
        )
        assert after.status_code == 200
        assert op not in [item["id"] for item in after.json()["operations"]]

        queries = client.get(
            f"/v1/operations?kind=query&created_after={created - 1}",
            headers=headers,
        )
        assert queries.status_code == 200
        query_ids = [item["id"] for item in queries.json()["operations"]]
        assert op in query_ids
        assert exp not in query_ids

        experiments = client.get(
            f"/v1/operations?kind=experiment&created_after={created - 1}",
            headers=headers,
        )
        assert experiments.status_code == 200
        experiment_ids = [item["id"] for item in experiments.json()["operations"]]
        assert exp in experiment_ids
        assert op not in experiment_ids


def test_list_operations_sorts_and_paginates_deterministically(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline())) as client:
        headers = {"X-Client-Session": "a"}
        ids = []
        for index in range(3):
            ids.append(
                client.post(
                    "/v1/operations/query",
                    json={"query": f"q{index}"},
                    headers=headers,
                ).json()["id"]
            )
        for op_id in ids:
            assert _wait_for_terminal(client, op_id, headers=headers)["status"] == "completed"

        asc = client.get(
            "/v1/operations?sort_by=created_at&order=asc&page_size=100",
            headers=headers,
        ).json()
        asc_keys = [(item["created_at"], item["id"]) for item in asc["operations"]]
        assert asc_keys == sorted(asc_keys)

        desc = client.get(
            "/v1/operations?sort_by=created_at&order=desc&page_size=100",
            headers=headers,
        ).json()
        desc_keys = [(item["created_at"], item["id"]) for item in desc["operations"]]
        assert desc_keys == sorted(desc_keys, reverse=True)

        page1 = client.get(
            "/v1/operations?sort_by=created_at&order=asc&page=1&page_size=2",
            headers=headers,
        ).json()
        assert page1["count"] == 2
        assert page1["total"] == 3
        assert page1["page"] == 1
        assert page1["page_size"] == 2
        assert page1["has_more"] is True

        page2 = client.get(
            "/v1/operations?sort_by=created_at&order=asc&page=2&page_size=2",
            headers=headers,
        ).json()
        assert page2["count"] == 1
        assert page2["has_more"] is False
        assert page1["operations"][-1]["id"] != page2["operations"][0]["id"]

        for query in (
            "page=0",
            "page_size=0",
            "created_after=-1",
            "sort_by=bogus",
            "order=sideways",
        ):
            assert client.get(f"/v1/operations?{query}", headers=headers).status_code == 422


def test_owner_filter_is_scoped_and_needs_governance_for_cross_owner(tmp_path):
    access = (
        "enabled: true\ndefault_role: viewer\nroles:\n"
        "  viewer:\n    capabilities: [query]\n"
        "  admin:\n    capabilities: [query, governance]\n"
        "api_keys:\n  admin-key: admin\n"
    )
    with TestClient(_app(tmp_path, access_yaml=access)) as client:
        ha = {"X-Client-Session": "a"}
        hb = {"X-Client-Session": "b"}
        op_a = client.post("/v1/operations/query", json={"query": "a"}, headers=ha).json()["id"]
        op_b = client.post("/v1/operations/query", json={"query": "b"}, headers=hb).json()["id"]
        _wait_for_terminal(client, op_a, headers=ha)
        _wait_for_terminal(client, op_b, headers=hb)

        cross_owner = client.get(
            "/v1/operations?mine=true&owner=session:default:b", headers=ha
        )
        assert cross_owner.status_code == 403
        assert cross_owner.json()["failure_tags"] == ["forbidden_operation_scope"]

        admin = client.get(
            "/v1/operations?mine=false&owner=session:default:a",
            headers={"X-API-Key": "admin-key"},
        )
        assert admin.status_code == 200
        ids = [item["id"] for item in admin.json()["operations"]]
        assert op_a in ids
        assert op_b not in ids


def test_tenant_filter_is_scoped(tmp_path):
    tenants_yaml = """enabled: true
default_tenant: default
tenants:
  default:
    workspace: default
    app: default
  tenant-a:
    workspace: a-prod
    app: support
  tenant-b:
    workspace: b-prod
    app: support
"""
    with TestClient(_app(tmp_path, tenants_yaml=tenants_yaml)) as client:
        ha = {"X-Tenant-ID": "tenant-a", "X-Client-Session": "s"}
        hb = {"X-Tenant-ID": "tenant-b", "X-Client-Session": "s"}
        op_a = client.post("/v1/operations/query", json={"query": "a"}, headers=ha).json()["id"]
        op_b = client.post("/v1/operations/query", json={"query": "b"}, headers=hb).json()["id"]
        _wait_for_terminal(client, op_a, headers=ha)
        _wait_for_terminal(client, op_b, headers=hb)

        scoped = client.get("/v1/operations?tenant=tenant-a", headers=ha)
        assert scoped.status_code == 200
        ids = [item["id"] for item in scoped.json()["operations"]]
        assert op_a in ids
        assert op_b not in ids

        mismatch = client.get("/v1/operations?tenant=tenant-b", headers=ha)
        assert mismatch.status_code == 403
        assert mismatch.json()["failure_tags"] == ["forbidden_operation_scope"]


def test_cancel_queued_operation_is_owner_scoped(tmp_path):
    pipeline = _Pipeline(delay=0.35)
    with TestClient(_app(tmp_path, pipeline=pipeline)) as client:
        ha = {"X-Client-Session": "a"}
        hb = {"X-Client-Session": "b"}
        first = client.post("/v1/operations/query", json={"query": "first"}, headers=ha).json()["id"]
        assert _wait_for_status(client, first, "running", headers=ha)["status"] == "running"
        second = client.post("/v1/operations/query", json={"query": "second"}, headers=hb).json()["id"]
        queued = client.get(f"/v1/operations/{second}", headers=hb).json()
        assert queued["status"] == "queued"

        denied = client.post(f"/v1/operations/{second}:cancel", headers=ha)
        assert denied.status_code == 404
        assert denied.json()["failure_tags"] == ["operation_not_found"]

        cancelled = client.post(f"/v1/operations/{second}:cancel", headers=hb)
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        assert _wait_for_terminal(client, second, headers=hb)["status"] == "cancelled"
        assert _wait_for_terminal(client, first, headers=ha, timeout=5.0)["status"] == "completed"
        assert pipeline.calls == 1


def test_cancel_running_or_terminal_operation_conflicts(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline(delay=0.2))) as client:
        op = client.post("/v1/operations/query", json={"query": "q"}).json()["id"]
        assert _wait_for_status(client, op, "running")["status"] == "running"

        running = client.post(f"/v1/operations/{op}:cancel")
        assert running.status_code == 409
        assert running.json()["failure_type"] == "invalid_request"
        assert "operation_cancel_conflict" in running.json()["failure_tags"]
        assert _wait_for_terminal(client, op)["status"] == "completed"

        terminal = client.post(f"/v1/operations/{op}:cancel")
        assert terminal.status_code == 409
        assert "invalid_operation_state" in terminal.json()["failure_tags"]


def test_operation_events_are_redacted_metadata_only(tmp_path):
    failed = {
        "error": "boom-secret",
        "failure_type": "unknown_failure",
        "failure_tags": ["upstream_failure"],
        "observability": {"status": "failed"},
    }
    with TestClient(_app(tmp_path, pipeline=_Pipeline(result=failed))) as client:
        op = client.post(
            "/v1/operations/query", json={"query": "sk-query-secret"}
        ).json()["id"]
        assert _wait_for_terminal(client, op)["status"] == "failed"

        response = client.get(f"/v1/operations/{op}:events")
        assert response.status_code == 200
        body = response.json()
        assert body["count"] == len(body["events"])
        statuses = [event["status"] for event in body["events"]]
        assert statuses == ["queued", "running", "failed"]
        assert body["events"][-1]["failure_type"] == "unknown_failure"
        assert body["events"][-1]["failure_tags"] == ["upstream_failure"]
        allowed = {
            "timestamp",
            "status",
            "stage",
            "message",
            "percent",
            "failure_type",
            "failure_tags",
            "request_id",
            "kind",
            "tenant",
        }
        for event in body["events"]:
            assert set(event).issubset(allowed)
        assert "sk-query-secret" not in response.text
        assert "boom-secret" not in response.text
        assert "observability" not in response.text


def test_experiment_operations_expose_events(tmp_path):
    with TestClient(_app(tmp_path, pipeline=_Pipeline())) as client:
        headers = {"X-Client-Session": "a"}
        exp = client.post(
            "/v1/experiments",
            json={"kind": "single", "query": "sk-exp-secret", "docs": ["d1"], "retriever_backend": "dummy"},
            headers=headers,
        ).json()["id"]
        assert _wait_for_terminal(client, exp, headers=headers)["status"] in {
            "completed",
            "failed",
        }
        response = client.get(f"/v1/operations/{exp}:events", headers=headers)
        assert response.status_code == 200
        statuses = [event["status"] for event in response.json()["events"]]
        assert statuses[0] == "queued"
        assert statuses[-1] in {"completed", "failed"}
        assert "sk-exp-secret" not in response.text
