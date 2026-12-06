"""Tests for issue #371: Audit screen consumes shipped #315 server endpoints.

The Audit console must call the server-side request_id filter, export and
evidence endpoints instead of building them in the browser.
"""

from __future__ import annotations

import ast
from pathlib import Path

from ui import audit_view

CLIENT = Path("ui/client.py")
APP = Path("ui/app.py")


def _screen_audit_body() -> str:
    source = APP.read_text(encoding="utf-8")
    start = source.index("def screen_audit")
    end = source.index("\ndef ", start + 1)
    return source[start:end]


def _client_methods() -> dict[str, ast.FunctionDef]:
    tree = ast.parse(CLIENT.read_text(encoding="utf-8"))
    methods: dict[str, ast.FunctionDef] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            methods[node.name] = node
    return methods


def test_client_exposes_shipped_audit_export_and_evidence() -> None:
    methods = _client_methods()
    assert "audit_export" in methods
    assert "audit_evidence" in methods
    source = CLIENT.read_text(encoding="utf-8")
    assert '"/v1/audit/export"' in source
    assert '"/v1/audit/evidence"' in source


def test_client_audit_accepts_request_id_filter() -> None:
    method = _client_methods()["audit"]
    args = [arg.arg for arg in method.args.args]
    assert "request_id" in args
    assert "tenant" in args
    source = ast.get_source_segment(
        CLIENT.read_text(encoding="utf-8"), method
    ) or ""
    assert 'params["request_id"] = request_id' in source


def test_client_stays_http_only() -> None:
    tree = ast.parse(CLIENT.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(("app.", "core.")), node.module
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("app.", "core.")), alias.name


def test_audit_screen_uses_server_filter_not_local_filtering() -> None:
    body = _screen_audit_body()
    assert "request_id=rid" in body
    assert "server-side filter" in body
    assert "client-side filter" not in body
    assert "audit_events_for(" not in body


def test_audit_screen_downloads_server_export() -> None:
    body = _screen_audit_body()
    assert "api.audit_export(" in body
    assert 'csv_res.data.get("raw"' in body
    assert 'view["export_csv"]' not in body
    assert "audit_timeline_csv" in body
    assert "audit_timeline_json" in body


def test_audit_screen_fetches_redacted_evidence_pack() -> None:
    body = _screen_audit_body()
    assert "api.audit_evidence(" in body
    assert "redact_payload(ev.data)" in body
    assert "require_ok(ev)" in body


def test_filters_caption_advertises_server_side_scope() -> None:
    caption = audit_view.WIREFRAME_FILTERS_CAPTION
    assert "server-side" in caption
    assert "#315" in caption
    assert "client-side" not in caption
