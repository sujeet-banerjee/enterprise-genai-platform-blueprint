"""Tests for server-backed eval dataset run jobs (issue #318)."""

import json
import time

from fastapi.testclient import TestClient

from app.main import create_app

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
  top_k: 3
  retrievers:
    dummy:
      provider: dummy
evaluation:
  enabled: true
  active_evaluator: dummy
  evaluators:
    dummy:
      provider: dummy
reranking:
  enabled: false
"""

PROMPT_YAML = """
active_prompt_profile: default
profiles:
  default:
    system_prompt: hi
    template: '{query}\\n{context}'
"""

API_YAML = """require_api_key: false
api_key: ""
allow_rebuild: false
history_max_runs: 100
trace_store_max: 100
"""


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def _benchmark(path):
    return _write(
        path,
        json.dumps(
            {
                "docs": [
                    {"content": "alpha knowledge"},
                    {"content": "beta knowledge"},
                    {"content": "gamma knowledge"},
                ],
                "cases": [
                    {"query": "alpha question", "relevant_doc_ids": [0]},
                    {"query": "beta question", "relevant_doc_ids": [1]},
                    {"query": "gamma question", "relevant_doc_ids": [2]},
                ],
            }
        ),
    )


def _eval_yaml(dataset_path, *, enabled=True, runs_enabled=True, extra=""):
    return f"""enabled: {str(enabled).lower()}
default_dataset: bench
datasets:
  bench:
    path: "{dataset_path}"
    domain: retrieval
    description: "test benchmark"
runs:
  enabled: {str(runs_enabled).lower()}
  max_workers: 1
  max_jobs: {extra or 100}
  max_cases: 500
  max_case_results: 50
  timeout_seconds: 30
"""


def _app(
    tmp_path,
    *,
    enabled=True,
    runs_enabled=True,
    max_jobs=100,
    tenants_yaml=None,
    benchmark_payload=None,
):
    models = _write(tmp_path / "models.yaml", MODELS_YAML)
    retrieval = _write(tmp_path / "retrieval.yaml", RETRIEVAL_YAML)
    prompt = _write(tmp_path / "prompt.yaml", PROMPT_YAML)
    obs = _write(tmp_path / "obs.yaml", "log_level: INFO\nredact_sensitive_data: true\n")
    gov = _write(tmp_path / "gov.yaml", "enabled: false\n")
    api = _write(tmp_path / "api.yaml", API_YAML)
    audit = _write(tmp_path / "audit.yaml", "enabled: false\n")
    access = _write(
        tmp_path / "access.yaml",
        "enabled: false\ndefault_role: admin\nroles:\n  admin:\n    capabilities: []\n",
    )
    tenants = _write(
        tmp_path / "tenants.yaml",
        tenants_yaml
        or "enabled: false\ndefault_tenant: default\ntenants:\n  default:\n    workspace: default\n    app: default\n",
    )
    if benchmark_payload is not None:
        dataset = _write(tmp_path / "benchmark.json", json.dumps(benchmark_payload))
    else:
        dataset = _benchmark(tmp_path / "benchmark.json")
    eval_datasets = _write(
        tmp_path / "eval_datasets.yaml",
        _eval_yaml(dataset, enabled=enabled, runs_enabled=runs_enabled, extra=max_jobs),
    )

    class _Pipeline:
        def run(self, query, **kwargs):
            return {
                "response": f"ok:{query}",
                "failure_tags": [],
                "retrieved_docs": [],
                "retrieved_docs_with_scores": [],
                "metrics": {},
                "cost": {"estimated_cost_usd": 0.0},
                "latency": {"total_ms": 1.0},
                "observability": {},
            }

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
        eval_datasets_config_path=eval_datasets,
        pipeline_builder=lambda **kwargs: _Pipeline(),
    )


def _wait_for_terminal(client, job_id, headers=None, timeout=8.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = client.get(f"/v1/eval/datasets/runs/{job_id}", headers=headers or {})
        if resp.status_code == 200:
            last = resp.json()
            if last["status"] in {"completed", "failed", "cancelled"}:
                return last
        time.sleep(0.02)
    return last


def _wait_for_completed_cases(client, job_id, minimum=1, headers=None, timeout=8.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = client.get(f"/v1/eval/datasets/runs/{job_id}", headers=headers or {})
        if resp.status_code == 200:
            last = resp.json()
            if last.get("completed_cases", 0) >= minimum:
                return last
            if last["status"] in {"failed", "cancelled", "completed"}:
                return last
        time.sleep(0.02)
    return last


def _slow_runner(monkeypatch, delay=0.08):
    from core.services.experiment_runner import ExperimentRunner

    def fake(self, docs, query, **kwargs):
        time.sleep(delay)
        return {
            "response": f"answer:{query}",
            "retrieved_docs_with_scores": [
                {"content": "alpha knowledge", "metadata": {"doc_id": 0}, "score": 1.0}
            ],
            "retrieved_documents": ["alpha knowledge"],
            "metrics": {},
            "cost": {"estimated_cost_usd": 0.001},
            "latency": {},
            "latency_summary": {"total_ms": 1.0},
        }

    monkeypatch.setattr(ExperimentRunner, "run_single_experiment", fake)


def test_catalog_lists_configured_datasets(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        resp = client.get("/v1/eval/datasets")
        assert resp.status_code == 200
        body = resp.json()
        assert body["enabled"] is True
        assert body["runs_enabled"] is True
        assert body["count"] == 1
        entry = body["datasets"][0]
        assert entry["id"] == "bench"
        assert entry["kind"] == "ir_benchmark"
        assert entry["num_cases"] == 3
        assert entry["num_docs"] == 3
        assert entry["available"] is True
        assert entry["domain"] == "retrieval"


def test_catalog_is_available_while_disabled(tmp_path):
    with TestClient(_app(tmp_path, enabled=False)) as client:
        body = client.get("/v1/eval/datasets").json()
        assert body["enabled"] is False
        assert body["count"] == 1
        assert body["datasets"][0]["available"] is True

        run = client.post("/v1/eval/datasets/bench:run", json={})
        assert run.status_code == 400
        assert run.json()["failure_tags"] == ["eval_datasets_disabled"]


def test_runs_can_be_disabled_independently(tmp_path):
    with TestClient(_app(tmp_path, runs_enabled=False)) as client:
        resp = client.post("/v1/eval/datasets/bench:run", json={})
        assert resp.status_code == 400
        assert resp.json()["failure_tags"] == ["dataset_runs_disabled"]


def test_unknown_dataset_returns_404(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        resp = client.post("/v1/eval/datasets/missing:run", json={})
        assert resp.status_code == 404
        assert resp.json()["failure_tags"] == ["dataset_not_found"]


def test_run_completes_with_true_ir_metrics(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        submit = client.post("/v1/eval/datasets/bench:run", json={"top_k": 2})
        assert submit.status_code == 202
        job = submit.json()
        assert job["dataset_id"] == "bench"
        assert job["total_cases"] == 3
        final = _wait_for_terminal(client, job["job_id"])
        assert final["status"] == "completed"
        assert final["progress"]["percent"] == 100
        assert final["completed_cases"] == 3
        assert final["failed_cases"] == 0
        assert len(final["case_results"]) == 3
        assert final["aggregates"]["num_cases"] == 3
        first = final["case_results"][0]
        assert first["metrics"]["context_recall"] == 1.0
        assert first["metrics"]["context_precision"] == 0.5
        assert first["metrics"]["mrr"] == 1.0
        assert first["num_retrieved_docs"] == 2
        assert final["aggregates"]["metrics"]["context_recall"] < 1.0


def test_progress_events_are_ordered(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        job = client.post("/v1/eval/datasets/bench:run", json={}).json()
        final = _wait_for_terminal(client, job["job_id"])
        stages = [event.get("stage") for event in final["events"]]
        assert stages[0] == "queued"
        assert stages.index("loading_dataset") < stages.index("running_cases")
        assert stages.index("running_cases") < stages.index("aggregating")
        assert stages[-1] == "completed"
        percents = [event.get("percent") for event in final["events"]]
        numeric = [value for value in percents if isinstance(value, int)]
        assert numeric == sorted(numeric)


def test_max_cases_bounds_the_run(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        job = client.post(
            "/v1/eval/datasets/bench:run", json={"max_cases": 1}
        ).json()
        assert job["total_cases"] == 1
        final = _wait_for_terminal(client, job["job_id"])
        assert final["completed_cases"] == 1
        assert len(final["case_results"]) == 1


def test_no_raw_query_or_document_text_is_stored(tmp_path):
    payload = {
        "docs": [{"content": "doc-marker-9f3c secret body"}],
        "cases": [{"query": "query-marker-4b1d secret ask", "relevant_doc_ids": [0]}],
    }
    with TestClient(_app(tmp_path, benchmark_payload=payload)) as client:
        job = client.post(
            "/v1/eval/datasets/bench:run", json={"max_cases": 1}
        ).json()
        final = _wait_for_terminal(client, job["job_id"])
        stored = json.dumps(final)
        assert "query-marker-4b1d" not in stored
        assert "doc-marker-9f3c" not in stored
        # Only metrics/counts are exposed, never the source case text.
        assert "query" not in final["case_results"][0]


def test_owner_isolation_hides_other_sessions(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        headers_a = {"X-Client-Session": "session-a"}
        job = client.post(
            "/v1/eval/datasets/bench:run", json={}, headers=headers_a
        ).json()
        assert (
            client.get(
                f"/v1/eval/datasets/runs/{job['job_id']}", headers=headers_a
            ).status_code
            == 200
        )
        other = client.get(
            f"/v1/eval/datasets/runs/{job['job_id']}",
            headers={"X-Client-Session": "session-b"},
        )
        assert other.status_code == 404
        assert other.json()["failure_tags"] == ["dataset_run_not_found"]


def test_tenant_isolation_hides_other_tenants(tmp_path):
    tenants = (
        "enabled: true\ndefault_tenant: default\n"
        "tenants:\n  default:\n    workspace: default\n    app: default\n"
        "  other:\n    workspace: other\n    app: other\n"
    )
    with TestClient(_app(tmp_path, tenants_yaml=tenants)) as client:
        headers_a = {"X-Tenant-ID": "default", "X-Client-Session": "s"}
        job = client.post(
            "/v1/eval/datasets/bench:run", json={}, headers=headers_a
        ).json()
        assert job["tenant"] == "default"
        cross = client.get(
            f"/v1/eval/datasets/runs/{job['job_id']}",
            headers={"X-Tenant-ID": "other", "X-Client-Session": "s"},
        )
        assert cross.status_code == 404


def test_cancel_running_job(monkeypatch, tmp_path):
    _slow_runner(monkeypatch)
    with TestClient(_app(tmp_path)) as client:
        job = client.post("/v1/eval/datasets/bench:run", json={}).json()
        _wait_for_completed_cases(client, job["job_id"], minimum=1)
        cancel = client.post(f"/v1/eval/datasets/runs/{job['job_id']}:cancel")
        assert cancel.status_code == 200
        final = _wait_for_terminal(client, job["job_id"])
        assert final["status"] == "cancelled"
        assert final["cancel_requested"] is True


def test_retry_terminal_job_creates_new_job(monkeypatch, tmp_path):
    _slow_runner(monkeypatch, delay=0.01)
    with TestClient(_app(tmp_path)) as client:
        job = client.post("/v1/eval/datasets/bench:run", json={}).json()
        _wait_for_terminal(client, job["job_id"])
        retry = client.post(f"/v1/eval/datasets/runs/{job['job_id']}:retry")
        assert retry.status_code == 202
        body = retry.json()
        assert body["job_id"] != job["job_id"]
        assert body["retry_of"] == job["job_id"]
        final = _wait_for_terminal(client, body["job_id"])
        assert final["status"] == "completed"


def test_retry_non_terminal_job_conflicts(monkeypatch, tmp_path):
    _slow_runner(monkeypatch, delay=0.2)
    with TestClient(_app(tmp_path)) as client:
        job = client.post("/v1/eval/datasets/bench:run", json={}).json()
        resp = client.post(f"/v1/eval/datasets/runs/{job['job_id']}:retry")
        assert resp.status_code == 409
        assert resp.json()["failure_tags"] == ["dataset_run_not_terminal"]


def test_resume_cancelled_job_keeps_completed_cases(monkeypatch, tmp_path):
    _slow_runner(monkeypatch, delay=0.2)
    with TestClient(_app(tmp_path)) as client:
        job = client.post("/v1/eval/datasets/bench:run", json={}).json()
        _wait_for_completed_cases(client, job["job_id"], minimum=1)
        client.post(f"/v1/eval/datasets/runs/{job['job_id']}:cancel")
        final = _wait_for_terminal(client, job["job_id"])
        assert final["status"] == "cancelled"
        completed = final["completed_cases"]
        assert completed >= 1

        resume = client.post(f"/v1/eval/datasets/runs/{job['job_id']}:resume")
        assert resume.status_code == 202
        body = resume.json()
        assert body["resume_of"] == job["job_id"]
        assert body["total_cases"] == 3
        resumed = _wait_for_terminal(client, body["job_id"])
        assert resumed["status"] == "completed"
        assert resumed["completed_cases"] == 3
        assert len(resumed["case_results"]) == 3


def test_resume_requires_a_resumable_job(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        job = client.post("/v1/eval/datasets/bench:run", json={}).json()
        _wait_for_terminal(client, job["job_id"])
        resp = client.post(f"/v1/eval/datasets/runs/{job['job_id']}:resume")
        assert resp.status_code == 409
        assert resp.json()["failure_tags"] == ["dataset_run_not_terminal"]


def test_queue_full_returns_429(monkeypatch, tmp_path):
    _slow_runner(monkeypatch, delay=0.2)
    with TestClient(_app(tmp_path, max_jobs=1)) as client:
        first = client.post("/v1/eval/datasets/bench:run", json={})
        assert first.status_code == 202
        second = client.post("/v1/eval/datasets/bench:run", json={})
        assert second.status_code == 429
        assert second.json()["failure_tags"] == ["dataset_run_queue_full"]
        client.post(f"/v1/eval/datasets/runs/{first.json()['job_id']}:cancel")


def test_unknown_run_returns_404(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        resp = client.get("/v1/eval/datasets/runs/does-not-exist")
        assert resp.status_code == 404
        assert resp.json()["failure_tags"] == ["dataset_run_not_found"]


def test_run_payload_rejects_unknown_fields(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        resp = client.post(
            "/v1/eval/datasets/bench:run", json={"not_a_field": True}
        )
        assert resp.status_code == 422


def test_catalog_does_not_require_evaluation_service(tmp_path):
    # Catalog metadata is still served when the pipeline is unavailable; only
    # runs need the evaluation service.
    app = _app(tmp_path)
    with TestClient(app) as client:
        body = client.get("/v1/eval/datasets").json()
        assert body["count"] == 1
