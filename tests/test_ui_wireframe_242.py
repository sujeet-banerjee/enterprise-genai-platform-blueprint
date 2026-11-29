import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

from ui import overview
from ui.components import detail_drawer_markdown

REPO_ROOT = Path(__file__).resolve().parents[1]
APP = REPO_ROOT / "ui" / "app.py"
OVERVIEW_MODULE = REPO_ROOT / "ui" / "overview.py"
WIRE_SVG = REPO_ROOT / "docs" / "wireframes" / "242-overview-health.svg"
WIRE_EXCALIDRAW = REPO_ROOT / "docs" / "wireframes" / "242-overview-health.excalidraw"
PLAN = REPO_ROOT / "docs" / "ui-enterprise-look-and-feel-plan.md"


@dataclass
class FakeResult:
    data: Dict[str, Any]
    ok: bool = True
    status_code: int = 200


def _health() -> FakeResult:
    return FakeResult({"status": "ok"}, ok=True, status_code=200)


def _ready() -> FakeResult:
    return FakeResult(
        {
            "status": "ready",
            "config_revision": "rev-42",
            "components": {"llm": {"provider": "local", "name": "qwen"}},
        },
        ok=True,
        status_code=200,
    )


def _discovery() -> Dict[str, FakeResult]:
    return {
        "models": FakeResult({"active": "qwen"}),
        "retrievers": FakeResult({"default_retriever": "faiss"}),
        "rerankers": FakeResult({"enabled": False}),
        "evaluators": FakeResult({"enabled": True, "active_evaluator": "semantic"}),
    }


def test_wireframe_242_assets_and_labels_are_committed():
    svg = WIRE_SVG.read_text(encoding="utf-8")
    scene = WIRE_EXCALIDRAW.read_text(encoding="utf-8")
    plan = PLAN.read_text(encoding="utf-8")
    assert 'viewBox="0 0 1184 744"' in svg
    assert '"name": "242-overview-health"' in scene
    assert "242-overview-health.svg" in plan
    for label in (
        "KPI / status strip",
        "Registered components as key-value cards",
        "Get started - guided card",
        "Health and readiness detail",
        "JSON is only available inside the expander.",
    ):
        assert label in svg


def test_overview_kpis_match_wireframe_chip_labels():
    access = {"tenant": {"id": "acme", "workspace": "core"}, "role": "architect", "enabled": True}
    by_label = {
        row["label"]: row
        for row in overview.overview_kpis(_health(), _ready(), access, _discovery())
    }
    assert by_label["API health"]["status"]["label"] == "ready"
    assert by_label["Readiness"]["status"]["label"] == "ready"
    assert by_label["Config revision"]["status"]["label"] == "active"
    assert by_label["Tenant"]["status"]["label"] == "RBAC on"
    assert by_label["Active model"]["status"]["label"] == "ok"
    assert by_label["Retriever"]["status"]["label"] == "ok"
    assert by_label["Reranker"]["status"]["label"] == "off"
    assert by_label["Evaluator"]["status"]["label"] == "ok"


def test_component_cards_use_wireframe_raw_labels_and_hide_raw_payload():
    cards = overview.component_cards(
        {"llm": {"provider": "local", "name": "qwen", "api_key": "sk-wireframe"}}
    )
    assert cards[0]["description"] == "raw values hidden from cards"
    assert [row["label"] for row in cards[0]["rows"]] == ["provider", "name", "api_key"]
    html = overview.component_cards_markdown(cards)
    assert "sk-wireframe" not in html
    assert "[REDACTED]" in html


def test_raw_detail_drawer_uses_wireframe_labels_and_note():
    drawer = overview.raw_detail_drawer(_health(), _ready())
    assert drawer["title"] == "Health and readiness detail"
    assert [row["label"] for row in drawer["summary_rows"]] == [
        "api_health",
        "readiness",
        "config_revision",
    ]
    html = detail_drawer_markdown(drawer)
    assert "JSON is only available inside the expander." in html
    assert "Raw (redacted) below." not in html


def test_wireframe_checklist_card_matches_visible_steps():
    view = overview.wireframe_checklist_card(
        {"backend": True, "query": True, "trace": False, "governance": False},
        ["query", "governance"],
    )
    assert view["completed"] == 2
    assert view["total"] == 4
    assert view["progress"] == 0.5
    assert view["next"]["label"] == "Inspect the trace"
    assert [row["label"] for row in view["rows"]] == [
        "Connect to the backend",
        "Run your first query",
        "Inspect the trace",
        "Review governance",
    ]
    assert "Health and readiness answer." in view["card_markdown"]
    assert "Ask a question and inspect cost." in view["card_markdown"]
    assert "Open the redacted trace." in view["card_markdown"]
    assert "Check spend and failures." in view["card_markdown"]
    assert "Next: Inspect the trace" in view["card_markdown"]


def test_wireframe_checklist_card_filters_capabilities():
    view = overview.wireframe_checklist_card(
        {"backend": True, "query": False}, ["query"]
    )
    assert [row["key"] for row in view["rows"]] == ["backend", "query"]
    assert view["total"] == 2
    assert view["next"]["key"] == "query"


def test_overview_helper_stays_pure_and_http_only():
    tree = ast.parse(OVERVIEW_MODULE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert "streamlit" not in imported
    assert not any(module.startswith("app.") or module.startswith("core.") for module in imported)


def test_app_wires_wireframe_242_sections():
    source = APP.read_text(encoding="utf-8")
    tree = ast.parse(source)
    screen = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "screen_overview"
    )
    body = ast.get_source_segment(source, screen) or ""
    assert "WIREFRAME_KPI_SECTION" in body
    assert "WIREFRAME_COMPONENTS_SECTION" in body
    assert "WIREFRAME_FOOTNOTE" in body
    assert "wireframe_checklist_card(done, capabilities)" in source
