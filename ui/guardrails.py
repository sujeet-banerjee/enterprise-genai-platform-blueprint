"""Pure view models for the Guardrails console screen (issue #246).

No Streamlit or backend imports. Helpers consume ``/v1/guardrails`` and
per-request trace payloads and return escaped HTML or plain view models.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from html import escape
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ui.components import (
    badge_markdown,
    badge_model,
    format_bool,
    key_value_markdown,
    key_value_rows,
    kpi_strip,
    redact_payload,
)
from ui.governance import (
    guardrail_chart_data,
    guardrail_chart_markdown,
    time_window_seconds,
)
from ui.theme import status_color

EDGE_LABELS = {"input": "Input", "output": "Output"}
EDGE_ORDER = ("input", "output")
DECISION_ORDER = ("allow", "redact", "block")

WIREFRAME_MOCKUP_LABEL = "Illustrative mock-up"
WIREFRAME_CHAIN_SECTION = "Resolved chains"
WIREFRAME_CHAIN_CAPTION = (
    "Ordered left to right; secrets redacted from option summaries."
)
WIREFRAME_CHAIN_FOOTNOTE = (
    "Input → output preview; explicit lists override profile chains per edge."
)
WIREFRAME_HIT_RATE_SECTION = "Hit rate (this process)"
WIREFRAME_HIT_RATE_LEGEND = (
    "Legend: Allow (green)   Redact (amber)   Block (red)   cache hits excluded"
)
WIREFRAME_DECISIONS_SECTION = "Decision history"
WIREFRAME_DECISIONS_FOOTNOTE = (
    "Server history comes from GET /v1/guardrails/decisions; each raw record stays "
    "behind a per-row disclosure and is redacted before display."
)
WIREFRAME_DECISIONS_FILTERS = (
    "Filters: request id / guardrail / decision / stage / time window; replay rows "
    "are marked and excluded from the hit-rate totals."
)
WIREFRAME_EMPTY_STATE = (
    "No guardrail decisions match these filters. Decision history is available from "
    "GET /v1/guardrails/decisions; clear filters or widen the time window."
)

__all__ = [
    "DECISION_ORDER",
    "EDGE_LABELS",
    "EDGE_ORDER",
    "WIREFRAME_CHAIN_CAPTION",
    "WIREFRAME_CHAIN_FOOTNOTE",
    "WIREFRAME_CHAIN_SECTION",
    "WIREFRAME_DECISIONS_FILTERS",
    "WIREFRAME_DECISIONS_FOOTNOTE",
    "WIREFRAME_DECISIONS_SECTION",
    "WIREFRAME_EMPTY_STATE",
    "WIREFRAME_HIT_RATE_LEGEND",
    "WIREFRAME_HIT_RATE_SECTION",
    "WIREFRAME_MOCKUP_LABEL",
    "chain_cards",
    "chain_cards_markdown",
    "decision_badge",
    "decision_filter_params",
    "decision_history_markdown",
    "decision_history_stats",
    "decision_rows",
    "guardrail_view_models",
    "hit_rate_markdown",
    "hit_rate_rows",
    "hit_rate_summary",
    "wireframe_empty_state_markdown",
    "wireframe_guardrail_view_models",
    "wireframe_hit_rate_markdown",
    "wireframe_hit_rate_rows",
]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value).strip()


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _short(value: Any, limit: int = 180) -> str:
    text = _text(value)
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _labels(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if not isinstance(value, (list, tuple, set)):
        return []
    return [_text(item) for item in value if _text(item)]


def _timestamp(value: Any) -> str:
    number = _number(value)
    if number is None or number <= 0:
        return "-"
    try:
        moment = datetime.fromtimestamp(number, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return "-"
    return moment.strftime("%Y-%m-%d %H:%M:%SZ")


def decision_filter_params(
    time_range: str = "",
    request_id: str = "",
    guardrail: str = "",
    decision: str = "",
    stage: str = "",
    *,
    page: int = 1,
    page_size: int = 25,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Build bounded query params for ``GET /v1/guardrails/decisions``."""
    params: Dict[str, Any] = {
        "page": max(1, int(page)),
        "page_size": max(1, min(int(page_size), 100)),
    }
    for key, value in (
        ("request_id", request_id),
        ("guardrail", guardrail),
        ("decision", decision),
        ("stage", stage),
    ):
        cleaned = str(value or "").strip()
        if cleaned and cleaned != "all":
            params[key] = cleaned
    seconds = time_window_seconds(time_range) if time_range else None
    if seconds is not None:
        reference = float(now if now is not None else time.time())
        params["since"] = reference - seconds
    return params


def chain_cards(introspection: Mapping[str, Any]) -> List[Dict[str, Any]]:
    payload = _mapping(introspection)
    cards: List[Dict[str, Any]] = []
    for edge in EDGE_ORDER:
        entries = payload.get(edge) or []
        nodes: List[Dict[str, Any]] = []
        if isinstance(entries, (list, tuple)):
            for index, raw_entry in enumerate(entries):
                entry = _mapping(raw_entry)
                if not entry:
                    continue
                nodes.append(
                    {
                        "edge": edge,
                        "order": index + 1,
                        "provider": _text(entry.get("provider")) or "unknown",
                        "type": _text(entry.get("type")) or "-",
                        "stage": _text(entry.get("stage")) or edge,
                        "options": key_value_rows(entry.get("options")),
                    }
                )
        cards.append(
            {
                "edge": edge,
                "label": EDGE_LABELS[edge],
                "nodes": nodes,
                "count": len(nodes),
            }
        )
    return cards


def chain_cards_markdown(cards: Sequence[Mapping[str, Any]]) -> str:
    if not cards:
        return '<div class="genai-muted">No resolved chains available.</div>'
    parts = ['<div class="genai-guardrail-chain">']
    for card in cards:
        label = _text(card.get("label")) or _text(card.get("edge")) or "Chain"
        count = int(_number(card.get("count")) or 0)
        parts.append('<section class="genai-guardrail-edge">')
        parts.append(
            f"<h4>{escape(label)} chain "
            f'<span class="genai-guardrail-count">{count} step(s)</span></h4>'
        )
        nodes = card.get("nodes") or []
        if not nodes:
            parts.append('<div class="genai-muted">No guardrails configured on this edge.</div>')
        for index, raw_node in enumerate(nodes):
            node = _mapping(raw_node)
            if index:
                parts.append('<span class="genai-guardrail-arrow" aria-hidden="true">→</span>')
            provider = escape(_text(node.get("provider")) or "unknown")
            kind = escape(_text(node.get("type")) or "-")
            stage = escape(_text(node.get("stage")) or "-")
            order = int(_number(node.get("order")) or index + 1)
            options = node.get("options") or []
            options_html = (
                key_value_markdown(options, title="Options") if options else ""
            )
            parts.append(
                '<div class="genai-guardrail-node">'
                f'<span class="genai-guardrail-order">{order}</span>'
                '<div class="genai-guardrail-node-body">'
                f"<strong>{provider}</strong>"
                f'<div class="genai-muted">{kind} · {stage}</div>'
                f"{options_html}</div></div>"
            )
        parts.append("</section>")
    parts.append("</div>")
    return "".join(parts)


def decision_badge(decision: Any) -> Dict[str, Any]:
    key = _text(decision).lower() or "unknown"
    label = _text(decision) or "unknown"
    badge = badge_model(key, label)
    badge["tone"] = {
        "allow": "success",
        "redact": "warning",
        "block": "danger",
    }.get(key, "neutral")
    badge["color"] = status_color(key)
    return badge


def decision_rows(decisions: Sequence[Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for index, raw_record in enumerate(decisions or []):
        record = _mapping(raw_record)
        if not record:
            continue
        safe = redact_payload(dict(record))
        decision = _text(safe.get("decision")) or "unknown"
        rows.append(
            {
                "index": index + 1,
                "request_id": _short(safe.get("request_id"), 48) or "-",
                "time": _timestamp(safe.get("timestamp")),
                "guardrail": _text(safe.get("guardrail")) or "unknown",
                "stage": _text(safe.get("stage")) or "-",
                "decision": decision,
                "badge": decision_badge(decision),
                "allowed": format_bool(safe.get("allowed"), fallback="-"),
                "replay": "replay" if safe.get("replayed") is True else "-",
                "reason": _short(safe.get("reason")) or "-",
                "labels": ", ".join(_labels(safe.get("labels"))) or "-",
                "raw": safe,
            }
        )
    return rows


def decision_history_stats(decisions: Sequence[Any]) -> Dict[str, Any]:
    """Count a decision page while excluding cache replays from hit-rate."""
    records = [_mapping(item) for item in decisions or []]
    records = [item for item in records if item]
    effective = [item for item in records if item.get("replayed") is not True]
    counts = {
        decision: sum(
            1
            for item in effective
            if _text(item.get("decision")).lower() == decision
        )
        for decision in DECISION_ORDER
    }
    total = len(effective)
    return {
        "fetched": len(records),
        "replays": len(records) - total,
        "total": total,
        "blocks": counts["block"],
        "redactions": counts["redact"],
        "allow_rate": round((counts["allow"] / total) * 100, 1) if total else 0.0,
    }


def decision_history_markdown(rows: Sequence[Mapping[str, Any]]) -> str:
    if not rows:
        return '<div class="genai-muted">No decision history recorded yet.</div>'
    parts = [
        '<div class="genai-table-scroll"><table class="genai-decision-table">',
        "<thead><tr><th>Request</th><th>Time</th><th>Guardrail</th><th>Stage</th>"
        "<th>Outcome</th><th>Replay</th><th>Allowed</th><th>Reason</th>"
        "<th>Labels</th><th>Record</th></tr></thead><tbody>",
    ]
    for row in rows:
        badge = row.get("badge")
        badge_html = badge_markdown(badge) if isinstance(badge, Mapping) else ""
        raw_json = escape(json.dumps(row.get("raw") or {}, sort_keys=True, default=str))
        replay = _text(row.get("replay")) or "-"
        replay_html = (
            f'<span class="genai-replay-marker">{escape(replay)}</span>'
            if replay != "-"
            else "-"
        )
        parts.append(
            "<tr>"
            f'<td>{escape(_text(row.get("request_id")) or "-")}</td>'
            f'<td>{escape(_text(row.get("time")) or "-")}</td>'
            f'<td>{escape(_text(row.get("guardrail")) or "unknown")}</td>'
            f'<td>{escape(_text(row.get("stage")) or "-")}</td>'
            f"<td>{badge_html}</td>"
            f"<td>{replay_html}</td>"
            f'<td>{escape(_text(row.get("allowed")) or "-")}</td>'
            f'<td>{escape(_text(row.get("reason")) or "-")}</td>'
            f'<td>{escape(_text(row.get("labels")) or "-")}</td>'
            '<td><details class="genai-raw-record"><summary>Raw</summary>'
            f"<pre>{raw_json}</pre></details></td>"
            "</tr>"
        )
    parts.append("</tbody></table></div>")
    return "".join(parts)


def hit_rate_rows(metrics: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return guardrail_chart_data(metrics)


def hit_rate_markdown(rows: Sequence[Mapping[str, Any]]) -> str:
    return guardrail_chart_markdown(list(rows))


def hit_rate_summary(metrics: Mapping[str, Any]) -> Dict[str, Any]:
    guardrails = _mapping(_mapping(metrics).get("guardrails"))
    by_decision = _mapping(guardrails.get("by_decision"))
    counts = {
        decision: max(int(_number(by_decision.get(decision)) or 0), 0)
        for decision in DECISION_ORDER
    }
    total = max(int(_number(guardrails.get("total_decisions")) or 0), 0)
    if not total:
        total = sum(counts.values())
    blocks = max(int(_number(guardrails.get("total_blocks")) or 0), 0)
    if not blocks:
        blocks = counts["block"]
    return {
        "total": total,
        "blocks": blocks,
        "redactions": counts["redact"],
        "allow_rate": round((counts["allow"] / total) * 100, 1) if total else 0.0,
    }


def guardrail_view_models(
    introspection: Mapping[str, Any],
    metrics: Optional[Mapping[str, Any]] = None,
    decisions: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    payload = _mapping(introspection)
    errors = [_text(item) for item in (payload.get("errors") or []) if _text(item)]
    enabled = bool(payload.get("enabled"))
    kpis = kpi_strip(
        [
            {
                "label": "Enabled",
                "value": "yes" if enabled else "no",
                "status": "ok" if enabled else "disabled",
            },
            {"label": "Profile", "value": _text(payload.get("profile")) or "none"},
            {"label": "Providers", "value": len(payload.get("providers") or [])},
            {
                "label": "Config errors",
                "value": len(errors),
                "status": "warning" if errors else "ok",
            },
        ]
    )
    return {
        "kpis": kpis,
        "chain": chain_cards(payload),
        "hit_rate": hit_rate_summary(metrics or {}),
        "hit_rate_rows": hit_rate_rows(metrics or {}),
        "decisions": decision_rows(decisions or []),
        "errors": errors,
    }


def wireframe_hit_rate_rows(metrics: Mapping[str, Any]) -> List[Dict[str, Any]]:
    rows = hit_rate_rows(metrics)
    for row in rows:
        total = max(int(_number(row.get("total")) or 0), 0)
        row["display"] = f"{total} decision" if total == 1 else f"{total} decisions"
    return rows


def wireframe_hit_rate_markdown(rows: Sequence[Mapping[str, Any]]) -> str:
    if not rows:
        return '<div class="genai-muted">No guardrail decisions recorded in this window.</div>'
    parts = ['<div class="genai-guardrail-chart">']
    for row in rows:
        segments: List[str] = []
        for segment in row.get("segments") or []:
            decision = _text(segment.get("decision"))
            count = max(int(_number(segment.get("count")) or 0), 0)
            width = max(0.0, min(100.0, _number(segment.get("width")) or 0.0))
            segments.append(
                f'<span class="genai-guardrail-segment genai-guardrail-{escape(decision)}" '
                f'style="width:{width:.2f}%" title="{escape(decision)}: {count}"></span>'
            )
        total = max(int(_number(row.get("total")) or 0), 0)
        display = escape(_text(row.get("display")) or f"{total} decisions")
        parts.append(
            '<div class="genai-guardrail-row">'
            f'<span class="genai-guardrail-label">{escape(_text(row.get("label")) or "-")}</span>'
            '<span class="genai-guardrail-track">' + "".join(segments) + "</span>"
            f'<span class="genai-guardrail-value">{display}</span>'
            "</div>"
        )
    parts.append("</div>")
    return "".join(parts)


def wireframe_empty_state_markdown() -> str:
    return f'<div class="genai-muted">{escape(WIREFRAME_EMPTY_STATE)}</div>'


def wireframe_guardrail_view_models(
    introspection: Mapping[str, Any],
    metrics: Optional[Mapping[str, Any]] = None,
    decisions: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    views = guardrail_view_models(introspection, metrics, decisions)
    views["hit_rate_rows"] = wireframe_hit_rate_rows(metrics or {})
    views["decisions_empty"] = not bool(decisions or [])
    views["empty"] = not (
        bool(_mapping(introspection)) or bool(_mapping(metrics)) or bool(decisions or [])
    )
    return views
