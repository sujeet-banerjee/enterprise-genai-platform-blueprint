"""Tests for issue #374: Governance consumes shipped #312 server endpoints.

The Governance & Cost console must send server-side window/app/user/model
filters, use the server CSV export, and render per-model/attribution series.
"""

from __future__ import annotations

from pathlib import Path

from ui import governance
from ui.demo import DemoApi

CLIENT = Path("ui/client.py")
APP = Path("ui/app.py")


def _screen_governance_body() -> str:
    source = APP.read_text(encoding="utf-8")
    start = source.index("def screen_governance")
    end = source.index("\ndef ", start + 1)
    return source[start:end]


def test_client_exposes_server_filter_and_export_methods() -> None:
    source = CLIENT.read_text(encoding="utf-8")
    for method in (
        "def attribution(",
        "def metrics_models(",
        "def governance_export(",
    ):
        assert method in source
    assert '"/v1/attribution"' in source
    assert '"/v1/metrics/models"' in source
    assert '"/v1/governance/export.csv"' in source
    assert "_ops_filter_params" in source
    for key in ("window_seconds", "app", "user", "model", "tenant"):
        assert f'params["{key}"]' in source


def test_server_filter_params_are_bounded_and_omit_empty_values() -> None:
    assert governance.time_window_seconds("Last hour") == 3600.0
    assert governance.time_window_seconds("Last 24h") == 86400.0
    assert governance.time_window_seconds("Last 7 days") == 604800.0
    assert governance.time_window_seconds("All") is None
    params = governance.server_filter_params(
        "Last 24h", tenant=" acme ", app="chat", user="ada", model="gpt"
    )
    assert params == {
        "window_seconds": 86400.0,
        "tenant": "acme",
        "app": "chat",
        "user": "ada",
        "model": "gpt",
    }
    assert governance.server_filter_params("All", tenant=" ", app="") == {}


def test_model_series_and_attribution_rows_render_server_fields() -> None:
    series = governance.model_series_rows(
        {
            "models": [
                {
                    "model": "demo-llm",
                    "requests": 3,
                    "failures": 1,
                    "cost_usd": 0.00042,
                    "latency_ms": {"p50": 120.0, "p95": 480.0},
                    "series": [{"bucket_start": 0.0}],
                }
            ]
        }
    )
    assert series == [
        {
            "model": "demo-llm",
            "requests": 3,
            "failures": 1,
            "cost": "$0.0004",
            "p50_ms": "120.0",
            "p95_ms": "480.0",
            "points": 1,
        }
    ]
    attribution = governance.attribution_rows(
        {
            "by_app": {"chat": {"requests": 2, "failures": 0, "cost_usd": 0.001}},
            "by_tenant": {"acme": {"requests": 2, "failures": 0, "cost_usd": 0.001}},
        }
    )
    assert [(row["dimension"], row["name"]) for row in attribution] == [
        ("App", "chat"),
        ("Tenant", "acme"),
    ]


def test_governance_screen_uses_server_filters_series_and_csv() -> None:
    body = _screen_governance_body()
    assert "server_filter_params(" in body
    assert "api.governance_status(**params)" in body
    assert "api.metrics(**params)" in body
    assert "api.metrics_models(**params, max_points=120)" in body
    assert "api.attribution(**params)" in body
    assert "api.governance_export(**params)" in body
    assert 'export_res.data or {}).get("raw")' in body
    assert "Download server CSV" in body
    assert "GOVERNANCE_SERIES_SECTION" in body
    assert "GOVERNANCE_ATTRIBUTION_SECTION" in body
    assert "filter_metrics(" not in body
    assert "Metrics filters & export" not in body


def test_governance_copy_drops_the_stale_312_placeholder() -> None:
    assert "#312" not in governance.WIREFRAME_EMPTY_STATE
    assert "#312" not in governance.WIREFRAME_COST_FOOTNOTE
    assert "server CSV" in governance.WIREFRAME_FILTERS_CAPTION
    assert "/v1/metrics/models" in governance.WIREFRAME_COST_FOOTNOTE
    assert "/v1/governance/export.csv" in governance.WIREFRAME_EXPORT_CAPTION
    html = governance.wireframe_empty_state_markdown()
    assert "resume when the API responds" in html
    assert "<script>" not in html


def test_demo_api_serves_the_new_governance_endpoints() -> None:
    api = DemoApi()
    models = api.metrics_models(window_seconds=3600.0, max_points=120)
    assert models.ok and models.data["models"][0]["model"] == "demo-llm"
    attribution = api.attribution(window_seconds=3600.0)
    assert attribution.ok and attribution.data["total_requests"] == 1
    export = api.governance_export(window_seconds=3600.0)
    assert export.ok and "timestamp" in export.data["raw"]


def test_governance_helpers_and_client_stay_http_only() -> None:
    for path in (Path("ui/governance.py"), CLIENT):
        source = path.read_text(encoding="utf-8")
        assert "import streamlit" not in source
        assert "from app." not in source
        assert "from core." not in source
        assert "import app." not in source
        assert "import core." not in source
