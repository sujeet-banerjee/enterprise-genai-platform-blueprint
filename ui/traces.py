"""Traces timeline/waterfall helpers (issue #133).

Pure helpers to build a timeline from observability latency/stages and
trace payloads; redaction-safe and Streamlit-free.
"""

from __future__ import annotations

from html import escape
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ui.components import (
    badge_markdown,
    badge_model,
    format_cost_usd,
    format_count,
    format_duration_ms,
    key_value_markdown,
    key_value_rows,
    kpi_model,
    kpi_strip_markdown,
    section_card_markdown,
    section_card_model,
)

WIREFRAME_LOOKUP_SECTION = "Request lookup"
WIREFRAME_TIMELINE_SECTION = "Timeline / waterfall"
WIREFRAME_COMPARE_SECTION = "Compare requests"
WIREFRAME_COMPARE_HINT = "Highlights first; all compared metrics behind expander"
WIREFRAME_GUARDRAILS_SECTION = "Guardrail decisions"
WIREFRAME_RESILIENCE_SECTION = "Provider resilience"
WIREFRAME_DRILLDOWN_SECTION = "Drill-down"
WIREFRAME_EVIDENCE_SECTION = "Evidence pack"
WIREFRAME_SPAN_LABEL = "Spans"
WIREFRAME_EMPTY_STATE = (
    "No trace loaded. Enter a request id to inspect an existing trace and its "
    "server stage timeline and evidence pack (#311)."
)
WIREFRAME_FOOTNOTE = (
    "Pure helpers in ui/traces.py; raw trace/evidence only in labeled expanders; "
    "cross-links preserved."
)

STAGE_ORDER = [
    "input_redaction",
    "guardrail_input",
    "query_validation",
    "embedding",
    "retrieval",
    "reranking",
    "query_expansion",
    "token_budget",
    "prompt_build",
    "llm_generation",
    "guardrail_output",
    "evaluation",
]


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _server_stage_rows(item: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Normalize the server ``stages[]`` timeline (#311) when present."""
    raw = item.get("stages")
    if not isinstance(raw, (list, tuple)):
        return []
    rows: List[Dict[str, Any]] = []
    for stage in raw:
        if not isinstance(stage, Mapping):
            continue
        name = stage.get("name") or stage.get("stage")
        if not name:
            continue
        duration = _num(stage.get("duration_ms"))
        if duration is None:
            duration = _num(stage.get("ms"))
        start = _num(stage.get("start_ms"))
        share = _num(stage.get("share_pct"))
        rows.append(
            {
                "stage": str(name),
                "ms": float(duration or 0.0),
                "duration_ms": float(duration or 0.0),
                "start_ms": start,
                "share_pct": share,
                "count": stage.get("count"),
                "status": stage.get("status"),
                "span_id": stage.get("span_id"),
            }
        )
    return rows


def build_timeline(item: Mapping[str, Any]) -> List[Dict[str, Any]]:
    server_rows = _server_stage_rows(item)
    if server_rows:
        total = sum(row["duration_ms"] for row in server_rows) or 0.0
        for row in server_rows:
            share = row.get("share_pct")
            row["pct"] = (
                round(float(share), 1)
                if share is not None
                else (round(row["duration_ms"] / total * 100.0, 1) if total else 0.0)
            )
        return server_rows
    latency = item.get("latency") or {}
    stages = latency.get("stages") or {}
    rows = []
    total = _num(latency.get("total_ms")) or 0.0
    order = list(STAGE_ORDER)
    # include any extra stages in sorted order after known
    for k in stages.keys():
        if k not in order:
            order.append(k)
    for stage in order:
        info = stages.get(stage)
        if not isinstance(info, Mapping):
            continue
        ms = _num(info.get("ms")) or 0.0
        if ms == 0.0 and stage not in stages:
            continue
        pct = round((ms / total * 100.0), 1) if total > 0 else 0.0
        rows.append(
            {
                "stage": stage,
                "ms": ms,
                "pct": pct,
                "share_pct": pct,
                "duration_ms": ms,
                "start_ms": None,
                "count": info.get("count"),
                "status": None,
                "span_id": None,
            }
        )
    if not rows and total > 0:
        rows.append(
            {
                "stage": "total",
                "ms": total,
                "pct": 100.0,
                "share_pct": 100.0,
                "duration_ms": total,
                "start_ms": 0.0,
                "count": None,
                "status": None,
                "span_id": None,
            }
        )
    return rows


def build_waterfall(item: Mapping[str, Any], bar_width: int = 28) -> List[Dict[str, Any]]:
    server_rows = _server_stage_rows(item)
    if server_rows:
        total = sum(row["duration_ms"] for row in server_rows) or 0.0
        rows: List[Dict[str, Any]] = []
        for row in sorted(
            server_rows,
            key=lambda row: (
                row["start_ms"] if row["start_ms"] is not None else 0.0,
                row["stage"],
            ),
        ):
            start = float(row["start_ms"] or 0.0)
            duration = max(0.0, float(row["duration_ms"] or 0.0))
            share = row.get("share_pct")
            pct = (
                round(float(share), 1)
                if share is not None
                else (round(duration / total * 100.0, 1) if total else 0.0)
            )
            filled = (
                min(bar_width, int(round(duration / total * bar_width)))
                if duration and total
                else 0
            )
            rows.append(
                {
                    "stage": row["stage"],
                    "start_ms": round(start, 3),
                    "end_ms": round(start + duration, 3),
                    "duration_ms": round(duration, 3),
                    "pct": pct,
                    "share_pct": pct,
                    "count": row.get("count"),
                    "status": row.get("status"),
                    "span_id": row.get("span_id"),
                    "bar": "[" + ("#" * filled) + ("." * (bar_width - filled)) + "]",
                }
            )
        return rows
    latency = item.get("latency") or {}
    if not isinstance(latency, Mapping):
        latency = {}
    stages = latency.get("stages") or {}
    if not isinstance(stages, Mapping):
        stages = {}
    stage_ms = {
        str(name): _num(info.get("ms"))
        for name, info in stages.items()
        if isinstance(info, Mapping) and _num(info.get("ms")) is not None
    }
    total = _num(latency.get("total_ms")) or sum(value or 0.0 for value in stage_ms.values())
    order = list(STAGE_ORDER) + sorted(name for name in stage_ms if name not in STAGE_ORDER)
    rows: List[Dict[str, Any]] = []
    cursor = 0.0
    for stage in order:
        if stage not in stage_ms:
            continue
        duration = max(0.0, float(stage_ms[stage] or 0.0))
        start = cursor
        end = cursor + duration
        cursor = end
        pct = round(duration / total * 100.0, 1) if total > 0 else 0.0
        filled = min(bar_width, int(round(duration / total * bar_width))) if duration and total else 0
        rows.append(
            {
                "stage": stage,
                "start_ms": round(start, 3),
                "end_ms": round(end, 3),
                "duration_ms": round(duration, 3),
                "pct": pct,
                "count": stages.get(stage, {}).get("count") if isinstance(stages.get(stage), Mapping) else None,
                "bar": "[" + ("#" * filled) + ("." * (bar_width - filled)) + "]",
            }
        )
    if not rows and total > 0:
        rows.append(
            {
                "stage": "total",
                "start_ms": 0.0,
                "end_ms": round(total, 3),
                "duration_ms": round(total, 3),
                "pct": 100.0,
                "count": None,
                "bar": "[" + ("#" * bar_width) + "]",
            }
        )
    return rows


def waterfall_markdown(rows: Sequence[Mapping[str, Any]]) -> str:
    if not rows:
        return '<div class="genai-card genai-muted">No stage latency recorded.</div>'
    parts = [
        '<table class="genai-waterfall-table"><thead><tr><th>Stage</th><th>Start</th>'
        "<th>Duration</th><th>Share</th><th>Span</th><th>Bar</th></tr></thead><tbody>"
    ]
    for row in rows:
        raw_pct = _num(row.get("pct")) or 0.0
        pct = min(100.0, max(0.0, raw_pct))
        parts.append(
            "<tr>"
            f'<td class="genai-waterfall-stage">{escape(str(row.get("stage") or "-"))}</td>'
            f'<td>{escape(format_duration_ms(row.get("start_ms"), "-"))}</td>'
            f'<td>{escape(format_duration_ms(row.get("duration_ms"), "-"))}</td>'
            f'<td>{pct:.1f}%</td>'
            '<td><div class="genai-waterfall-track">'
            f'<span class="genai-waterfall-fill" style="width: {pct:.1f}%"></span>'
            "</div></td>"
            f'<td><code>{escape(str(row.get("bar") or ""))}</code></td>'
            "</tr>"
        )
    parts.append("</tbody></table>")
    return "".join(parts)


def trace_summary_view(trace: Mapping[str, Any]) -> Dict[str, Any]:
    latency = trace.get("latency") or {}
    if not isinstance(latency, Mapping):
        latency = {}
    cost = trace.get("cost") or {}
    attribution = trace.get("attribution") or {}
    if not isinstance(attribution, Mapping):
        attribution = {}
    observability = trace.get("observability") or {}
    if not isinstance(observability, Mapping):
        observability = {}
    otel = observability.get("otel") or (trace.get("otel") or {})
    if not isinstance(otel, Mapping):
        otel = {}
    decisions = trace.get("guardrail_decisions") or []
    if not isinstance(decisions, Sequence) or isinstance(decisions, (str, bytes)):
        decisions = []
    blocks = sum(
        1
        for decision in decisions
        if isinstance(decision, Mapping)
        and str(decision.get("decision") or "").lower() == "block"
    )
    redactions = sum(
        1
        for decision in decisions
        if isinstance(decision, Mapping)
        and str(decision.get("decision") or "").lower() == "redact"
    )
    document_count = 0
    for key in ("retrieved_documents", "final_document_ordering", "initial_retrieved_documents"):
        value = trace.get(key)
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            document_count = len(value)
            break
    failure_tags = trace.get("failure_tags") or []
    if not isinstance(failure_tags, Sequence) or isinstance(failure_tags, (str, bytes)):
        failure_tags = []
    status = str(trace.get("status") or ("degraded" if failure_tags else "success"))
    direct_cost = _num(trace.get("cost_usd"))
    estimated_cost = _num(cost.get("estimated_cost_usd")) if isinstance(cost, Mapping) else None
    return {
        "request_id": str(observability.get("request_id") or trace.get("request_id") or ""),
        "status": status,
        "failure_type": str(trace.get("failure_type") or ""),
        "failure_tags": ", ".join(str(tag) for tag in failure_tags),
        "tenant": str(trace.get("tenant") or ""),
        "workspace": str(trace.get("workspace") or ""),
        "app": str(trace.get("app") or ""),
        "user": str(attribution.get("user") or ""),
        "total_ms": _num(latency.get("total_ms")),
        "cost_usd": direct_cost if direct_cost is not None else estimated_cost,
        "documents": document_count,
        "guardrail_total": len(decisions),
        "guardrail_blocks": blocks,
        "guardrail_redactions": redactions,
        "cache_hit": bool(trace.get("cache_hit")),
        "otel_trace_id": str(otel.get("trace_id") or ""),
        "otel_span_id": str(otel.get("span_id") or ""),
    }


def summary_badges(summary: Mapping[str, Any]) -> List[Dict[str, Any]]:
    status = str(summary.get("status") or "unknown").lower()
    failure_type = str(summary.get("failure_type") or "")
    if failure_type or "fail" in status or "block" in status:
        outcome = badge_model("blocked", "Failed")
    elif "degrad" in status or "warn" in status:
        outcome = badge_model("warning", "Degraded")
    else:
        outcome = badge_model("success", "Success")
    badges = [outcome]
    badges.append(
        badge_model("success" if summary.get("cache_hit") else "neutral",
                    "Cache hit" if summary.get("cache_hit") else "Cache miss")
    )
    blocks = int(summary.get("guardrail_blocks") or 0)
    redactions = int(summary.get("guardrail_redactions") or 0)
    if blocks:
        badges.append(badge_model("blocked", f"{blocks} blocked"))
    elif redactions:
        badges.append(badge_model("warning", f"{redactions} redacted"))
    else:
        badges.append(badge_model("neutral", "No guardrail hits"))
    tenant = str(summary.get("tenant") or "")
    if tenant:
        badges.append(badge_model("neutral", f"tenant: {tenant}"))
    if summary.get("otel_trace_id"):
        badges.append(badge_model("neutral", "OTel linked"))
    return badges


def wireframe_summary_rows(trace: Mapping[str, Any]) -> List[Dict[str, Any]]:
    summary = trace_summary_view(trace)
    return [
        {"label": "Request id", "value": summary["request_id"] or "-", "sensitive": False},
        {"label": "Tenant", "value": summary["tenant"] or "-", "sensitive": False},
        {"label": "Workspace", "value": summary["workspace"] or "-", "sensitive": False},
        {"label": "App", "value": summary["app"] or "-", "sensitive": False},
        {"label": "User", "value": summary["user"] or "-", "sensitive": False},
        {"label": "trace_id", "value": summary["otel_trace_id"] or "-", "sensitive": False},
        {"label": "span_id", "value": summary["otel_span_id"] or "-", "sensitive": False},
        {"label": "Failure type", "value": summary["failure_type"] or "-", "sensitive": False},
        {"label": "Failure tags", "value": summary["failure_tags"] or "-", "sensitive": False},
    ]


def summary_card_markdown(trace: Mapping[str, Any]) -> str:
    summary = trace_summary_view(trace)
    badges = summary_badges(summary)
    badges_html = '<div class="genai-query-badges">' + "".join(
        badge_markdown(badge) for badge in badges
    ) + "</div>"
    kpis = kpi_strip_markdown(
        [
            kpi_model("Outcome", summary["status"]),
            kpi_model("Latency", format_duration_ms(summary["total_ms"])),
            kpi_model("Cost", format_cost_usd(summary["cost_usd"])),
            kpi_model("Documents", format_count(summary["documents"])),
        ]
    )
    details = key_value_markdown(wireframe_summary_rows(trace))
    description = f"{summary['request_id'] or 'request'} · {summary['status']}"
    return section_card_markdown(
        section_card_model("Request summary", description, badges_html + kpis + details)
    )


def _diff_tone(row: Mapping[str, Any]) -> str:
    metric = str(row.get("metric") or "").lower()
    delta = _num(row.get("delta"))
    if delta is None:
        if str(row.get("change") or "") != "changed":
            return "neutral"
        left = str(row.get("left") or "").lower()
        right = str(row.get("right") or "").lower()
        right_positive = right in {"true", "yes", "1"}
        left_positive = left in {"true", "yes", "1"}
        if (
            "cache" in metric
            or "success" in metric
            or "hit" in metric
            or "score" in metric
            or "precision" in metric
            or "recall" in metric
        ):
            if right_positive and not left_positive:
                return "better"
            if left_positive and not right_positive:
                return "worse"
        if (
            "failure" in metric
            or "block" in metric
            or "guardrail" in metric
            or "attempt" in metric
        ):
            if right_positive and not left_positive:
                return "worse"
            if left_positive and not right_positive:
                return "better"
        return "changed"
    if delta == 0:
        return "neutral"
    if "failure" in metric or "block" in metric or "guardrail" in metric or "attempt" in metric:
        return "worse" if delta > 0 else "better"
    if "cache" in metric or "success" in metric:
        return "better" if delta > 0 else "worse"
    return "worse" if delta > 0 else "better"


def compare_highlight_markdown(rows: Sequence[Mapping[str, Any]]) -> str:
    if not rows:
        return '<div class="genai-card genai-muted">No differing trace metrics.</div>'
    parts = [
        '<table class="genai-diff-table"><thead><tr><th>Metric</th><th>Request A</th>'
        "<th>Request B</th><th>Delta</th></tr></thead><tbody>"
    ]
    for row in rows:
        tone = _diff_tone(row)
        parts.append(
            "<tr>"
            f'<td>{escape(str(row.get("metric") or "-"))}</td>'
            f'<td>{escape(str(row.get("left") if row.get("left") is not None else "-"))}</td>'
            f'<td>{escape(str(row.get("right") if row.get("right") is not None else "-"))}</td>'
            f'<td class="genai-delta genai-delta-{tone}">{escape(str(row.get("delta") if row.get("delta") != "" else "-"))}</td>'
            "</tr>"
        )
    parts.append("</tbody></table>")
    return "".join(parts)


def span_filters(timeline: List[Mapping[str, Any]]) -> List[str]:
    return [str(r.get("stage")) for r in timeline if r.get("stage")]


def wireframe_span_caption(
    trace: Mapping[str, Any],
    timeline: Optional[List[Mapping[str, Any]]] = None,
) -> str:
    rows = timeline if timeline is not None else build_timeline(trace)
    stages = span_filters(rows)
    if not stages:
        return ""
    return f"{WIREFRAME_SPAN_LABEL}: " + ", ".join(stages)


def wireframe_guardrail_badges(trace: Mapping[str, Any]) -> List[Dict[str, Any]]:
    decisions = trace.get("guardrail_decisions") or []
    if not isinstance(decisions, Sequence) or isinstance(decisions, (str, bytes)):
        return []
    badges: List[Dict[str, Any]] = []
    for decision in decisions:
        if not isinstance(decision, Mapping):
            continue
        name = str(decision.get("guardrail") or "guardrail")
        result = str(decision.get("decision") or "unknown")
        badges.append(badge_model(result, f"{name}: {result}"))
    return badges


def wireframe_guardrail_markdown(trace: Mapping[str, Any]) -> str:
    badges = wireframe_guardrail_badges(trace)
    if not badges:
        return '<div class="genai-card genai-muted">No guardrail decisions on this request.</div>'
    body = '<div class="genai-query-badges">' + "".join(
        badge_markdown(badge) for badge in badges
    ) + "</div>"
    return section_card_markdown(
        section_card_model(
            WIREFRAME_GUARDRAILS_SECTION,
            "Curated decisions; the complete trace stays in the labeled expander.",
            body,
        )
    )


def wireframe_resilience_rows(trace: Mapping[str, Any]) -> List[Dict[str, Any]]:
    resilience = trace.get("resilience")
    if not isinstance(resilience, Mapping):
        observability = trace.get("observability")
        resilience = (
            observability.get("resilience")
            if isinstance(observability, Mapping)
            else None
        )
    if not isinstance(resilience, Mapping):
        return []
    tags = resilience.get("tags") or []
    values = {
        "served_by": resilience.get("served_by") or "-",
        "attempts": resilience.get("attempts") if resilience.get("attempts") is not None else "-",
        "retries": resilience.get("retries") if resilience.get("retries") is not None else "-",
        "failovers": (
            resilience.get("failovers") if resilience.get("failovers") is not None else "-"
        ),
        "breaker_opens": (
            resilience.get("breaker_opens")
            if resilience.get("breaker_opens") is not None
            else "-"
        ),
        "tags": ", ".join(str(tag) for tag in tags) if isinstance(tags, Sequence) else "-",
    }
    return key_value_rows(values, labels={key: key for key in values}, redact=False)


def wireframe_resilience_markdown(trace: Mapping[str, Any]) -> str:
    rows = wireframe_resilience_rows(trace)
    if not rows:
        return '<div class="genai-card genai-muted">No provider resilience recorded on this request.</div>'
    return key_value_markdown(
        rows,
        title=WIREFRAME_RESILIENCE_SECTION,
        description="Curated fields; the complete payload stays in the labeled expander.",
    )


def _wireframe_stage_ms(trace: Mapping[str, Any], stage: str) -> Optional[float]:
    latency = trace.get("latency")
    if not isinstance(latency, Mapping):
        return None
    stages = latency.get("stages")
    if not isinstance(stages, Mapping):
        return None
    info = stages.get(stage)
    return _num(info.get("ms")) if isinstance(info, Mapping) else None


def wireframe_compare_rows(
    left: Mapping[str, Any], right: Mapping[str, Any]
) -> List[Dict[str, Any]]:
    ls = trace_summary_view(left)
    rs = trace_summary_view(right)
    left_latency = _num(ls["total_ms"])
    right_latency = _num(rs["total_ms"])
    latency_delta = (
        right_latency - left_latency
        if left_latency is not None and right_latency is not None
        else None
    )
    latency_tone = (
        "neutral"
        if latency_delta is None or latency_delta == 0
        else ("better" if latency_delta < 0 else "worse")
    )
    left_cost = _num(ls["cost_usd"])
    right_cost = _num(rs["cost_usd"])
    cost_delta = (
        right_cost - left_cost if left_cost is not None and right_cost is not None else None
    )
    cost_tone = (
        "neutral"
        if cost_delta is None or cost_delta == 0
        else ("better" if cost_delta < 0 else "worse")
    )
    left_cache = bool(ls["cache_hit"])
    right_cache = bool(rs["cache_hit"])
    cache_tone = (
        "neutral"
        if left_cache == right_cache
        else ("better" if right_cache else "worse")
    )
    left_retrieval = _wireframe_stage_ms(left, "retrieval")
    right_retrieval = _wireframe_stage_ms(right, "retrieval")
    retrieval_delta = (
        right_retrieval - left_retrieval
        if left_retrieval is not None and right_retrieval is not None
        else None
    )
    retrieval_tone = (
        "neutral"
        if retrieval_delta is None or retrieval_delta == 0
        else ("better" if retrieval_delta < 0 else "worse")
    )
    return [
        {
            "metric": "total latency (ms)",
            "left": format_duration_ms(left_latency),
            "right": format_duration_ms(right_latency),
            "delta": (
                f"{latency_delta:+.1f} ms"
                if latency_delta is not None and latency_delta != 0
                else ("same" if latency_delta == 0 else "-")
            ),
            "tone": latency_tone,
            "highlight": latency_delta not in (None, 0),
        },
        {
            "metric": "cost (usd)",
            "left": format_cost_usd(left_cost),
            "right": format_cost_usd(right_cost),
            "delta": (
                f"{cost_delta:+,.4f} USD"
                if cost_delta is not None and cost_delta != 0
                else ("same" if cost_delta == 0 else "-")
            ),
            "tone": cost_tone,
            "highlight": cost_delta not in (None, 0),
        },
        {
            "metric": "cache hit",
            "left": "yes" if left_cache else "no",
            "right": "yes" if right_cache else "no",
            "delta": "same" if left_cache == right_cache else ("hit" if right_cache else "miss"),
            "tone": cache_tone,
            "highlight": left_cache != right_cache,
        },
        {
            "metric": "retrieval (ms)",
            "left": format_duration_ms(left_retrieval),
            "right": format_duration_ms(right_retrieval),
            "delta": (
                f"{retrieval_delta:+.1f} ms"
                if retrieval_delta is not None and retrieval_delta != 0
                else ("same" if retrieval_delta == 0 else "-")
            ),
            "tone": retrieval_tone,
            "highlight": retrieval_delta not in (None, 0),
        },
    ]


def wireframe_compare_markdown(rows: Sequence[Mapping[str, Any]]) -> str:
    if not rows:
        return '<div class="genai-card genai-muted">No trace metrics to compare.</div>'
    parts = [
        '<table class="genai-diff-table"><thead><tr><th>Metric</th><th>A</th>'
        "<th>B</th><th>Delta</th></tr></thead><tbody>"
    ]
    for row in rows:
        tone = str(row.get("tone") or _diff_tone(row))
        parts.append(
            "<tr>"
            f'<td>{escape(str(row.get("metric") or "-"))}</td>'
            f'<td>{escape(str(row.get("left") if row.get("left") is not None else "-"))}</td>'
            f'<td>{escape(str(row.get("right") if row.get("right") is not None else "-"))}</td>'
            f'<td class="genai-delta genai-delta-{escape(tone)}">'
            f'{escape(str(row.get("delta") if row.get("delta") not in (None, "") else "-"))}'
            "</td></tr>"
        )
    parts.append("</tbody></table>")
    return "".join(parts)


def wireframe_empty_state_markdown() -> str:
    body = f'<p class="genai-card-description">{escape(WIREFRAME_EMPTY_STATE)}</p>'
    return section_card_markdown(
        section_card_model(WIREFRAME_LOOKUP_SECTION, "Stage timeline and evidence", body)
    )


def trace_context(item: Mapping[str, Any]) -> Dict[str, Any]:
    obs = item.get("observability") or {}
    otel = obs.get("otel") or {}
    ctx = {}
    if otel.get("trace_id"):
        ctx["trace_id"] = otel["trace_id"]
    if otel.get("span_id"):
        ctx["span_id"] = otel["span_id"]
    if obs.get("request_id") or item.get("request_id"):
        ctx["request_id"] = obs.get("request_id") or item.get("request_id")
    return ctx


def redaction_safe_view(trace: Mapping[str, Any]) -> Dict[str, Any]:
    """Return a copy with obvious secret-like keys removed (defensive)."""
    out = {}
    for k, v in trace.items():
        kl = str(k).lower()
        if "key" in kl or "secret" in kl or "token" in kl:
            out[k] = "[REDACTED]"
            continue
        if isinstance(v, Mapping):
            out[k] = redaction_safe_view(v)
        elif isinstance(v, list):
            out[k] = [redaction_safe_view(x) if isinstance(x, Mapping) else x for x in v]
        else:
            out[k] = v
    return out
