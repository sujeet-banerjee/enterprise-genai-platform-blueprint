"""Tests for issue #315: audit filters, exports and request evidence.

Covers the request-id filter on the immutable/in-memory stores and audit API,
redacted formula-safe CSV export with a bounded row window, unchanged JSON
export, curated request-scoped evidence, tenant isolation and typed contracts.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from core.services.audit_log import AuditLogger
from core.services.audit_store import ImmutableAuditStore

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


def _audit_yaml(tmp_path: Path) -> str:
    return (
        "enabled: true\n"
        'path: ""\n'
        "max_entries: 100\n"
        "immutable:\n"
        "  enabled: true\n"
        f"  path: {json.dumps(str(tmp_path / 'immutable.jsonl'))}\n"
        "  default_region: default\n"
    )


def _configs(
    tmp_path: Path,
    *,
    tenancy: bool = False,
    audit_export_max_rows: int = 1000,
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
        "audit_config_path": _write(tmp_path / "audit.yaml", _audit_yaml(tmp_path)),
        "api_config_path": _write(
            tmp_path / "api.yaml",
            "require_api_key: false\nallow_rebuild: false\n"
            "history_max_runs: 100\ntrace_store_max: 100\n"
            f"audit_export_max_rows: {audit_export_max_rows}\n",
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
    return TestClient(create_app(**_configs(tmp_path, **overrides)))


def _run(client: TestClient, request_id: str, **headers):
    return client.post(
        "/v1/query",
        json={"query": "hello", "flag_run": True},
        headers={"X-Request-ID": request_id, **headers},
    )


# -- store filters --------------------------------------------------------


def test_audit_logger_filters_by_request_id(tmp_path):
    logger = AuditLogger(enabled=True, max_entries=20)
    logger.record("run_review", "flag_run", "flagged", request_id="rid-a")
    logger.record("run_review", "flag_run", "flagged", request_id="rid-b")
    logger.record("run_review", "flag_run", "flagged", request_id="rid-a")

    assert len(logger.events(request_id="rid-a")) == 2
    assert len(logger.events(request_id="rid-b")) == 1
    assert logger.events(request_id="missing") == []


def test_immutable_store_filters_by_request_id(tmp_path):
    store = ImmutableAuditStore(tmp_path / "chain.jsonl")
    store.append(
        {
            "event_type": "run_review",
            "action": "flag_run",
            "outcome": "flagged",
            "request_id": "rid-a",
            "tenant": None,
        }
    )
    store.append(
        {
            "event_type": "run_review",
            "action": "flag_run",
            "outcome": "flagged",
            "request_id": "rid-b",
            "tenant": None,
        }
    )

    matched = store.events(request_id="rid-a")
    assert len(matched) == 1
    assert matched[0]["request_id"] == "rid-a"
    assert store.events(request_id="missing") == []


# -- API: request-id filter ----------------------------------------------


def test_audit_api_filters_by_request_id(tmp_path):
    with _client(tmp_path) as client:
        _run(client, "rid-a")
        _run(client, "rid-b")
        body = client.get("/v1/audit", params={"request_id": "rid-a"}).json()

    assert body["count"] >= 1
    assert body["events"]
    assert {event["request_id"] for event in body["events"]} == {"rid-a"}


def test_audit_api_combines_request_id_with_event_type(tmp_path):
    with _client(tmp_path) as client:
        _run(client, "rid-a")
        response = client.get(
            "/v1/audit",
            params={"request_id": "rid-a", "event_type": "run_review"},
        )

    assert response.status_code == 200
    events = response.json()["events"]
    assert events
    assert all(event["event_type"] == "run_review" for event in events)


# -- API: exports --------------------------------------------------------


def test_csv_export_is_redacted_and_formula_safe(tmp_path):
    with _client(tmp_path) as client:
        audit = client.app.state.audit
        audit.record(
            "run_review",
            "flag_run",
            "flagged",
            details={"api_key": "sk-live-export-secret", "note": "benign"},
            request_id="=cmd|calc A1",
        )
        response = client.get("/v1/audit/export", params={"format": "csv"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert 'attachment; filename="audit-export.csv"' in response.headers[
        "content-disposition"
    ]
    text = response.text
    assert "sk-live-export-secret" not in text
    assert "'=cmd|calc A1" in text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert rows and rows[-1]["request_id"] == "'=cmd|calc A1"


def test_csv_export_is_bounded(tmp_path):
    with _client(tmp_path, audit_export_max_rows=2) as client:
        for index in range(5):
            client.app.state.audit.record(
                "run_review", "flag_run", "flagged", details={"i": index}
            )
        response = client.get("/v1/audit/export", params={"format": "csv"})

    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 2
    assert [row["details"] for row in rows] == ["{'i': 3}", "{'i': 4}"]


def test_json_export_keeps_legacy_shape(tmp_path):
    with _client(tmp_path) as client:
        _run(client, "rid-json")
        response = client.get("/v1/audit/export")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert {"schema_version", "exported_at", "window", "count", "chain", "events"} <= set(
        payload
    )
    assert payload["count"] == len(payload["events"])
    assert "attachment" in response.headers["content-disposition"]


def test_invalid_export_format_returns_envelope(tmp_path):
    with _client(tmp_path) as client:
        response = client.get("/v1/audit/export", params={"format": "xlsx"})

    assert response.status_code == 400
    body = response.json()
    assert body["failure_type"] == "invalid_request"
    assert "audit_invalid_format" in body["failure_tags"]


# -- API: evidence -------------------------------------------------------


def test_evidence_has_curated_redacted_request_summary(tmp_path):
    secret = "sk-live-evidence-secret"
    with _client(tmp_path) as client:
        response = _run(client, "rid-evidence")
        assert response.status_code == 200
        evidence = client.get(
            "/v1/audit/evidence", params={"request_id": "rid-evidence", "start": "0"}
        )

    assert evidence.status_code == 200
    serialized = evidence.text
    assert secret not in serialized
    payload = evidence.json()
    request = payload["request"]
    assert request["verification"]["valid"] is True
    assert request["config_revision"] is not None
    assert request["chain_segment"]
    summary = request["summary"]
    assert summary["request_id"] == "rid-evidence"
    assert "query" not in summary
    assert "retrieved_docs" not in summary
    trace = request["trace"]
    assert "query" not in trace
    assert trace["stages"]
    assert all(
        set(stage) <= {"name", "start_ms", "duration_ms", "share_pct", "status", "span_id"}
        for stage in trace["stages"]
    )


def test_evidence_missing_request_id_returns_404(tmp_path):
    with _client(tmp_path) as client:
        response = client.get(
            "/v1/audit/evidence", params={"request_id": "missing", "start": "0"}
        )

    assert response.status_code == 404
    body = response.json()
    assert body["failure_type"] == "unknown_failure"
    assert "evidence_not_found" in body["failure_tags"]


def test_tenant_scoping_applies_to_audit_reads_and_exports(tmp_path):
    with _client(tmp_path, tenancy=True) as client:
        _run(client, "rid-acme", **{"X-Tenant-ID": "acme"})
        forbidden_read = client.get(
            "/v1/audit", params={"tenant": "acme"}, headers={"X-Tenant-ID": "beta"}
        )
        forbidden_export = client.get(
            "/v1/audit/export",
            params={"tenant": "acme", "format": "csv"},
            headers={"X-Tenant-ID": "beta"},
        )
        own_events = client.get("/v1/audit", headers={"X-Tenant-ID": "acme"}).json()
        beta_events = client.get("/v1/audit", headers={"X-Tenant-ID": "beta"}).json()

    assert forbidden_read.status_code == 403
    assert forbidden_export.status_code == 403
    assert "forbidden_tenant_scope" in forbidden_read.json()["failure_tags"]
    assert "forbidden_tenant_scope" in forbidden_export.json()["failure_tags"]
    assert own_events["events"]
    assert {event["tenant"] for event in own_events["events"]} == {"acme"}
    assert beta_events["events"] == []


def test_evidence_tenant_scoping_matches_audit_reads(tmp_path):
    with _client(tmp_path, tenancy=True) as client:
        _run(client, "rid-acme", **{"X-Tenant-ID": "acme"})
        evidence = client.get(
            "/v1/audit/evidence",
            params={"request_id": "rid-acme", "start": "0"},
            headers={"X-Tenant-ID": "beta"},
        )

    assert evidence.status_code == 404
    assert "evidence_not_found" in evidence.json()["failure_tags"]


# -- contracts ----------------------------------------------------------


def test_openapi_documents_audit_evidence_and_export_contract(tmp_path):
    with _client(tmp_path) as client:
        openapi = client.get("/openapi.json").json()

    schemas = openapi["components"]["schemas"]
    assert "AuditEvidenceResponse" in schemas
    assert "AuditEvidenceRequest" in schemas
    assert "AuditChainSegment" in schemas
    assert "request" in schemas["AuditEvidenceResponse"]["properties"]

    audit_params = [
        param["name"]
        for param in openapi["paths"]["/v1/audit"]["get"]["parameters"]
    ]
    export_params = [
        param["name"]
        for param in openapi["paths"]["/v1/audit/export"]["get"]["parameters"]
    ]
    assert "request_id" in audit_params
    assert "format" in export_params


def test_audit_evidence_paths_are_contract_paths():
    from tests.test_api_contract import EXPECTED_PATHS

    assert "/v1/audit" in EXPECTED_PATHS
    assert "/v1/audit/evidence" in EXPECTED_PATHS
    assert "/v1/audit/export" in EXPECTED_PATHS
    assert "/v1/audit/verify" in EXPECTED_PATHS
