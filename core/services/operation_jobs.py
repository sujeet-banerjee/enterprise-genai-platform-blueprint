"""Bounded async operation/job service for long-running query work (issue #279).

Tracks coarse lifecycle for async query operations and provides a unified view
that can include experiments. State is bounded in-memory and optionally mirrored
to a configured BaseStore (operations:* namespace).
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
TERMINAL_STATUSES = {STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED}
MAX_EVENTS_PER_OPERATION = 50
SORTABLE_OPERATION_FIELDS = {
    "created_at",
    "updated_at",
    "status",
    "kind",
    "owner",
    "id",
}


class OperationQueueFullError(RuntimeError):
    """Raised when the bounded active-operation budget is exhausted."""


def _now() -> float:
    return round(time.time(), 6)


def _coerce_values(value: Optional[str]) -> Optional[set[str]]:
    if not value:
        return None
    values = {item.strip().lower() for item in str(value).split(",") if item.strip()}
    return values or None


def _coerce_statuses(status: Optional[str]) -> Optional[set[str]]:
    return _coerce_values(status)


def _append_event(
    entry: Dict[str, Any],
    status: str,
    stage: str,
    message: str,
    **details: Any,
) -> None:
    timestamp = details.pop("timestamp", _now())
    event: Dict[str, Any] = {
        "timestamp": timestamp,
        "status": status,
        "stage": stage,
        "message": message,
    }
    allowed = {
        "request_id",
        "failure_type",
        "failure_tags",
        "kind",
        "tenant",
        "percent",
    }
    for key, value in details.items():
        if key not in allowed or value in (None, "", [], {}):
            continue
        if key == "failure_tags" and isinstance(value, (list, tuple)):
            event[key] = list(value)
        else:
            event[key] = value
    events = entry.get("events")
    if not isinstance(events, list):
        events = []
    events.append(event)
    entry["events"] = events[-MAX_EVENTS_PER_OPERATION:]


class OperationJobsService:
    """In-process async operation tracker with optional BaseStore backing."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        max_workers: int = 2,
        max_operations: int = 500,
        recent_window_seconds: int = 3600,
        store: Optional[Any] = None,
        store_prefix: str = "operations",
        store_ttl_seconds: Optional[int] = None,
    ):
        self.enabled = bool(enabled)
        self.max_workers = max(1, int(max_workers))
        self.max_operations = max(1, int(max_operations))
        self.recent_window_seconds = max(1, int(recent_window_seconds))
        self.store_ttl_seconds = (
            max(1, int(store_ttl_seconds)) if store_ttl_seconds is not None else None
        )
        self._store = store
        self._store_prefix = str(store_prefix or "operations")
        self._lock = threading.Lock()
        self._entries: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._futures: Dict[str, Any] = {}
        self._executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="operation")

    def shutdown(self, wait: bool = False) -> None:
        self._executor.shutdown(wait=wait, cancel_futures=True)

    def _store_key(self, op_id: str) -> str:
        return f"{self._store_prefix}:{op_id}"

    def _persist(self, entry: Dict[str, Any]) -> None:
        if self._store is None:
            return
        try:
            self._store.set(
                self._store_key(str(entry["id"])),
                dict(entry),
                ttl_seconds=self.store_ttl_seconds,
            )
        except TypeError:
            self._store.set(self._store_key(str(entry["id"])), dict(entry))
        except Exception:
            pass

    def _load_store_entries(self) -> List[Dict[str, Any]]:
        if self._store is None:
            return []
        try:
            items = self._store.list(prefix=f"{self._store_prefix}:", limit=max(self.max_operations, 10000))
        except Exception:
            return []
        return [item for item in items if isinstance(item, dict) and item.get("id")]

    def _evict_locked(self) -> None:
        while len(self._entries) > self.max_operations:
            old_id, _ = self._entries.popitem(last=False)
            if self._store is not None:
                try:
                    self._store.delete(self._store_key(old_id))
                except Exception:
                    pass

    def _active_count_locked(self) -> int:
        entries = list(self._entries.values())
        for stored in self._load_store_entries():
            op_id = str(stored.get("id"))
            if op_id not in self._entries:
                entries.append(stored)
        return sum(
            1
            for entry in entries
            if str(entry.get("status") or "") not in TERMINAL_STATUSES
        )

    def _remember(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        self._entries[entry["id"]] = dict(entry)
        self._entries.move_to_end(entry["id"])
        self._evict_locked()
        self._persist(entry)
        return dict(entry)

    def _get_locked(self, op_id: str) -> Optional[Dict[str, Any]]:
        entry = self._entries.get(op_id)
        if entry is not None:
            return dict(entry)
        if self._store is None:
            return None
        try:
            stored = self._store.get(self._store_key(op_id))
        except Exception:
            stored = None
        if isinstance(stored, dict) and stored.get("id"):
            self._entries[op_id] = dict(stored)
            self._entries.move_to_end(op_id)
            self._evict_locked()
            return dict(stored)
        return None

    def get(self, op_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._get_locked(op_id)

    def update_progress(
        self,
        op_id: str,
        *,
        stage: str,
        percent: int,
        message: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Record deterministic progress for a running operation (issue #317).

        No-op for unknown or terminal operations; never resurrects a cancelled
        or finished operation. The percent is clamped to ``0..100``.
        """
        try:
            bounded = max(0, min(100, int(percent)))
        except (TypeError, ValueError):
            bounded = 0
        label = message or str(stage).replace("_", " ").capitalize()
        with self._lock:
            current = self._get_locked(op_id)
            if current is None or current.get("status") in TERMINAL_STATUSES:
                return None
            current["stage"] = str(stage)
            current["progress"] = {
                "stage": str(stage),
                "percent": bounded,
                "message": label,
            }
            current["updated_at"] = _now()
            _append_event(
                current,
                STATUS_RUNNING,
                str(stage),
                label,
                percent=bounded,
            )
            return self._remember(current)

    def submit_query(
        self,
        *,
        request_id: str,
        kind: str,
        owner: str,
        tenant: Optional[str],
        workspace: Optional[str],
        app: Optional[str],
        payload: Dict[str, Any],
        runner: Callable[[], Dict[str, Any]],
        on_complete: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        now = _now()
        with self._lock:
            if self._active_count_locked() >= self.max_operations:
                raise OperationQueueFullError(
                    f"Operation queue is full (max {self.max_operations})."
                )
        entry = {
            "id": request_id,
            "request_id": request_id,
            "kind": kind,
            "status": STATUS_QUEUED,
            "created_at": now,
            "started_at": None,
            "finished_at": None,
            "updated_at": now,
            "stage": STATUS_QUEUED,
            "progress": {"stage": STATUS_QUEUED, "message": "Queued", "percent": 0},
            "owner": owner,
            "tenant": tenant,
            "workspace": workspace,
            "app": app,
            "requested_fields": sorted(str(key) for key in (payload or {})),
            "result": None,
            "error": None,
            "failure_type": None,
            "failure_tags": [],
            "events": [],
        }
        _append_event(
            entry,
            STATUS_QUEUED,
            "queued",
            "Queued",
            timestamp=now,
            request_id=request_id,
            kind=kind,
            tenant=tenant,
        )
        with self._lock:
            self._remember(entry)

        def _run() -> None:
            with self._lock:
                current = self._get_locked(request_id)
                if current is None or current.get("status") in TERMINAL_STATUSES:
                    return
                current["status"] = STATUS_RUNNING
                current["started_at"] = current.get("started_at") or _now()
                current["updated_at"] = _now()
                current["stage"] = STATUS_RUNNING
                current["progress"] = {"stage": STATUS_RUNNING, "message": "Running", "percent": 0}
                _append_event(current, STATUS_RUNNING, "running", "Running", percent=0)
                self._remember(current)
            try:
                result = runner() or {}
                failure_type = result.get("failure_type")
                status = STATUS_FAILED if result.get("error") or failure_type else STATUS_COMPLETED
                with self._lock:
                    current = self._get_locked(request_id) or dict(entry)
                    progress: Dict[str, Any] = {
                        "stage": status,
                        "message": status.capitalize(),
                    }
                    if status == STATUS_COMPLETED:
                        progress["percent"] = 100
                    current.update(
                        status=status,
                        finished_at=_now(),
                        updated_at=_now(),
                        stage=status,
                        progress=progress,
                        result=result,
                        error=result.get("error"),
                        failure_type=failure_type,
                        failure_tags=list(result.get("failure_tags") or []),
                    )
                    _append_event(
                        current,
                        status,
                        status,
                        status.capitalize(),
                        failure_type=failure_type,
                        failure_tags=result.get("failure_tags"),
                        percent=100 if status == STATUS_COMPLETED else None,
                    )
                    final = self._remember(current)
            except Exception as exc:  # noqa: BLE001
                failure_type = getattr(exc, "failure_type", None) or "unknown_failure"
                failure_tags = list(getattr(exc, "failure_tags", None) or [])
                with self._lock:
                    current = self._get_locked(request_id) or dict(entry)
                    current.update(
                        status=STATUS_FAILED,
                        finished_at=_now(),
                        updated_at=_now(),
                        stage=STATUS_FAILED,
                        progress={"stage": STATUS_FAILED, "message": "Failed"},
                        result=None,
                        error=str(exc),
                        failure_type=failure_type,
                        failure_tags=failure_tags,
                    )
                    _append_event(
                        current,
                        STATUS_FAILED,
                        "failed",
                        "Operation failed",
                        failure_type=failure_type,
                        failure_tags=failure_tags,
                    )
                    final = self._remember(current)
            try:
                if on_complete is not None:
                    try:
                        on_complete(dict(final))
                    except Exception:
                        pass
            finally:
                with self._lock:
                    self._futures.pop(request_id, None)

        future = self._executor.submit(_run)
        with self._lock:
            current = self._entries.get(request_id)
            if current is not None and current.get("status") not in TERMINAL_STATUSES:
                self._futures[request_id] = future
        return dict(entry)

    def _visible(self, entry: Dict[str, Any], *, owner: str, tenant: Optional[str]) -> bool:
        if tenant is not None and entry.get("tenant") not in (None, tenant):
            return False
        return str(entry.get("owner") or "") == str(owner)

    def query_operations(
        self,
        *,
        owner: str,
        tenant: Optional[str],
        status: Optional[str] = None,
        kind: Optional[str] = None,
        mine: bool = True,
        owner_filter: Optional[str] = None,
        tenant_filter: Optional[str] = None,
        created_after: Optional[float] = None,
        sort_by: str = "updated_at",
        order: str = "desc",
        page: int = 1,
        page_size: int = 100,
        recent_window_seconds: Optional[int] = None,
        experiment_entries: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        if sort_by not in SORTABLE_OPERATION_FIELDS:
            raise ValueError(f"Unsupported operation sort field: {sort_by}")
        normalized_order = str(order or "desc").lower()
        if normalized_order not in {"asc", "desc"}:
            raise ValueError(f"Unsupported operation sort order: {order}")
        page = max(1, int(page))
        page_size = max(1, int(page_size))
        statuses = _coerce_statuses(status)
        kinds = _coerce_values(kind)
        created_cutoff = None if created_after is None else float(created_after)
        window = (
            self.recent_window_seconds
            if recent_window_seconds is None
            else max(1, int(recent_window_seconds))
        )
        cutoff = _now() - float(window)
        with self._lock:
            entries = list(self._entries.values())
            for stored in self._load_store_entries():
                sid = str(stored.get("id"))
                if sid not in self._entries:
                    entries.append(stored)

        def _matches(item: Dict[str, Any]) -> bool:
            if mine and not self._visible(item, owner=owner, tenant=tenant):
                return False
            if tenant is not None and item.get("tenant") not in (None, tenant):
                return False
            if tenant_filter is not None and str(item.get("tenant") or "") != str(tenant_filter):
                return False
            if owner_filter is not None and str(item.get("owner") or "") != str(owner_filter):
                return False
            item_status = str(item.get("status") or "")
            if statuses and item_status not in statuses:
                return False
            if kinds and str(item.get("kind") or "").lower() not in kinds:
                return False
            if created_cutoff is not None:
                try:
                    created = float(item.get("created_at") or 0.0)
                except (TypeError, ValueError):
                    created = 0.0
                if created < created_cutoff:
                    return False
            if item_status in TERMINAL_STATUSES:
                try:
                    ts = float(
                        item.get("finished_at")
                        or item.get("updated_at")
                        or item.get("created_at")
                        or 0.0
                    )
                except (TypeError, ValueError):
                    ts = 0.0
                if ts < cutoff:
                    return False
            return True

        items: List[Dict[str, Any]] = []
        for entry in entries:
            item = dict(entry)
            if _matches(item):
                items.append(item)
        for exp in experiment_entries or []:
            if not isinstance(exp, dict):
                continue
            item = self.experiment_as_operation(exp)
            if _matches(item):
                items.append(item)

        dedup: Dict[str, Dict[str, Any]] = {}
        for item in items:
            dedup[str(item.get("id"))] = item
        out = list(dedup.values())
        out.sort(key=lambda x: str(x.get("id") or ""))
        def _primary(item: Dict[str, Any]) -> Any:
            if sort_by in {"created_at", "updated_at"}:
                try:
                    return float(item.get(sort_by) or 0.0)
                except (TypeError, ValueError):
                    return 0.0
            return str(item.get(sort_by) or "").lower()
        out.sort(key=_primary, reverse=(normalized_order == "desc"))
        total = len(out)
        start = (page - 1) * page_size
        return out[start : start + page_size], total

    def list_operations(
        self,
        *,
        owner: str,
        tenant: Optional[str],
        status: Optional[str] = None,
        mine: bool = True,
        recent_window_seconds: Optional[int] = None,
        limit: int = 100,
        experiment_entries: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        items, _total = self.query_operations(
            owner=owner,
            tenant=tenant,
            status=status,
            mine=mine,
            recent_window_seconds=recent_window_seconds,
            page=1,
            page_size=limit,
            experiment_entries=experiment_entries,
        )
        return items

    def cancel(
        self,
        op_id: str,
        *,
        owner: str,
        tenant: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        future = None
        with self._lock:
            entry = self._get_locked(op_id)
            if entry is None or not self._visible(entry, owner=owner, tenant=tenant):
                return None
            if str(entry.get("status") or "") != STATUS_QUEUED:
                return None
            now = _now()
            entry.update(
                status=STATUS_CANCELLED,
                finished_at=now,
                updated_at=now,
                stage=STATUS_CANCELLED,
                progress={"stage": STATUS_CANCELLED, "message": "Cancelled"},
                result=None,
                error=None,
                failure_type=None,
                failure_tags=[],
            )
            _append_event(
                entry,
                STATUS_CANCELLED,
                "cancelled",
                "Cancelled before execution",
            )
            cancelled = self._remember(entry)
            future = self._futures.pop(op_id, None)
        if future is not None:
            try:
                future.cancel()
            except Exception:
                pass
        return cancelled

    def get_events(
        self,
        op_id: str,
        *,
        owner: str,
        tenant: Optional[str],
    ) -> Optional[List[Dict[str, Any]]]:
        with self._lock:
            entry = self._get_locked(op_id)
            if entry is None or not self._visible(entry, owner=owner, tenant=tenant):
                return None
            return self.events_for_entry(entry)

    @staticmethod
    def events_for_entry(entry: Dict[str, Any]) -> List[Dict[str, Any]]:
        existing = entry.get("events")
        if isinstance(existing, list) and existing:
            return [dict(event) for event in existing if isinstance(event, dict)][
                -MAX_EVENTS_PER_OPERATION:
            ]
        status = str(entry.get("status") or STATUS_QUEUED)
        created = entry.get("created_at")
        events: List[Dict[str, Any]] = []
        if created is not None:
            events.append(
                {"timestamp": created, "status": STATUS_QUEUED, "stage": "queued", "message": "Queued"}
            )
        if status in {STATUS_RUNNING, *TERMINAL_STATUSES}:
            events.append(
                {
                    "timestamp": entry.get("started_at") or created,
                    "status": STATUS_RUNNING,
                    "stage": "running",
                    "message": "Running",
                }
            )
        if status in TERMINAL_STATUSES:
            terminal: Dict[str, Any] = {
                "timestamp": entry.get("finished_at")
                or entry.get("updated_at")
                or created,
                "status": status,
                "stage": status,
                "message": status.capitalize(),
            }
            if entry.get("failure_type"):
                terminal["failure_type"] = entry.get("failure_type")
            tags = entry.get("failure_tags")
            if isinstance(tags, (list, tuple)) and tags:
                terminal["failure_tags"] = list(tags)
            events.append(terminal)
        return events[-MAX_EVENTS_PER_OPERATION:]

    @staticmethod
    def experiment_as_operation(exp: Dict[str, Any]) -> Dict[str, Any]:
        status = str(exp.get("status") or STATUS_RUNNING)
        return {
            "id": str(exp.get("id")),
            "request_id": str(exp.get("id")),
            "kind": "experiment",
            "status": status,
            "created_at": exp.get("created_at"),
            "started_at": exp.get("created_at"),
            "finished_at": exp.get("finished_at"),
            "updated_at": exp.get("finished_at") or exp.get("created_at"),
            "stage": status,
            "progress": {"stage": status, "message": status.capitalize()},
            "owner": exp.get("owner"),
            "tenant": exp.get("tenant"),
            "workspace": exp.get("workspace"),
            "app": exp.get("app"),
            "result": exp.get("result"),
            "error": exp.get("error"),
            "failure_type": exp.get("failure_type"),
            "failure_tags": list(exp.get("failure_tags") or []),
        }
