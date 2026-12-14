"""Wireframe 253 Settings parity tests (#337)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from ui import settings_view

CONFIG = {
    "models": {
        "active_model": "local-qwen",
        "models": {
            "local-qwen": {"provider": "local_hf"},
            "gpt": {"provider": "openai", "api_key": "sk-wireframe-secret"},
        },
    },
    "retrieval": {
        "retrieval": {"default_retriever": "faiss", "top_k": 3},
        "reranking": {"enabled": True, "active_reranker": "simple"},
        "evaluation": {"enabled": True, "active_evaluator": "semantic"},
        "cache": {"enabled": False, "max_entries": 128},
    },
    "guardrails": {"profile": "standard", "input": ["injection"]},
    "observability": {"log_level": "INFO", "redaction": {"enabled": True}},
}

PROVIDERS = {
    "models": {
        "active": "local-qwen",
        "models": CONFIG["models"]["models"],
    },
    "retrievers": {
        "default_retriever": "faiss",
        "providers": [{"name": "faiss"}, "simple"],
    },
    "rerankers": {
        "enabled": True,
        "active_reranker": "simple",
        "providers": [{"provider": "simple"}],
    },
    "evaluators": {
        "enabled": True,
        "active_evaluator": "semantic",
        "providers": {"semantic": {}},
    },
    "guardrails": {
        "enabled": False,
        "profile": "standard",
        "input": ["injection"],
        "output": [],
        "errors": [],
    },
}


def _row_map(section: dict) -> dict[str, str]:
    return dict(
        re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", section["body_html"])
    )


def test_wireframe_constants_match_approved_mockup() -> None:
    assert settings_view.WIREFRAME_TITLE == "Settings (read-only)"
    assert settings_view.WIREFRAME_MOCKUP_LABEL == "Illustrative mock-up"
    assert settings_view.WIREFRAME_HINT == "HTTP-only console"
    assert settings_view.WIREFRAME_CAPTION == (
        "Redacted effective configuration - YAML files remain the source of truth"
    )
    assert settings_view.WIREFRAME_KPI_SECTION == (
        "Active model | Retriever | Reranking | Evaluator | Cache"
    )
    assert settings_view.WIREFRAME_RAW_CAPTION == (
        "advanced expander - full config and provider payloads"
    )
    assert settings_view.WIREFRAME_RAW_HINT == (
        "secrets and environment references masked"
    )
    assert settings_view.WIREFRAME_FOOTNOTE == (
        "Illustrative wireframe - not a screenshot"
    )


def test_wireframe_kpis_match_svg_labels_and_values() -> None:
    rows = settings_view.settings_kpis(CONFIG, PROVIDERS)
    assert [row["label"] for row in rows] == [
        "Active model",
        "Retriever",
        "Reranking",
        "Evaluator",
        "Cache",
    ]
    assert [row["value"] for row in rows] == [
        "local-qwen",
        "faiss",
        "Enabled",
        "semantic",
        "Disabled",
    ]


def test_wireframe_sections_match_svg_titles_and_compact_lines() -> None:
    sections = settings_view.wireframe_settings_sections(CONFIG, PROVIDERS)
    assert [section["title"] for section in sections] == [
        "Models",
        "Retrieval",
        "Reranking",
        "Evaluation",
        "Guardrails",
        "Observability",
        "Cache",
    ]
    values = {section["title"]: _row_map(section) for section in sections}
    assert values["Models"] == {
        "active model": "local-qwen",
        "providers": "local_hf, openai",
    }
    assert values["Retrieval"] == {
        "default retriever": "faiss",
        "top k": "3",
    }
    assert values["Reranking"] == {
        "enabled": "Yes",
        "active reranker": "simple",
    }
    assert values["Evaluation"]["active evaluator"] == "semantic"
    assert values["Guardrails"] == {
        "profile": "standard",
        "input rules": "injection",
    }
    assert values["Observability"] == {
        "log level": "INFO",
        "redaction": "enabled",
    }
    assert values["Cache"] == {"enabled": "No", "max entries": "128"}


def test_wireframe_sections_escape_config_values() -> None:
    sections = settings_view.wireframe_settings_sections(
        {"models": {"active_model": "<img src=x onerror=alert(1)>"}}
    )
    html = settings_view.wireframe_settings_sections_markdown(sections)
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    assert "<img src=x" not in html
    assert "genai-settings-wireframe-sections" in html


def test_wireframe_view_models_bundle_caption_raw_and_empty_state() -> None:
    view = settings_view.wireframe_settings_view_models(CONFIG, PROVIDERS)
    assert view["mockup"] == "Illustrative mock-up"
    assert view["hint"] == "HTTP-only console"
    assert view["caption"] == settings_view.WIREFRAME_CAPTION
    assert view["raw_caption"] == settings_view.WIREFRAME_RAW_CAPTION
    assert view["raw_hint"] == settings_view.WIREFRAME_RAW_HINT
    assert view["footnote"] == settings_view.WIREFRAME_FOOTNOTE
    assert view["has_config"] is True
    assert view["raw"]["config"]["models"]["models"]["gpt"]["api_key"] == (
        "[REDACTED]"
    )
    assert "sk-wireframe-secret" not in str(view)
    assert "genai-settings-wireframe-sections" in view["sections_markdown"]


def test_wireframe_view_models_handle_no_effective_config() -> None:
    view = settings_view.wireframe_settings_view_models({}, {})
    assert view["has_config"] is False
    assert len(view["sections"]) == 7
    assert [row["value"] for row in view["kpis"]] == ["-", "-", "-", "-", "-"]
    assert view["empty_state"] == settings_view.WIREFRAME_EMPTY_STATE
    empty = settings_view.wireframe_settings_empty_state_markdown()
    assert "No effective configuration returned by /v1/config." in empty
    assert "genai-settings-wireframe-empty" in empty


def test_settings_screen_wires_wireframe_253_contract() -> None:
    source = Path("ui/app.py").read_text(encoding="utf-8")
    start = source.index("def screen_settings")
    end = source.index("\nSCREENS", start)
    body = source[start:end]
    for token in (
        "SETTINGS_WIREFRAME_TITLE",
        "SETTINGS_WIREFRAME_CAPTION",
        "wireframe_settings_view_models(",
        "settings_view_models(",
        "SETTINGS_WIREFRAME_MOCKUP_LABEL",
        "SETTINGS_WIREFRAME_HINT",
        'view["kpis_markdown"]',
        'view["sections_markdown"]',
        "wireframe_settings_empty_state_markdown()",
        "view['raw_caption']",
        "view['raw_hint']",
        "with st.expander(RAW_EXPANDER_LABEL, expanded=False)",
        'st.json(view["raw"])',
        "SETTINGS_WIREFRAME_FOOTNOTE",
    ):
        assert token in body
    assert 'st.json(config.data.get("config", {}))' not in body
    for earlier, later in (
        ("SETTINGS_WIREFRAME_CAPTION", "SETTINGS_WIREFRAME_MOCKUP_LABEL"),
        ("SETTINGS_WIREFRAME_MOCKUP_LABEL", 'view["kpis_markdown"]'),
        ('view["kpis_markdown"]', 'view["sections_markdown"]'),
        ('view["sections_markdown"]', "wireframe_settings_empty_state_markdown()"),
        ("wireframe_settings_empty_state_markdown()", "view['raw_caption']"),
        ("view['raw_caption']", "with st.expander(RAW_EXPANDER_LABEL"),
        ("with st.expander(RAW_EXPANDER_LABEL", "SETTINGS_WIREFRAME_FOOTNOTE"),
    ):
        assert body.index(earlier) < body.index(later)


def test_theme_and_docs_index_wireframe_253() -> None:
    assert Path("docs/wireframes/253-settings-view.excalidraw").is_file()
    assert Path("docs/wireframes/253-settings-view.svg").is_file()
    plan = Path("docs/ui-enterprise-look-and-feel-plan.md").read_text(
        encoding="utf-8"
    )
    assert "253-settings-view.svg" in plan
    theme = Path("ui/theme.py").read_text(encoding="utf-8")
    assert "genai-settings-wireframe-sections" in theme
    docs = Path("docs/ux-and-api.md").read_text(encoding="utf-8")
    assert "wireframe 253 Settings parity" in docs
    assert "#337 (`ui/wireframes-240-256`)" in docs


def test_settings_view_wireframe_helpers_stay_pure() -> None:
    source = Path("ui/settings_view.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    for module in imported:
        assert module != "streamlit"
        assert not module.startswith("app")
        assert not module.startswith("core")
