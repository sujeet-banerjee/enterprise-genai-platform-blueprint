"""Tests for the async rebuild-and-run operation (issue #317)."""

import time

from fastapi.testclient import TestClient

from app.main import create_app
from app.whatif_api import REBUILD_RUN_STAGE_PROGRESS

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
allow_rebuild: true
operations:
  enabled: true
  max_workers: 1
  max_operations: 100
  recent_window_seconds: 3600
  store_ttl_seconds: 60
  list_limit_default: 50
  list_limit_max: 100
"""

AUDIT_YAML = """enabled: true
path: ""
max_entries: 100
"""


class _Pipeline:
    def __init__(self, delay=0.0, result=None):
        self.delay = delay
        self._result = result
        self.calls = 0

    def run(self, query, top_k=None, raise_on_failure=None, request_id=None, **kwargs):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self._result is not None:
            body = dict(self._result)
            body.setdefault("failure_tags", [])
            body.setdefault("request_id", request_id)
            return body
        return {
            "response": f"ok:{query}",
            "request_id": request_id,
            "failure_tags": [],
            "cost": {"estimated_cost_usd": 0.001, "model": "dummy"},
            "latency": {"total_ms": 1.0},
            "observability": {"request_id": request_id, "status": "success"},
        }


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def _app(
    tmp_path,
    *,
    pipeline=None,
    builder=None,
    allow_rebuild=True,
    audit_yaml=None,
    tenants_yaml=None,
):
    models = _write(tmp_path / "models.yaml", MODELS_YAML)
    retrieval = _write(
        tmp_path / "retrieval.yaml",
        "retrieval:\n  default_retriever: dummy\n  top_k: 3\n  retrievers:\n    dummy:\n      provider: dummy\n"
        "evaluation:\n  enabled: false\n  active_evaluator: dummy\n  evaluators:\n    dummy:\n      provider: dummy\n"
        "reranking:\n  enabled: false\n",
    )
    prompt = _write(
        tmp_path / "prompt.yaml",
        "active_prompt_profile: default\nprofiles:\n  default:\n    system_prompt: hi\n"
        "    template: '{query}\\n{context}'\n",
    )
    obs = _write(tmp_path / "obs.yaml", "log_level: INFO\nredact_sensitive_data: true\n")
    gov = _write(tmp_path / "gov.yaml", "enabled: true\nmax_cost_per_request_usd: 1\n")
    api = _write(
        tmp_path / "api.yaml",
        API_YAML if allow_rebuild else API_YAML.replace("allow_rebuild: true", "allow_rebuild: false"),
    )
    audit = _write(tmp_path / "audit.yaml", audit_yaml or "enabled: false\n")
    tenants = _write(
        tmp_path / "tenants.yaml",
        tenants_yaml
        or "enabled: false\ndefault_tenant: default\ntenants:\n  default:\n    workspace: default\n    app: default\n",
    )
    access = _write(
        tmp_path / "access.yaml",
        "enabled: false\ndefault_role: admin\nroles:\n  admin:\n    capabilities: []\n",
    )
    pipeline = pipeline or _Pipeline()
    if builder is None:

        def builder(**kwargs):
            return pipeline

    return create_app(
        models_config_path=models,
        retrieval_config_path=retrieval,
        prompt_config_path=prompt,
        governance_config_path=gov,
        observability_config_path=obs,
        api_config_path=api,
        audit_config_path=audit,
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


def _wait_for_running(client, op_id, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/v1/operations/{op_id}")
        if resp.status_code == 200 and resp.json()["status"] == "running":
            return resp.json()
        time.sleep(0.02)
    return None


def test_disabled_rebuild_returns_403(tmp_path):
    with TestClient(_app(tmp_path, allow_rebuild=False)) as client:
        resp = client.post(
            "/v1/operations:rebuild-and-run", json={"query": "hello"}
        )
        assert resp.status_code == 403
        body = resp.json()
        assert body["failure_tags"] == ["rebuild_disabled"]
        # Nothing was enqueued.
        listing = client.get("/v1/operations").json()
        assert listing["total"] == 0


def test_governance_override_requires_opt_in(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        resp = client.post(
            "/v1/operations:rebuild-and-run",
            json={
                "query": "hello",
                "governance": {"max_cost_per_request_usd": 2},
            },
        )
        assert resp.status_code == 400
        assert resp.json()["failure_tags"] == ["governance_override_requires_opt_in"]


def test_governance_override_allowed_when_opted_in(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        submit = client.post(
            "/v1/operations:rebuild-and-run",
            json={
                "query": "hello",
                "governance": {"max_cost_per_request_usd": 2},
                "allow_governance_override": True,
            },
        )
        assert submit.status_code == 202
        final = _wait_for_terminal(client, submit.json()["id"])
        assert final["status"] == "completed"
        assert final["result"]["governance_overrides_applied"] is True


def test_success_emits_deterministic_progress_and_result(tmp_path):
    pipeline = _Pipeline()
    with TestClient(_app(tmp_path, pipeline=pipeline)) as client:
        submit = client.post(
            "/v1/operations:rebuild-and-run",
            json={"query": "hello", "top_k": 2},
        )
        assert submit.status_code == 202
        op_id = submit.json()["id"]
        assert submit.json()["kind"] == "rebuild_and_run"

        final = _wait_for_terminal(client, op_id)
        assert final["status"] == "completed"
        result = final["result"]
        assert result["config_revision"] == 1
        assert result["query"]["response"] == "ok:hello"
        assert result["query_status"] == 200
        assert "components" in result
        assert pipeline.calls == 1

        assert final["progress"]["stage"] == "completed"
        assert final["progress"]["percent"] == 100

        events = client.get(f"/v1/operations/{op_id}:events").json()["events"]
        observed = {
            event["stage"]: event["percent"]
            for event in events
            if event.get("stage") in REBUILD_RUN_STAGE_PROGRESS
        }
        assert observed == REBUILD_RUN_STAGE_PROGRESS


def test_failure_before_swap_keeps_live_pipeline(tmp_path):
    original = _Pipeline()
    calls = {"n": 0}

    def builder(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return original
        raise RuntimeError("cannot build candidate")

    with TestClient(_app(tmp_path, builder=builder)) as client:
        submit = client.post(
            "/v1/operations:rebuild-and-run", json={"query": "hello"}
        )
        assert submit.status_code == 202
        final = _wait_for_terminal(client, submit.json()["id"])
        assert final["status"] == "failed"
        assert "invalid_rebuild_config" in final["failure_tags"]
        # The old pipeline keeps serving and was never queried.
        assert client.app.state.pipeline is original
        assert client.app.state.config_revision == 0
        assert original.calls == 0

        events = client.get(
            f"/v1/operations/{final['id']}:events"
        ).json()["events"]
        stages = {event.get("stage") for event in events}
        assert "config_write" in stages
        assert "component_build" not in stages
        assert "pipeline_swap" not in stages
        assert "query" not in stages


def test_cancel_queued_rebuild_and_run(tmp_path):
    slow = _Pipeline(delay=0.8)
    with TestClient(_app(tmp_path, pipeline=slow)) as client:
        blocker = client.post(
            "/v1/operations/query", json={"query": "blocker"}
        ).json()["id"]
        assert _wait_for_running(client, blocker) is not None

        submit = client.post(
            "/v1/operations:rebuild-and-run", json={"query": "queued"}
        )
        assert submit.status_code == 202
        op_id = submit.json()["id"]
        # Worker is busy with the blocker, so this stays queued and cancels.
        cancel = client.post(f"/v1/operations/{op_id}:cancel")
        assert cancel.status_code == 200
        assert cancel.json()["status"] == "cancelled"

        _wait_for_terminal(client, blocker)


def test_owner_scoped_access_and_listing(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        submit = client.post(
            "/v1/operations:rebuild-and-run",
            json={"query": "hello"},
            headers={"X-Client-Session": "a"},
        )
        op_id = submit.json()["id"]
        _wait_for_terminal(client, op_id, headers={"X-Client-Session": "a"})

        other = client.get(
            f"/v1/operations/{op_id}", headers={"X-Client-Session": "b"}
        )
        assert other.status_code == 404
        assert other.json()["failure_tags"] == ["operation_not_found"]

        listing = client.get(
            "/v1/operations?kind=rebuild_and_run&mine=true",
            headers={"X-Client-Session": "a"},
        ).json()
        assert listing["total"] == 1


def test_tenant_isolation(tmp_path):
    tenants_yaml = (
        "enabled: true\ndefault_tenant: a\ntenants:\n"
        "  a:\n    workspace: wa\n    app: appa\n"
        "  b:\n    workspace: wb\n    app: appb\n"
    )
    with TestClient(_app(tmp_path, tenants_yaml=tenants_yaml)) as client:
        submit = client.post(
            "/v1/operations:rebuild-and-run",
            json={"query": "hello"},
            headers={"X-Tenant-ID": "a"},
        )
        assert submit.status_code == 202
        op_id = submit.json()["id"]
        assert submit.json()["tenant"] == "a"
        _wait_for_terminal(client, op_id, headers={"X-Tenant-ID": "a"})

        cross = client.get(
            f"/v1/operations/{op_id}", headers={"X-Tenant-ID": "b"}
        )
        assert cross.status_code == 404


def test_operation_state_never_stores_raw_query(tmp_path):
    fixed = _Pipeline(result={"response": "ok", "failure_tags": []})
    with TestClient(_app(tmp_path, pipeline=fixed)) as client:
        secret = "sk-do-not-store-me"
        submit = client.post(
            "/v1/operations:rebuild-and-run", json={"query": secret}
        )
        op_id = submit.json()["id"]
        _wait_for_terminal(client, op_id)

        entry = client.app.state.operations.get(op_id)
        assert "payload" not in entry
        assert all(secret not in str(field) for field in entry["requested_fields"])
        assert secret not in str(entry["requested_fields"])
        # Field names are retained so the UI can describe the submission.
        assert "query" in entry["requested_fields"]


def test_audit_records_rebuild_and_run(tmp_path):
    with TestClient(_app(tmp_path, audit_yaml=AUDIT_YAML)) as client:
        submit = client.post(
            "/v1/operations:rebuild-and-run", json={"query": "hello"}
        )
        final = _wait_for_terminal(client, submit.json()["id"])
        assert final["status"] == "completed"

        events = client.get("/v1/audit?event_type=config").json()["events"]
        actions = {(event.get("action"), event.get("outcome")) for event in events}
        assert ("rebuild_and_run", "success") in actions


def test_route_is_registered(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        paths = client.get("/openapi.json").json()["paths"]
        assert "/v1/operations:rebuild-and-run" in paths
