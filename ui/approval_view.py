"""Pure structured view models for the HITL Approvals screen (issue #249).

No Streamlit or backend imports. Helpers consume already-redacted approval
records and return escaped HTML fragments for thin renderers in ``ui/app.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlencode

from ui.approvals import (
    DEFAULT_SLA_CRITICAL_HOURS,
    DEFAULT_SLA_WARNING_HOURS,
    approval_rows,
    decision_payload,
    evidence_links,
    sla_bucket,
)
from ui.components import (
    badge_markdown,
    badge_model,
    key_value_markdown,
    key_value_rows,
    kpi_strip,
    kpi_strip_markdown,
    redact_payload,
    section_card_markdown,
    section_card_model,
)

MAX_METADATA_ROWS = 24
MAX_DECISION_ROWS = 10
MAX_EVIDENCE_CHIPS = 12

WIREFRAME_MOCKUP_LABEL = "Illustrative mock-up"
WIREFRAME_SUMMARY_SECTION = "Request summary header"
WIREFRAME_PANELS_SECTION = "Structured context and policy panels (no JSON dump)"
WIREFRAME_EVIDENCE_SECTION = "Evidence and correlation chips"
WIREFRAME_EVIDENCE_CAPTION = (
    "Chips deep-link to Traces or Audit; raw payload stays in the redacted expander."
)
WIREFRAME_DECISIONS_SECTION = "Decision history"
WIREFRAME_DECISION_CAPTION = (
    "Decision {index}: {status} - structured metadata rows with per-entry disclosure"
)
WIREFRAME_RAW_LABEL = "Raw payload (redacted) expander"
WIREFRAME_CONFIRM_SECTION = "Explicit approve / reject confirmation"
WIREFRAME_CONFIRM_LABEL = (
    "[x] I confirm this decision is recorded in the audit trail"
)
WIREFRAME_EMPTY_STATE = "No approval request selected."

__all__ = [
    "approval_detail_view",
    "context_policy_panels",
    "decision_confirmation_markdown",
    "decision_confirmation_view",
    "decision_history_markdown",
    "evidence_chips_markdown",
    "flatten_metadata",
    "request_summary_markdown",
    "request_summary_view",
    "wireframe_approval_view_models",
    "wireframe_confirmation_markdown",
    "wireframe_decision_markdown",
    "wireframe_empty_state_markdown",
    "wireframe_evidence_markdown",
    "wireframe_panels_markdown",
    "wireframe_summary_markdown",
]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value).strip()


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _format_decided_at(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            moment = datetime.fromtimestamp(float(value), tz=timezone.utc)
            return moment.strftime("%Y-%m-%d %H:%M:%S UTC")
        except (OSError, OverflowError, ValueError):
            return _text(value)
    return _text(value)


def flatten_metadata(value: Any, prefix: str = "", max_rows: int = MAX_METADATA_ROWS) -> Dict[str, Any]:
    """Flatten nested metadata into bounded, dotted key-value pairs."""
    rows: Dict[str, Any] = {}
    if not isinstance(value, Mapping):
        if value is not None:
            rows[prefix or "value"] = value
        return rows
    for raw_key, item in value.items():
        key = _text(raw_key) or "unnamed"
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(item, Mapping) and item:
            rows.update(flatten_metadata(item, path, max_rows))
        elif isinstance(item, (list, tuple)) and item:
            for index, element in enumerate(item):
                element_path = f"{path}.{index}"
                if isinstance(element, (Mapping, list, tuple)) and element:
                    rows.update(flatten_metadata(element, element_path, max_rows))
                else:
                    rows[element_path] = element
        else:
            rows[path] = item
        if len(rows) >= max_rows:
            break
    return dict(list(rows.items())[:max_rows])


def metadata_rows(value: Any, max_rows: int = MAX_METADATA_ROWS) -> List[Dict[str, Any]]:
    return key_value_rows(flatten_metadata(value, max_rows=max_rows))


def _status_badge(status: Any, label: Any = None) -> Dict[str, Any]:
    key = _text(status).lower()
    badge = badge_model(key, label or key or "unknown")
    if "approv" in key:
        badge["tone"] = "success"
    elif "reject" in key or "denied" in key:
        badge["tone"] = "danger"
    elif key in {"critical", "block", "blocked"}:
        badge["tone"] = "danger"
    elif key == "warning":
        badge["tone"] = "warning"
    elif key == "ok":
        badge["tone"] = "success"
    return badge


def request_summary_view(
    record: Any,
    now: Optional[float] = None,
    warning_hours: float = DEFAULT_SLA_WARNING_HOURS,
    critical_hours: float = DEFAULT_SLA_CRITICAL_HOURS,
) -> Dict[str, Any]:
    source = _mapping(record)
    rows = approval_rows([source], now, warning_hours, critical_hours)
    row = rows[0] if rows else {}
    bucket = sla_bucket(source, now, warning_hours, critical_hours)
    status = _text(row.get("status")) or "unknown"
    sla = _text(row.get("sla")) or "Unknown"
    kpis = kpi_strip(
        [
            {
                "label": "Status",
                "value": status.replace("_", " ").title(),
                "status": _status_badge(status),
            },
            {
                "label": "SLA",
                "value": sla,
                "status": _status_badge(bucket, sla),
            },
            {"label": "Action", "value": _text(row.get("action")) or "-"},
            {"label": "Requester", "value": _text(row.get("requester")) or "-"},
            {"label": "Tenant", "value": _text(row.get("tenant")) or "-"},
        ]
    )
    details = key_value_rows(
        {
            "Request ID": _text(row.get("request_id")) or "-",
            "Reason": _text(row.get("reason")) or "-",
            "Created": _text(row.get("created")) or "-",
            "Age": _text(row.get("age")) or "-",
            "Policy": _text(row.get("policy")) or "-",
            "Workspace": _text(row.get("workspace")) or "-",
            "App": _text(row.get("app")) or "-",
        },
        redact=False,
    )
    return {
        "kpis": kpis,
        "rows": details,
        "markdown": section_card_markdown(
            section_card_model(
                title="Approval request summary",
                description="Status, SLA, action and ownership for this HITL request.",
                body_html=kpi_strip_markdown(kpis) + key_value_markdown(details),
            )
        ),
    }


def request_summary_markdown(
    record: Any,
    now: Optional[float] = None,
    warning_hours: float = DEFAULT_SLA_WARNING_HOURS,
    critical_hours: float = DEFAULT_SLA_CRITICAL_HOURS,
) -> str:
    return str(
        request_summary_view(record, now, warning_hours, critical_hours)["markdown"]
    )


def context_policy_panels(record: Any) -> Dict[str, str]:
    source = _mapping(record)
    context_rows = metadata_rows(source.get("context"))
    policy_rows = metadata_rows(source.get("policy"))
    return {
        "context": key_value_markdown(
            context_rows,
            title="Request context",
            description="Redacted metadata supplied with the approval request.",
        ),
        "policy": key_value_markdown(
            policy_rows,
            title="Policy metadata",
            description="Resolved policy bundle and decision requirements.",
        ),
    }


def _evidence_route(kind: str) -> Optional[tuple[str, str]]:
    lower = kind.strip().lower()
    if "audit" in lower:
        return "Audit", "audit_request"
    if lower == "request_id" or lower.endswith("_request_id"):
        return "Traces", "traces_request_id"
    return None


def evidence_chips_markdown(links: Any, max_chips: int = MAX_EVIDENCE_CHIPS) -> str:
    chips: List[str] = []
    for raw_link in list(links or [])[:max_chips]:
        link = _mapping(raw_link)
        kind = _text(link.get("kind")) or "correlation"
        value = _text(link.get("value"))
        if not value:
            continue
        label = escape(f"{kind}: {value}")
        route = _evidence_route(kind)
        if route is None:
            chips.append(
                '<span class="genai-chip" '
                'title="Copy this id; it is not an API request id.">'
                f"{label} <span class=\"genai-chip-note\">copy only</span></span>"
            )
            continue
        screen, param = route
        query = escape(urlencode({"screen": screen, param: value}), quote=True)
        chips.append(
            f'<a class="genai-chip genai-chip-link" href="?{query}" '
            f'title="Open in {escape(screen)}">{label}</a>'
        )
    if not chips:
        return '<div class="genai-card genai-muted">No correlation ids recorded.</div>'
    return f'<div class="genai-evidence-chips">{"".join(chips)}</div>'


def decision_history_markdown(record: Any, max_entries: int = MAX_DECISION_ROWS) -> str:
    source = _mapping(record)
    context = _mapping(source.get("context"))
    history = _mapping(source.get("history"))
    decisions = (
        source.get("decisions")
        or history.get("decisions")
        or context.get("decisions")
        or []
    )
    if not isinstance(decisions, (list, tuple)):
        decisions = [decisions]
    entries: List[str] = []
    for index, raw_entry in enumerate(list(decisions)[:max_entries], 1):
        entry = _mapping(raw_entry)
        label = _text(entry.get("decision")) or _text(entry.get("outcome")) or "recorded"
        rows = metadata_rows(entry)
        entries.append(
            '<details class="genai-raw-record">'
            f"<summary>Decision {index}: {escape(label)}</summary>"
            f"{key_value_markdown(rows)}</details>"
        )
    if not entries:
        scalar = {
            "decided_at": source.get("decided_at"),
            "decided_by": source.get("decided_by"),
            "decision_note": source.get("decision_note"),
        }
        if any(_text(value) for value in scalar.values()):
            status = _text(source.get("status")).lower()
            label = status if status in {"approved", "rejected"} else "recorded"
            rows = key_value_rows(
                {
                    "Decision": label,
                    "Decided at": _format_decided_at(scalar["decided_at"]),
                    "Decided by": _text(scalar["decided_by"]) or "-",
                    "Note": _text(scalar["decision_note"]) or "-",
                }
            )
            entries.append(
                '<details class="genai-raw-record">'
                f"<summary>Decision 1: {escape(label)}</summary>"
                f"{key_value_markdown(rows)}</details>"
            )
    if not entries:
        return '<div class="genai-card genai-muted">No decision history recorded yet.</div>'
    return f'<div class="genai-decision-history">{"".join(entries)}</div>'


def _first_value(source: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = source.get(key)
        if _text(value):
            return value
    return None


def _wireframe_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return _text(value)


def wireframe_summary_markdown(
    record: Mapping[str, Any],
    now: Optional[float] = None,
    warning_hours: float = DEFAULT_SLA_WARNING_HOURS,
    critical_hours: float = DEFAULT_SLA_CRITICAL_HOURS,
) -> str:
    view = request_summary_view(record, now, warning_hours, critical_hours)
    values = {str(row["label"]): _text(row["value"]) for row in view["rows"]}
    created = values.get("Created", "-")
    parts = created.split()
    if len(parts) == 3 and parts[2] == "UTC" and ":" in parts[1]:
        created = f"{parts[0]} {parts[1].rsplit(':', 1)[0]} UTC"
    meta = (
        f"Request ID  {values.get('Request Id', '-')} | "
        f"Created  {created} | "
        f"Age  {values.get('Age', '-')}"
    )
    reason = f"Reason  {values.get('Reason', '-')}"
    body = (
        f'<p class="genai-approval-wireframe-meta">{escape(meta)}</p>'
        f'<p class="genai-approval-wireframe-reason">{escape(reason)}</p>'
        + kpi_strip_markdown(view["kpis"])
    )
    return section_card_markdown(
        section_card_model(
            title=WIREFRAME_SUMMARY_SECTION,
            description=WIREFRAME_MOCKUP_LABEL,
            body_html=body,
        )
    )


def wireframe_panels_markdown(record: Mapping[str, Any]) -> str:
    source = redact_payload(_mapping(record))
    context = _mapping(source.get("context"))
    policy = _mapping(source.get("policy"))
    context_pairs = (
        (
            "request_id",
            _first_value(source, ("request_id",))
            or _first_value(context, ("request_id",)),
        ),
        ("trace_id", _first_value(context, ("trace_id", "trace_request_id"))),
        (
            "requester",
            _first_value(context, ("requester",))
            or _first_value(source, ("requester",)),
        ),
        (
            "api_key",
            _first_value(context, ("api_key",)) or _first_value(source, ("api_key",)),
        ),
    )
    policy_pairs = (
        ("policy_id", _first_value(policy, ("policy_id",))),
        ("bundle", _first_value(policy, ("bundle", "policy_bundle"))),
        (
            "action",
            _first_value(policy, ("action",)) or _first_value(source, ("action",)),
        ),
        ("require_approval", _first_value(policy, ("require_approval",))),
    )
    context_rows = key_value_rows(
        {key: _wireframe_scalar(value) for key, value in context_pairs},
        labels={key: key for key, _ in context_pairs},
        redact=False,
    )
    policy_rows = key_value_rows(
        {key: _wireframe_scalar(value) for key, value in policy_pairs},
        labels={key: key for key, _ in policy_pairs},
        redact=False,
    )
    body = (
        '<div class="genai-approval-wireframe">'
        + key_value_markdown(context_rows, "Request context")
        + key_value_markdown(policy_rows, "Policy metadata")
        + "</div>"
    )
    return section_card_markdown(
        section_card_model(
            title=WIREFRAME_PANELS_SECTION,
            description=WIREFRAME_MOCKUP_LABEL,
            body_html=body,
        )
    )


def wireframe_evidence_markdown(
    record: Mapping[str, Any], links: Optional[List[Mapping[str, Any]]] = None
) -> str:
    source = redact_payload(_mapping(record))
    raw_links = links if links is not None else evidence_links(source)
    values: Dict[str, str] = {}
    for link in raw_links:
        item = _mapping(link)
        kind = _text(item.get("kind")).lower()
        value = _text(item.get("value"))
        if kind and value:
            values.setdefault(kind, value)
    request_id = _first_value(source, ("request_id",))
    if request_id:
        values.setdefault("request_id", _text(request_id))
    chips: List[str] = []
    desired = (
        ("request_id", "request_id"),
        ("trace_id", "trace_id"),
        ("audit_request", "audit_request_id"),
        ("run_id", "run_id"),
    )
    for label, kind in desired:
        value = values.get(kind) or values.get(label, "")
        if not value:
            continue
        text = escape(f"{label}: {value}")
        route = _evidence_route("request_id" if label == "request_id" else kind)
        if route is None:
            chips.append(
                f'<span class="genai-chip" title="Copy this id; it is not an API request id.">'
                f'{text} <span class="genai-chip-note">copy only</span></span>'
            )
            continue
        screen, param = route
        query = escape(urlencode({"screen": screen, param: value}), quote=True)
        chips.append(
            f'<a class="genai-chip genai-chip-link" href="?{query}" '
            f'title="Open in {escape(screen)}">{text}</a>'
        )
    if not chips:
        chips.append('<div class="genai-card genai-muted">No correlation ids recorded.</div>')
    return (
        '<div class="genai-approval-wireframe genai-evidence-chips">'
        + "".join(chips)
        + "</div>"
    )


def wireframe_decision_markdown(record: Mapping[str, Any]) -> str:
    source = redact_payload(_mapping(record))
    existing = decision_history_markdown(source)
    if "Decision " in existing:
        return existing
    status = _text(source.get("status")).lower() or "pending"
    rows = key_value_rows(
        {
            "decision": status,
            "decided_at": _format_decided_at(source.get("decided_at")),
            "decided_by": _text(source.get("decided_by")),
            "note": _text(source.get("decision_note") or source.get("note")),
        },
        labels={
            "decision": "decision",
            "decided_at": "decided_at",
            "decided_by": "decided_by",
            "note": "note",
        },
        redact=False,
    )
    summary = escape(WIREFRAME_DECISION_CAPTION.format(index=1, status=status))
    return (
        '<div class="genai-approval-wireframe genai-decision-history">'
        f"<details><summary>{summary}</summary>{key_value_markdown(rows)}</details>"
        "</div>"
    )


def wireframe_confirmation_markdown(
    record: Mapping[str, Any],
    decision: str,
    reviewer: str,
    note: str,
    confirmation_markdown: Optional[str] = None,
) -> str:
    view = decision_confirmation_view(record, decision, reviewer, note)
    choices = "".join(
        badge_markdown(_status_badge(label, label)) for label in ("approved", "rejected")
    )
    base = confirmation_markdown or decision_confirmation_markdown(
        record, decision, reviewer, note
    )
    body = (
        f'<div class="genai-approval-choice-chips">{choices}</div>'
        + base
        + f'<p class="genai-approval-wireframe-check">{escape(WIREFRAME_CONFIRM_LABEL)}</p>'
    )
    return section_card_markdown(
        section_card_model(
            title=WIREFRAME_CONFIRM_SECTION,
            description=_text(view["decision"]),
            body_html=body,
        )
    )


def wireframe_empty_state_markdown() -> str:
    return (
        '<div class="genai-approval-wireframe genai-approval-wireframe-empty genai-muted">'
        f"{escape(WIREFRAME_EMPTY_STATE)}</div>"
    )


def wireframe_approval_view_models(
    record: Mapping[str, Any],
    now: Optional[float] = None,
    warning_hours: float = DEFAULT_SLA_WARNING_HOURS,
    critical_hours: float = DEFAULT_SLA_CRITICAL_HOURS,
) -> Dict[str, str]:
    source = redact_payload(_mapping(record))
    links = evidence_links(source)
    return {
        "summary": wireframe_summary_markdown(record, now, warning_hours, critical_hours),
        "panels": wireframe_panels_markdown(source),
        "evidence": wireframe_evidence_markdown(source, links),
        "decisions": wireframe_decision_markdown(source),
    }


def approval_detail_view(
    record: Any,
    now: Optional[float] = None,
    warning_hours: float = DEFAULT_SLA_WARNING_HOURS,
    critical_hours: float = DEFAULT_SLA_CRITICAL_HOURS,
) -> Dict[str, Any]:
    source = redact_payload(_mapping(record))
    panels = context_policy_panels(source)
    return {
        "summary": request_summary_markdown(source, now, warning_hours, critical_hours),
        "context": str(panels["context"]),
        "policy": str(panels["policy"]),
        "evidence": evidence_chips_markdown(evidence_links(source)),
        "decisions": decision_history_markdown(source),
        "raw": source,
    }


def decision_confirmation_view(
    record: Any,
    decision: Any,
    reviewer: Any = None,
    note: Any = None,
) -> Dict[str, Any]:
    try:
        payload = decision_payload(decision, reviewer, note)
    except ValueError:
        payload = {"decision": "invalid"}
    choice = _text(payload.get("decision")) or "invalid"
    rows = key_value_rows(
        {
            "Request ID": _text(_mapping(record).get("request_id")) or "-",
            "Decision": choice,
            "Reviewer": _text(payload.get("decided_by")) or "not provided",
            "Note": _text(payload.get("note")) or "none",
            "Scope": "Single request",
            "Reversible": "No - the decision is audited",
        },
        redact=False,
    )
    heading = f"Confirm {choice}"
    return {
        "decision": choice,
        "rows": rows,
        "markdown": section_card_markdown(
            section_card_model(
                title=heading,
                description="Review the decision before submitting it.",
                body_html=key_value_markdown(rows),
            )
        ),
    }


def decision_confirmation_markdown(
    record: Any,
    decision: Any,
    reviewer: Any = None,
    note: Any = None,
) -> str:
    return str(decision_confirmation_view(record, decision, reviewer, note)["markdown"])
