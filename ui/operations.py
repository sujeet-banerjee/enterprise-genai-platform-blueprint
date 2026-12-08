"""Pure view models for the async operations console (issue #280).

This module is Streamlit-free and backend-free so the operations contract can be
unit-tested without a browser. The console still reaches the backend only
through :mod:`ui.client`.
"""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Optional, Tuple
from uuid import uuid4

ACTIVE_OPERATION_STATUSES = ("queued", "running")
TERMINAL_OPERATION_STATUSES = ("completed", "failed", "cancelled")
KNOWN_OPERATION_STATUSES = ACTIVE_OPERATION_STATUSES + TERMINAL_OPERATION_STATUSES

STATUS_TONES = {
    "queued": "neutral",
    "running": "info",
    "completed": "success",
    "failed": "danger",
    "cancelled": "warning",
}

OPERATION_STATUS_OPTIONS = ("all",) + KNOWN_OPERATION_STATUSES
OPERATION_KIND_OPTIONS = ("all", "query", "experiment")
OPERATION_SORT_OPTIONS: Dict[str, Tuple[str, str]] = {
    "Recently updated": ("updated_at", "desc"),
    "Newest": ("created_at", "desc"),
    "Oldest": ("created_at", "asc"),
    "Status": ("status", "asc"),
}
OPERATION_PAGE_SIZES = (10, 25, 50)
DEFAULT_OPERATION_PAGE_SIZE = 25
EVENT_FIELDS = (
    "timestamp",
    "status",
    "stage",
    "message",
    "failure_type",
    "failure_tags",
    "request_id",
    "kind",
    "tenant",
)


def ensure_client_session(state: MutableMapping[str, Any]) -> str:
    """Return a stable anonymous possession token for owner-scoped operations."""
    value = str(state.get("client_session") or "").strip()
    if not value:
        value = f"ui-{uuid4().hex}"
        state["client_session"] = value
    return value


def normalize_operation(operation: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Return a display-safe operation record with stable defaults."""
    source = dict(operation or {})
    status = str(source.get("status") or "queued").strip().lower() or "queued"
    raw_progress = source.get("progress")
    progress: Mapping[str, Any] = raw_progress if isinstance(raw_progress, dict) else {}
    raw_percent = progress.get("percent")
    try:
        percent: Optional[int] = (
            max(0, min(100, int(raw_percent))) if raw_percent is not None else None
        )
    except (TypeError, ValueError):
        percent = None
    return {
        "id": str(source.get("id") or source.get("request_id") or ""),
        "request_id": str(source.get("request_id") or source.get("id") or ""),
        "kind": str(source.get("kind") or "query"),
        "status": status,
        "stage": str(source.get("stage") or progress.get("stage") or status),
        "message": str(progress.get("message") or status.capitalize()),
        "percent": percent,
        "created_at": source.get("created_at"),
        "started_at": source.get("started_at"),
        "finished_at": source.get("finished_at"),
        "updated_at": source.get("updated_at") or source.get("created_at"),
        "tenant": str(source.get("tenant") or ""),
        "workspace": str(source.get("workspace") or ""),
        "app": str(source.get("app") or ""),
        "result": source.get("result") if isinstance(source.get("result"), dict) else None,
        "error": str(source.get("error") or ""),
        "failure_type": str(source.get("failure_type") or ""),
        "failure_tags": [str(tag) for tag in (source.get("failure_tags") or [])],
    }


def is_active_operation(operation: Optional[Mapping[str, Any]]) -> bool:
    return normalize_operation(operation)["status"] in ACTIVE_OPERATION_STATUSES


def is_terminal_operation(operation: Optional[Mapping[str, Any]]) -> bool:
    return normalize_operation(operation)["status"] in TERMINAL_OPERATION_STATUSES


def operation_result(operation: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Return a detached result payload for terminal operations."""
    normalized = normalize_operation(operation)
    result = dict(normalized["result"] or {})
    if not result:
        return {}
    if not result.get("request_id"):
        result["request_id"] = normalized["request_id"]
    return result


def operation_failure(operation: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Return the governed failure envelope represented by an operation."""
    normalized = normalize_operation(operation)
    return {
        "request_id": normalized["request_id"],
        "error": normalized["error"],
        "failure_type": normalized["failure_type"],
        "failure_tags": normalized["failure_tags"],
    }


def rebuild_run_result(operation: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Normalize the redacted rebuild-and-run result for display (#317)."""
    item = normalize_operation(operation)
    result = operation_result(item)
    components = result.get("components")
    overrides = result.get("applied_overrides")
    safe_components = {
        str(key): str(value)
        for key, value in (components if isinstance(components, Mapping) else {}).items()
        if value not in (None, "")
    }
    safe_overrides = {
        str(key): str(value)
        for key, value in (overrides if isinstance(overrides, Mapping) else {}).items()
        if value not in (None, "")
    }
    return {
        "request_id": item["request_id"],
        "status": item["status"],
        "stage": item["stage"],
        "percent": item["percent"],
        "config_revision": result.get("config_revision"),
        "components": safe_components,
        "applied_overrides": safe_overrides,
        "governance_overrides_applied": bool(
            result.get("governance_overrides_applied")
        ),
        "query_status": result.get("query_status"),
        "has_query_result": bool(result.get("query")),
        "error": str(result.get("error") or item["error"] or "")[:300],
        "failure_type": str(result.get("failure_type") or item["failure_type"] or "")[
            :120
        ],
    }


def rebuild_run_result_rows(
    operation: Optional[Mapping[str, Any]],
) -> List[Dict[str, str]]:
    """Return compact key/value rows for the rebuild-and-run result card."""
    summary = rebuild_run_result(operation)
    rows = [
        {"field": "Config revision", "value": summary["config_revision"] or "-"},
        {
            "field": "Governance overrides",
            "value": "applied" if summary["governance_overrides_applied"] else "-",
        },
        {"field": "Query status", "value": summary["query_status"] or "-"},
    ]
    for key, value in summary["components"].items():
        rows.append({"field": f"Component - {key}", "value": value})
    for key, value in summary["applied_overrides"].items():
        rows.append({"field": f"Override - {key}", "value": value})
    if summary["failure_type"] or summary["error"]:
        rows.append(
            {
                "field": "Failure",
                "value": summary["failure_type"] or summary["error"],
            }
        )
    return rows


def rebuild_run_result_table_markdown(
    operation: Optional[Mapping[str, Any]],
) -> str:
    """Render the rebuild-and-run result rows with escaped HTML."""
    rows = rebuild_run_result_rows(operation)
    if not rows:
        return '<p class="genai-muted">No rebuild result recorded yet.</p>'
    body = "".join(
        "<tr>"
        f"<th>{escape(str(row['field']), quote=True)}</th>"
        f"<td>{escape(str(row['value']), quote=True)}</td>"
        "</tr>"
        for row in rows
    )
    return (
        '<div class="genai-table-scroll">'
        f'<table class="genai-table">{body}</table>'
        "</div>"
    )


def format_operation_time(value: Any) -> str:
    """Format an epoch timestamp without relying on the caller's locale."""
    try:
        moment = datetime.fromtimestamp(float(value), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return "-"
    return moment.strftime("%Y-%m-%d %H:%M:%S UTC")


def operation_badge(operation: Optional[Mapping[str, Any]]) -> str:
    """Render a semantic status badge with escaped text."""
    normalized = normalize_operation(operation)
    tone = STATUS_TONES.get(normalized["status"], "neutral")
    return (
        f'<span class="genai-status genai-status--{escape(tone, quote=True)}">'
        f"{escape(normalized['status'], quote=True)}</span>"
    )


def operation_rows(operations: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Build compact rows for the operations panel."""
    rows: List[Dict[str, Any]] = []
    for item in (normalize_operation(op) for op in operations or []):
        if not item["id"]:
            continue
        rows.append(
            {
                "id": item["id"],
                "request_id": item["request_id"] or item["id"],
                "kind": item["kind"],
                "status": item["status"],
                "stage": item["stage"] or "-",
                "message": item["message"] or "-",
                "tenant": item["tenant"] or "-",
                "owner": "this session",
                "created": format_operation_time(item["created_at"]),
                "updated": format_operation_time(item["updated_at"]),
            }
        )
    return rows


def operations_summary(operations: Iterable[Mapping[str, Any]]) -> Dict[str, int]:
    """Count in-progress, recent and experiment operations."""
    items = [normalize_operation(op) for op in operations or []]
    return {
        "total": len(items),
        "active": sum(1 for item in items if item["status"] in ACTIVE_OPERATION_STATUSES),
        "completed": sum(1 for item in items if item["status"] == "completed"),
        "failed": sum(1 for item in items if item["status"] == "failed"),
        "experiments": sum(1 for item in items if item["kind"] == "experiment"),
    }


def operations_table_markdown(operations: Iterable[Mapping[str, Any]]) -> str:
    """Render an escaped HTML table of owner-scoped operations."""
    rows = operation_rows(operations)
    if not rows:
        return '<p class="genai-muted">No operations in the recent window.</p>'
    header = (
        "<tr><th>Request ID</th><th>Kind</th><th>Status</th><th>Stage</th>"
        "<th>Tenant</th><th>Updated</th></tr>"
    )
    body = "".join(
        "<tr>"
        f"<td>{escape(str(row['request_id']), quote=True)}</td>"
        f"<td>{escape(str(row['kind']), quote=True)}</td>"
        f"<td>{operation_badge(row)}</td>"
        f"<td>{escape(str(row['stage']), quote=True)}</td>"
        f"<td>{escape(str(row['tenant']), quote=True)}</td>"
        f"<td>{escape(str(row['updated']), quote=True)}</td>"
        "</tr>"
        for row in rows
    )
    return (
        '<div class="genai-table-scroll">'
        f'<table class="genai-table"><thead>{header}</thead><tbody>{body}</tbody></table>'
        "</div>"
    )


def pending_operation_markdown(operation: Optional[Mapping[str, Any]]) -> str:
    """Render the immediate request id and coarse progress after submit."""
    item = normalize_operation(operation)
    request_id = escape(item["request_id"] or item["id"] or "-", quote=True)
    return (
        '<div class="genai-card genai-card--pending">'
        f'<div class="genai-card__title">Operation submitted: <code>{request_id}</code></div>'
        f'<div class="genai-card__meta">{operation_badge(item)} '
        f"stage: {escape(item['stage'], quote=True)}</div>"
        "</div>"
    )
def operation_list_params(
    status: Any = "all",
    kind: Any = "all",
    sort_by: Any = "Recently updated",
    page: Any = 1,
    page_size: Any = DEFAULT_OPERATION_PAGE_SIZE,
    created_after: Optional[float] = None,
) -> Dict[str, Any]:
    """Build allowlisted server-side list params; never request cross-owner rows."""
    selected_status = str(status or "all").strip().lower()
    params: Dict[str, Any] = {"mine": True}
    if selected_status in KNOWN_OPERATION_STATUSES:
        params["status"] = selected_status
    selected_kind = str(kind or "all").strip().lower()
    if selected_kind in ("query", "experiment"):
        params["kind"] = selected_kind
    sort_by_name, order = OPERATION_SORT_OPTIONS.get(
        str(sort_by or ""), OPERATION_SORT_OPTIONS["Recently updated"]
    )
    params["sort_by"] = sort_by_name
    params["order"] = order
    try:
        params["page"] = max(1, int(page))
    except (TypeError, ValueError):
        params["page"] = 1
    try:
        params["page_size"] = max(1, min(100, int(page_size)))
    except (TypeError, ValueError):
        params["page_size"] = DEFAULT_OPERATION_PAGE_SIZE
    if created_after is not None:
        params["created_after"] = created_after
    return params


def operation_page_model(
    data: Optional[Mapping[str, Any]],
    page_hint: Any = 1,
    page_size_hint: Any = DEFAULT_OPERATION_PAGE_SIZE,
) -> Dict[str, Any]:
    """Normalize the list envelope for pagination without trusting client input."""
    source = dict(data or {})
    raw = source.get("operations") or []
    operations = [item for item in raw if isinstance(item, Mapping)]
    try:
        page = max(1, int(source.get("page") or page_hint))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = max(1, int(source.get("page_size") or page_size_hint))
    except (TypeError, ValueError):
        page_size = DEFAULT_OPERATION_PAGE_SIZE
    try:
        count = max(0, int(source.get("count") or len(operations)))
    except (TypeError, ValueError):
        count = len(operations)
    total = source.get("total")
    try:
        normalized_total: Optional[int] = max(0, int(total)) if total is not None else None
    except (TypeError, ValueError):
        normalized_total = None
    return {
        "operations": operations,
        "count": count,
        "total": normalized_total,
        "page": page,
        "page_size": page_size,
        "has_more": bool(source.get("has_more")),
    }


def normalize_operation_event(event: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Allowlist bounded redacted lifecycle fields; drop raw payloads entirely."""
    source = dict(event or {})
    out: Dict[str, Any] = {}
    for field in EVENT_FIELDS:
        value = source.get(field)
        if field == "timestamp":
            out[field] = format_operation_time(value)
        elif field == "failure_tags":
            out[field] = [str(tag) for tag in (value or [])][:10]
        else:
            out[field] = str(value or "")[:300]
    return out


def operation_timeline_rows(events: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Return escaped chronological event rows for the selected operation."""
    return [normalize_operation_event(event) for event in events or [] if isinstance(event, Mapping)]


def operation_timeline_markdown(events: Iterable[Mapping[str, Any]]) -> str:
    """Render a redacted lifecycle timeline with semantic status badges."""
    rows = operation_timeline_rows(events)
    if not rows:
        return '<p class="genai-muted">No lifecycle events recorded yet.</p>'
    items = "".join(
        "<li>"
        f'<span class="genai-progress-text">{escape(row["timestamp"], quote=True)}</span> '
        f'<span class="genai-status genai-status--{escape(STATUS_TONES.get(row["status"], "neutral"), quote=True)}">'
        f'{escape(row["status"], quote=True)}</span> '
        f'<span class="genai-progress-detail">{escape(row["stage"], quote=True)}</span> '
        f'<span class="genai-progress-detail">{escape(row["message"], quote=True)}</span>'
        "</li>"
        for row in rows
    )
    return f'<ul class="genai-operation-timeline">{items}</ul>'


def operation_can_cancel(operation: Optional[Mapping[str, Any]]) -> bool:
    """Only queued query/rebuild operations may be cancelled through the API."""
    item = normalize_operation(operation)
    return item["kind"] in ("query", "rebuild_and_run") and item["status"] == "queued"


def operation_cancel_confirmation(operation: Optional[Mapping[str, Any]]) -> str:
    """Name the consequence before a destructive cancel action."""
    item = normalize_operation(operation)
    if not operation_can_cancel(item):
        return "Only queued query or rebuild operations can be cancelled."
    return (
        f"Cancel queued operation {item['request_id'] or item['id']}? "
        "It will not run; this cannot be undone."
    )


def operation_progress_markdown(operation: Optional[Mapping[str, Any]]) -> str:
    """Render coarse progress for a selected operation without inventing a percent."""
    item = normalize_operation(operation)
    request_id = escape(item["request_id"] or item["id"] or "-", quote=True)
    return (
        '<div class="genai-progress-note" role="status">'
        f"<span>{operation_badge(item)}</span>"
        f'<span class="genai-progress-text">{request_id}</span>'
        f'<span class="genai-progress-detail">{escape(item["stage"], quote=True)}</span>'
        f'<span class="genai-progress-detail">{escape(item["message"], quote=True)}</span>'
        "</div>"
    )
