"""Pure view models for server-backed dataset evaluation runs (#318, #399).

The console consumes the owner-scoped ``/v1/eval/datasets`` catalog and run
lifecycle over HTTP. These helpers normalize catalog entries and run status
payloads into detached, display-safe rows without importing backend modules.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

ACTIVE_STATUSES = frozenset({"queued", "running", "cancelling"})
TERMINAL_STATUSES = frozenset({"completed", "cancelled", "failed"})
RETRYABLE_STATUSES = TERMINAL_STATUSES


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _percent(value: Any) -> int:
    try:
        return max(0, min(100, int(value)))
    except (TypeError, ValueError):
        return 0


def _scalar(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool)) or value is None


def dataset_catalog_rows(catalog: Any) -> List[Dict[str, Any]]:
    """Compact catalog rows for the configured dataset table."""
    data = catalog if isinstance(catalog, Mapping) else {}
    rows: List[Dict[str, Any]] = []
    for item in data.get("datasets") or []:
        if not isinstance(item, Mapping):
            continue
        dataset_id = str(item.get("id") or item.get("name") or "")
        if not dataset_id:
            continue
        rows.append(
            {
                "dataset": dataset_id,
                "name": str(item.get("name") or dataset_id),
                "kind": str(item.get("kind") or "-"),
                "domain": str(item.get("domain") or "-"),
                "cases": _int(item.get("num_cases")),
                "docs": _int(item.get("num_docs")),
                "available": "yes" if item.get("available", True) else "no",
            }
        )
    return rows


def dataset_choices(catalog: Any) -> List[Dict[str, Any]]:
    """Selectable dataset entries with human-readable labels."""
    data = catalog if isinstance(catalog, Mapping) else {}
    default_id = str(data.get("default_dataset") or "")
    choices: List[Dict[str, Any]] = []
    for item in data.get("datasets") or []:
        if not isinstance(item, Mapping):
            continue
        dataset_id = str(item.get("id") or item.get("name") or "")
        if not dataset_id:
            continue
        available = bool(item.get("available", True))
        label = (
            f"{item.get('name') or dataset_id} - {_int(item.get('num_cases'))} cases"
            f" ({dataset_id})"
        )
        if not available:
            label += " - unavailable"
        choices.append(
            {
                "id": dataset_id,
                "label": label,
                "available": available,
                "num_cases": _int(item.get("num_cases")),
                "num_docs": _int(item.get("num_docs")),
                "default": dataset_id == default_id,
            }
        )
    return choices


def server_case_rows(status: Any) -> List[Dict[str, Any]]:
    """Case/metric rows from server results; raw query text is never included."""
    data = status if isinstance(status, Mapping) else {}
    rows: List[Dict[str, Any]] = []
    for item in data.get("case_results") or []:
        if not isinstance(item, Mapping):
            continue
        index = _int(item.get("case_index"), len(rows))
        result_status = str(item.get("status") or "completed").lower()
        metrics = item.get("metrics")
        row: Dict[str, Any] = {
            "case": index + 1,
            "status": "ok" if result_status == "completed" else "error",
        }
        if isinstance(metrics, Mapping):
            for key, value in metrics.items():
                if _scalar(value):
                    row[str(key)] = value
        row["docs"] = _int(item.get("num_retrieved_docs"))
        row["cost_usd"] = float(item.get("cost_usd") or 0.0)
        row["latency_ms"] = float(item.get("latency_ms") or 0.0)
        if item.get("failure_type"):
            row["failure_type"] = str(item.get("failure_type"))[:120]
        if item.get("error"):
            row["error"] = str(item.get("error"))[:300]
        rows.append(row)
    return rows


def server_event_rows(status: Any) -> List[Dict[str, Any]]:
    """Allowlisted lifecycle events; raw worker payloads are dropped."""
    data = status if isinstance(status, Mapping) else {}
    rows: List[Dict[str, Any]] = []
    for item in data.get("events") or []:
        if not isinstance(item, Mapping):
            continue
        rows.append(
            {
                "timestamp": item.get("timestamp"),
                "status": str(item.get("status") or "")[:80],
                "stage": str(item.get("stage") or "")[:80],
                "message": str(item.get("message") or "")[:300],
                "percent": _percent(item.get("percent"))
                if item.get("percent") is not None
                else None,
            }
        )
    return rows


def server_run_snapshot(status: Any) -> Dict[str, Any]:
    """Normalize one server run into the shared background-job snapshot shape."""
    data = status if isinstance(status, Mapping) else {}
    progress = data.get("progress")
    progress_data = progress if isinstance(progress, Mapping) else {}
    total = _int(data.get("total_cases"))
    done = _int(data.get("completed_cases"))
    failed = _int(data.get("failed_cases"))
    succeeded = max(0, done - failed)
    run_status = str(data.get("status") or "queued").strip().lower() or "queued"
    percent = _percent(progress_data.get("percent"))
    aggregates = data.get("aggregates")
    rows = server_case_rows(data)
    return {
        "job_id": str(data.get("job_id") or ""),
        "label": str(data.get("dataset_id") or "dataset"),
        "dataset_id": str(data.get("dataset_id") or ""),
        "source": "Server",
        "status": run_status,
        "stage": str(data.get("stage") or progress_data.get("stage") or "-"),
        "message": str(progress_data.get("message") or ""),
        "cancel_requested": bool(data.get("cancel_requested")),
        "total": total,
        "done": done,
        "succeeded": succeeded,
        "failed": failed,
        "remaining": max(0, total - done),
        "progress": percent / 100.0,
        "percent": percent,
        "created_at": data.get("created_at"),
        "started_at": data.get("started_at"),
        "finished_at": data.get("finished_at"),
        "updated_at": data.get("updated_at"),
        "tenant": data.get("tenant"),
        "error": str(data.get("error") or "")[:300],
        "failure_type": str(data.get("failure_type") or "")[:120],
        "retry_of": data.get("retry_of"),
        "resume_of": data.get("resume_of"),
        "can_cancel": run_status in ACTIVE_STATUSES,
        "can_retry": run_status in RETRYABLE_STATUSES,
        "can_resume": run_status in ("cancelled", "failed")
        and 0 < done < total,
        "rows": rows,
        "events": server_event_rows(data),
        "aggregates": dict(aggregates) if isinstance(aggregates, Mapping) else {},
    }


def server_aggregate_rows(snapshot: Any) -> List[Dict[str, Any]]:
    """Flatten server aggregate metrics into compact key/value rows."""
    data = snapshot if isinstance(snapshot, Mapping) else {}
    aggregates = data.get("aggregates")
    source = aggregates if isinstance(aggregates, Mapping) else {}
    rows: List[Dict[str, Any]] = []
    metrics = source.get("metrics")
    if isinstance(metrics, Mapping):
        for key, value in metrics.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                rows.append({"metric": str(key), "value": round(float(value), 6)})
    for key, label in (
        ("total_cost_usd", "Total cost (USD)"),
        ("total_latency_ms", "Total latency (ms)"),
    ):
        value = source.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            rows.append({"metric": label, "value": round(float(value), 6)})
    return rows


def server_history_snapshots(
    snapshots: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Detached newest-first snapshots suitable for the shared history table."""
    return [dict(snapshot) for snapshot in snapshots if isinstance(snapshot, Mapping)]
