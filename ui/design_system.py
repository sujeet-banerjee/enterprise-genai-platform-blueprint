from html import escape
from typing import Any, Dict, List, Mapping, Optional

from ui.components import (
    alert_markdown,
    alert_model,
    badge_markdown,
    badge_model,
    detail_drawer_markdown,
    detail_drawer_model,
    format_bool,
    format_cost_usd,
    format_count,
    format_duration_ms,
    format_timestamp,
    key_value_markdown,
    key_value_rows,
    kpi_strip,
    kpi_strip_markdown,
    section_card_markdown,
    section_card_model,
)

GALLERY_TITLE = "Design-system primitives - component library wireframe"
GALLERY_CAPTION = "Illustrative mock-up - pure renderers, redacted values, no backend imports."
BADGE_STATUSES = ("ok", "pending", "blocked", "disabled")
KPI_EXAMPLES = (
    {"label": "Requests", "value": "1,284"},
    {"label": "p95 latency", "value": "184 ms"},
    {"label": "Spend today", "value": "$12.4300"},
    {"label": "Failures", "value": "3"},
)
KEY_VALUE_EXAMPLE = {
    "request_id": "req-8f2c91",
    "failure_type": "not_ready",
    "failure_tags": "startup, config",
    "api_key": "sk-not-real",
    "latency_ms": "184.2",
}
FORMATTER_EXAMPLES = (
    ("174.2", format_duration_ms(174.2)),
    ("0.01234", format_cost_usd(0.01234)),
    ("12345", format_count(12345)),
    ("true", format_bool(True)),
    ("2026-11-19T10:30:00Z", format_timestamp("2026-11-19T10:30:00Z")),
)


def badge_gallery_markdown() -> str:
    badges = "".join(badge_markdown(badge_model(status)) for status in BADGE_STATUSES)
    return f'<div class="genai-badge-row">{badges}</div>'


def kpi_gallery_markdown() -> str:
    return kpi_strip_markdown(kpi_strip(KPI_EXAMPLES))


def key_value_gallery_markdown() -> str:
    labels = {key: key for key in KEY_VALUE_EXAMPLE}
    rows = key_value_rows(KEY_VALUE_EXAMPLE, labels=labels)
    return key_value_markdown(rows)


def section_gallery_markdown() -> str:
    card = section_card_model(
        "Governance snapshot",
        description="Cost, denials and latency in one surface.",
        body_html='<p class="genai-muted">Curated summary of the current window.</p>',
        actions=("Open trace", "View policy"),
    )
    return section_card_markdown(card)


def drawer_gallery_markdown() -> str:
    drawer = detail_drawer_model(
        "Retrieval summary",
        {"documents": 6, "top_k": 5},
        payload={"documents": [{"title": "support policy"}], "token": "sk-not-real"},
        labels={"documents": "documents", "top_k": "top_k"},
    )
    return detail_drawer_markdown(drawer)


def alert_gallery_markdown() -> str:
    alert = alert_model(
        "Service not ready",
        message="The pipeline is still starting. Retry in a moment.",
        failure_type="not_ready",
        tags=("startup",),
        request_id="req-8f2c91",
        hint="Check /ready, then retry the request.",
        tone="warning",
    )
    return alert_markdown(alert)


def formatter_gallery_markdown() -> str:
    rows: List[Dict[str, Any]] = [
        {"label": raw, "value": rendered, "sensitive": False}
        for raw, rendered in FORMATTER_EXAMPLES
    ]
    return key_value_markdown(rows)


def design_system_gallery() -> Dict[str, Any]:
    return {
        "title": GALLERY_TITLE,
        "caption": GALLERY_CAPTION,
        "sections": [
            {"title": "Status badges", "html": badge_gallery_markdown()},
            {"title": "KPI strip", "html": kpi_gallery_markdown()},
            {"title": "Key-value panel", "html": key_value_gallery_markdown()},
            {"title": "Section card + actions", "html": section_gallery_markdown()},
            {"title": "Detail drawer", "html": drawer_gallery_markdown()},
            {"title": "Structured alert", "html": alert_gallery_markdown()},
            {"title": "Formatters", "html": formatter_gallery_markdown()},
        ],
    }


def design_system_markdown(gallery: Optional[Mapping[str, Any]] = None) -> str:
    view = gallery or design_system_gallery()
    parts = [
        '<section class="genai-design-system">',
        f'<h4 class="genai-design-system-title">{escape(str(view.get("title") or GALLERY_TITLE))}</h4>',
        f'<p class="genai-muted">{escape(str(view.get("caption") or GALLERY_CAPTION))}</p>',
    ]
    for section in view.get("sections") or []:
        parts.append('<div class="genai-design-system-section">')
        parts.append(f'<h5>{escape(str(section.get("title") or "Component"))}</h5>')
        parts.append(str(section.get("html") or ""))
        parts.append("</div>")
    parts.append("</section>")
    return "".join(parts)
