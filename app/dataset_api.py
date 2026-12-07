"""Evaluation dataset catalog and server-backed run jobs (issue #318).

The console used to execute datasets client-side, which meant no progress across
reloads, no cancel/retry/resume and no tenant/owner scoping. This module adds a
small, bounded server-side job lifecycle:

* ``GET /v1/eval/datasets`` lists datasets declared in ``config/eval_datasets.yaml``
  with metadata only.
* ``POST /v1/eval/datasets/{dataset_id}:run`` starts a job.
* ``GET /v1/eval/datasets/runs/{job_id}`` reports deterministic progress and
  redacted per-case metrics.
* ``...:cancel``, ``...:retry`` and ``...:resume`` operate on terminal jobs.

Per-case runs reuse :class:`~core.services.experiment_runner.ExperimentRunner`
and :class:`app.evaluation_api.EvaluationService`. No raw query, document or
reference text is stored in job state; only case indexes, metric values and
counts leave the process.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.operations_api import operation_owner
from app.schemas import (
    DatasetRunCaseResult,
    DatasetRunEvent,
    DatasetRunProgress,
    DatasetRunStatusResponse,
    DatasetRunSubmitRequest,
    DatasetRunSubmitResponse,
    EvalDatasetsResponse,
)
from core.evaluation.eval_datasets import (
    EvalCase,
    EvalDataset,
    EvalDatasetValidationError,
    load_eval_dataset,
)
from core.evaluation.metrics import Metrics
from core.services.failure_classifier import FailureClassifier, FailureType
from core.services.operation_jobs import (
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    TERMINAL_STATUSES,
)

MAX_EVENTS = 50


def _now() -> float:
    return round(time.time(), 6)


def _append_event(
    entry: Dict[str, Any],
    status: str,
    stage: str,
    message: str,
    percent: Optional[int] = None,
) -> None:
    event: Dict[str, Any] = {
        "timestamp": _now(),
        "status": status,
        "stage": stage,
        "message": message,
    }
    if percent is not None:
        event["percent"] = max(0, min(100, int(percent)))
    events = entry.get("events")
    if not isinstance(events, list):
        events = []
    events.append(event)
    entry["events"] = events[-MAX_EVENTS:]


def _load_yaml(path: Optional[Path]) -> Dict[str, Any]:
    if path is None or not Path(path).exists():
        return {}
    with open(path, "r", encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle) or {}
    if isinstance(loaded, dict) and isinstance(loaded.get("eval_datasets"), dict):
        return dict(loaded["eval_datasets"])
    return loaded if isinstance(loaded, dict) else {}


def _round_metrics(metrics: Dict[str, Any]) -> Dict[str, Any]:
    rounded: Dict[str, Any] = {}
    for key, value in metrics.items():
        if isinstance(value, bool):
            rounded[str(key)] = value
        elif isinstance(value, (int, float)):
            rounded[str(key)] = round(float(value), 6)
        elif isinstance(value, str):
            rounded[str(key)] = value
    return rounded


def _docs_with_ids(docs: List[Any]) -> List[Any]:
    """Ensure corpus docs carry a stable ``doc_id`` for IR metrics."""
    normalized: List[Any] = []
    for index, doc in enumerate(docs):
        if isinstance(doc, dict):
            metadata = doc.get("metadata")
            metadata = dict(metadata) if isinstance(metadata, dict) else {}
            metadata.setdefault("doc_id", index)
            normalized.append({**doc, "metadata": metadata})
        else:
            normalized.append(doc)
    return normalized


def _retrieved_ids(entries: List[Any]) -> List[Any]:
    """Extract ``doc_id`` metadata from scored dicts or Document objects."""
    ids: List[Any] = []
    for entry in entries or []:
        if isinstance(entry, dict):
            metadata = entry.get("metadata")
            if isinstance(metadata, dict) and "doc_id" in metadata:
                ids.append(metadata["doc_id"])
            continue
        metadata = getattr(entry, "metadata", None)
        if isinstance(metadata, dict) and "doc_id" in metadata:
            ids.append(metadata["doc_id"])
    return ids


def _case_metrics(run: Dict[str, Any], case: EvalCase) -> Dict[str, Any]:
    metrics: Dict[str, Any] = dict(run.get("metrics") or {})
    retrieved = run.get("retrieved_docs_with_scores") or run.get("retrieved_documents") or []
    if case.relevant_doc_ids:
        retrieved_ids = _retrieved_ids(retrieved)
        metrics.update(
            {
                "context_precision": Metrics.context_precision_at_ids(
                    case.relevant_doc_ids, retrieved_ids
                ),
                "context_recall": Metrics.context_recall_at_ids(
                    case.relevant_doc_ids, retrieved_ids
                ),
                "mrr": Metrics.mrr_at_ids(case.relevant_doc_ids, retrieved_ids),
                "ndcg": Metrics.ndcg_at_ids(case.relevant_doc_ids, retrieved_ids),
            }
        )
    return metrics


class EvalDatasetServiceError(RuntimeError):
    """Base class for dataset catalog/run failures mapped to API envelopes."""

    status_code = 400
    failure_type = FailureType.EVALUATION_FAILURE.value
    failure_tags: List[str] = []

    def __init__(self, message: str, *, failure_tags: Optional[List[str]] = None):
        super().__init__(message)
        if failure_tags is not None:
            self.failure_tags = list(failure_tags)


class EvalDatasetsDisabled(EvalDatasetServiceError):
    status_code = 400
    failure_tags = ["eval_datasets_disabled"]


class DatasetRunsDisabled(EvalDatasetServiceError):
    status_code = 400
    failure_tags = ["dataset_runs_disabled"]


class DatasetNotFound(EvalDatasetServiceError):
    status_code = 404
    failure_tags = ["dataset_not_found"]


class DatasetRunTooLarge(EvalDatasetServiceError):
    status_code = 400
    failure_tags = ["dataset_run_too_large"]


class DatasetRunQueueFull(EvalDatasetServiceError):
    status_code = 429
    failure_type = FailureType.RATE_LIMITED.value
    failure_tags = ["dataset_run_queue_full"]


class DatasetRunNotFound(EvalDatasetServiceError):
    status_code = 404
    failure_tags = ["dataset_run_not_found"]


class DatasetRunNotTerminal(EvalDatasetServiceError):
    status_code = 409
    failure_type = FailureType.INVALID_REQUEST.value
    failure_tags = ["dataset_run_not_terminal"]


class DatasetRunNotResumable(EvalDatasetServiceError):
    status_code = 400
    failure_type = FailureType.INVALID_REQUEST.value
    failure_tags = ["dataset_run_not_resumable"]


class DatasetRunTimeout(EvalDatasetServiceError):
    status_code = 500


class _DatasetRunStore:
    """Bounded in-memory job store with optional BaseStore mirroring."""

    def __init__(
        self,
        *,
        max_entries: int = 100,
        store: Optional[Any] = None,
        prefix: str = "dataset_runs",
        ttl_seconds: Optional[int] = None,
    ):
        self.max_entries = max(1, int(max_entries))
        self._store = store
        self._prefix = prefix
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._entries: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()

    def _key(self, job_id: str) -> str:
        return f"{self._prefix}:{job_id}"

    def _persist(self, entry: Dict[str, Any]) -> None:
        if self._store is None:
            return
        payload = dict(entry)
        try:
            if self._ttl is not None:
                self._store.set(self._key(str(entry["id"])), payload, ttl_seconds=self._ttl)
            else:
                self._store.set(self._key(str(entry["id"])), payload)
        except TypeError:
            try:
                self._store.set(self._key(str(entry["id"])), payload)
            except Exception:
                pass
        except Exception:
            pass

    def _evict_locked(self) -> None:
        while len(self._entries) > self.max_entries:
            old_id, _ = self._entries.popitem(last=False)
            if self._store is not None:
                try:
                    self._store.delete(self._key(old_id))
                except Exception:
                    pass

    def create(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._entries[entry["id"]] = dict(entry)
            self._entries.move_to_end(entry["id"])
            self._evict_locked()
            self._persist(entry)
            return dict(entry)

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is not None:
                return dict(entry)
            if self._store is None:
                return None
            try:
                stored = self._store.get(self._key(job_id))
            except Exception:
                stored = None
            if isinstance(stored, dict) and stored.get("id"):
                self._entries[job_id] = dict(stored)
                self._entries.move_to_end(job_id)
                self._evict_locked()
                return dict(stored)
            return None

    def update(self, job_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                if self._store is not None:
                    try:
                        entry = self._store.get(self._key(job_id))
                    except Exception:
                        entry = None
                if not isinstance(entry, dict) or not entry.get("id"):
                    return None
                entry = dict(entry)
                self._entries[job_id] = entry
            entry.update(fields)
            entry["updated_at"] = _now()
            self._entries.move_to_end(job_id)
            self._evict_locked()
            self._persist(entry)
            return dict(entry)

    def request_cancel(self, job_id: str) -> Tuple[Optional[Dict[str, Any]], bool]:
        """Flag a job for cancellation.

        Returns ``(entry, cancelled_now)``. Queued jobs are cancelled
        immediately; running jobs are flagged and cancelled by the worker
        between cases.
        """
        with self._lock:
            entry = self._entries.get(job_id)
            if entry is None:
                if self._store is None:
                    return None, False
                try:
                    entry = self._store.get(self._key(job_id))
                except Exception:
                    entry = None
                if not isinstance(entry, dict) or not entry.get("id"):
                    return None, False
                entry = dict(entry)
                self._entries[job_id] = entry
            if entry.get("status") in TERMINAL_STATUSES:
                return dict(entry), False
            entry["cancel_requested"] = True
            cancelled_now = entry.get("status") == STATUS_QUEUED
            if cancelled_now:
                entry["status"] = STATUS_CANCELLED
                entry["stage"] = STATUS_CANCELLED
                entry["finished_at"] = _now()
                entry["progress"] = {
                    "stage": STATUS_CANCELLED,
                    "percent": entry.get("progress", {}).get("percent", 0),
                    "message": "Cancelled",
                }
                _append_event(
                    entry,
                    STATUS_CANCELLED,
                    STATUS_CANCELLED,
                    "Cancelled before start",
                    percent=entry["progress"].get("percent", 0),
                )
            entry["updated_at"] = _now()
            self._entries.move_to_end(job_id)
            self._persist(entry)
            return dict(entry), cancelled_now

    def active_count(self) -> int:
        with self._lock:
            return sum(
                1
                for entry in self._entries.values()
                if entry.get("status") not in TERMINAL_STATUSES
            )


class EvalDatasetService:
    """Catalog + bounded run-job service for configured eval datasets."""

    def __init__(
        self,
        config_path: Optional[Path],
        *,
        evaluation_service: Optional[Any] = None,
        store: Optional[Any] = None,
        tenancy_enabled: bool = False,
    ):
        self.config_path = Path(config_path) if config_path else None
        self.config = _load_yaml(self.config_path)
        self.evaluation_service = evaluation_service
        self.tenancy_enabled = bool(tenancy_enabled)
        self.enabled = bool(self.config.get("enabled", False))
        self.default_dataset = self.config.get("default_dataset")
        runs = self.config.get("runs") or {}
        if not isinstance(runs, dict):
            runs = {}
        self.runs_enabled = bool(runs.get("enabled", True))
        self.max_workers = max(1, int(runs.get("max_workers", 1)))
        self.max_jobs = max(1, int(runs.get("max_jobs", 100)))
        self.max_cases = max(1, int(runs.get("max_cases", 500)))
        self.max_case_results = max(1, int(runs.get("max_case_results", 200)))
        self.timeout_seconds = max(1, int(runs.get("timeout_seconds", 300)))
        ttl_raw = runs.get("store_ttl_seconds")
        ttl = int(ttl_raw) if ttl_raw is not None else None
        self.store = _DatasetRunStore(
            max_entries=self.max_jobs,
            store=store,
            ttl_seconds=ttl,
        )
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_workers, thread_name_prefix="dataset-run"
        )
        self._futures: Dict[str, Any] = {}
        self._lock = threading.Lock()

    def shutdown(self, wait: bool = False) -> None:
        self._executor.shutdown(wait=wait, cancel_futures=True)

    # -- catalog ----------------------------------------------------------

    def _declared(self) -> Dict[str, Any]:
        datasets = self.config.get("datasets") or {}
        return datasets if isinstance(datasets, dict) else {}

    def _spec(self, dataset_id: str) -> Dict[str, Any]:
        declared = self._declared()
        if dataset_id not in declared:
            raise DatasetNotFound(f"Unknown eval dataset '{dataset_id}'.")
        spec = declared[dataset_id]
        if isinstance(spec, str):
            return {"path": spec}
        if not isinstance(spec, dict):
            raise EvalDatasetValidationError(
                f"Dataset '{dataset_id}' spec must be a mapping or path"
            )
        return dict(spec)

    def _load_dataset(self, dataset_id: str) -> EvalDataset:
        spec = self._spec(dataset_id)
        path = spec.get("path")
        if not path:
            raise EvalDatasetValidationError(
                f"Dataset '{dataset_id}' requires a `path`"
            )
        dataset = load_eval_dataset(path, name=dataset_id)
        extra = {key: value for key, value in spec.items() if key not in {"path", "format"}}
        dataset.metadata.update(extra)
        if spec.get("format"):
            dataset.format = str(spec["format"])
        return dataset

    def catalog(self) -> Dict[str, Any]:
        entries: List[Dict[str, Any]] = []
        for dataset_id, raw_spec in self._declared().items():
            spec = {"path": raw_spec} if isinstance(raw_spec, str) else dict(raw_spec or {})
            entry: Dict[str, Any] = {
                "id": str(dataset_id),
                "name": str(dataset_id),
                "format": spec.get("format"),
                "domain": spec.get("domain"),
                "description": spec.get("description"),
                "task": spec.get("task"),
                "top_k": spec.get("top_k"),
                "num_cases": 0,
                "num_docs": 0,
                "available": True,
                "error": None,
            }
            try:
                dataset = self._load_dataset(str(dataset_id))
                entry.update(
                    name=dataset.name,
                    kind=dataset.kind,
                    format=dataset.format,
                    num_cases=len(dataset.cases),
                    num_docs=len(dataset.docs),
                )
                for key in ("domain", "description", "task"):
                    if entry.get(key) is None and dataset.metadata.get(key) is not None:
                        entry[key] = dataset.metadata[key]
            except Exception as exc:  # noqa: BLE001 - catalog must not 500
                entry.update(
                    available=False,
                    kind=None,
                    error=str(exc)[:300],
                )
            entries.append(entry)
        return {
            "enabled": self.enabled,
            "runs_enabled": self.runs_enabled,
            "default_dataset": self.default_dataset,
            "datasets": entries,
            "count": len(entries),
        }

    # -- job lifecycle ----------------------------------------------------

    def _visible(self, entry: Dict[str, Any], tenant: Optional[str], owner: str) -> bool:
        if str(entry.get("owner") or "") != owner:
            return False
        if self.tenancy_enabled and entry.get("tenant") not in (None, tenant):
            return False
        return True

    def _public_status(
        self, entry: Dict[str, Any], *, include_case_results: bool = True
    ) -> Dict[str, Any]:
        results = entry.get("case_results") or []
        limit = self.max_case_results if include_case_results else 0
        return {
            "job_id": str(entry.get("id") or ""),
            "dataset_id": str(entry.get("dataset_id") or ""),
            "status": str(entry.get("status") or STATUS_QUEUED),
            "stage": entry.get("stage"),
            "progress": DatasetRunProgress(**(entry.get("progress") or {})),
            "total_cases": int(entry.get("total_cases") or 0),
            "completed_cases": int(entry.get("completed_cases") or 0),
            "failed_cases": int(entry.get("failed_cases") or 0),
            "aggregates": dict(entry.get("aggregates") or {}),
            "case_results": [DatasetRunCaseResult(**row) for row in results[:limit]],
            "events": [DatasetRunEvent(**row) for row in (entry.get("events") or [])[-MAX_EVENTS:]],
            "error": entry.get("error"),
            "failure_type": entry.get("failure_type"),
            "tenant": entry.get("tenant"),
            "created_at": entry.get("created_at"),
            "started_at": entry.get("started_at"),
            "finished_at": entry.get("finished_at"),
            "updated_at": entry.get("updated_at"),
            "retry_of": entry.get("retry_of"),
            "resume_of": entry.get("resume_of"),
            "cancel_requested": bool(entry.get("cancel_requested")),
        }

    def _submit_response(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "job_id": str(entry.get("id") or ""),
            "dataset_id": str(entry.get("dataset_id") or ""),
            "status": str(entry.get("status") or STATUS_QUEUED),
            "total_cases": int(entry.get("total_cases") or 0),
            "tenant": entry.get("tenant"),
            "created_at": entry.get("created_at"),
            "retry_of": entry.get("retry_of"),
            "resume_of": entry.get("resume_of"),
        }

    def submit_run(
        self,
        dataset_id: str,
        *,
        params: Optional[DatasetRunSubmitRequest] = None,
        tenant: Optional[str] = None,
        owner: str = "anonymous",
        request_id: Optional[str] = None,
        retry_of: Optional[str] = None,
        resume_of: Optional[str] = None,
        resume_from: int = 0,
        prior_results: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if not self.enabled:
            raise EvalDatasetsDisabled(
                "Eval datasets are disabled; set enabled: true in config/eval_datasets.yaml."
            )
        if not self.runs_enabled:
            raise DatasetRunsDisabled("Dataset run jobs are disabled by configuration.")
        if self.evaluation_service is None:
            raise EvalDatasetServiceError(
                "Evaluation service is not ready.",
                failure_tags=["evaluation_not_ready"],
            )
        dataset = self._load_dataset(dataset_id)
        payload = params or DatasetRunSubmitRequest()
        requested = payload.max_cases or len(dataset.cases)
        total = min(len(dataset.cases), int(requested))
        if total < 1:
            raise DatasetNotFound(f"Dataset '{dataset_id}' has no cases.")
        if total > self.max_cases:
            raise DatasetRunTooLarge(
                f"Dataset '{dataset_id}' has {total} cases; the configured maximum is "
                f"{self.max_cases}."
            )
        if self.store.active_count() >= self.max_jobs:
            raise DatasetRunQueueFull(
                f"Dataset run queue is full (max {self.max_jobs} active jobs)."
            )

        job_id = str(uuid.uuid4())
        now = _now()
        entry: Dict[str, Any] = {
            "id": job_id,
            "dataset_id": str(dataset_id),
            "status": STATUS_QUEUED,
            "stage": STATUS_QUEUED,
            "progress": {"stage": STATUS_QUEUED, "percent": 0, "message": "Queued"},
            "created_at": now,
            "started_at": None,
            "finished_at": None,
            "updated_at": now,
            "total_cases": total,
            "completed_cases": int(resume_from or 0),
            "failed_cases": 0,
            "aggregates": {},
            "case_results": list(prior_results or []),
            "events": [],
            "error": None,
            "failure_type": None,
            "tenant": tenant,
            "owner": owner,
            "request_id": request_id,
            "retry_of": retry_of,
            "resume_of": resume_of,
            "resume_from": int(resume_from or 0),
            "cancel_requested": False,
            "params": {
                "top_k": payload.top_k,
                "evaluator": payload.evaluator,
                "max_cases": payload.max_cases,
                "include_case_results": payload.include_case_results,
            },
        }
        _append_event(entry, STATUS_QUEUED, STATUS_QUEUED, "Queued", percent=0)
        entry = self.store.create(entry)
        future = self._executor.submit(self._run, job_id)
        with self._lock:
            self._futures[job_id] = future
        return entry

    def get_run(
        self,
        job_id: str,
        *,
        tenant: Optional[str] = None,
        owner: str = "anonymous",
        include_case_results: bool = True,
    ) -> Optional[Dict[str, Any]]:
        entry = self.store.get(job_id)
        if entry is None or not self._visible(entry, tenant, owner):
            return None
        return self._public_status(entry, include_case_results=include_case_results)

    def _require_visible(
        self, job_id: str, tenant: Optional[str], owner: str
    ) -> Dict[str, Any]:
        entry = self.store.get(job_id)
        if entry is None or not self._visible(entry, tenant, owner):
            raise DatasetRunNotFound(f"Unknown dataset run '{job_id}'.")
        return entry

    def cancel_run(
        self, job_id: str, *, tenant: Optional[str] = None, owner: str = "anonymous"
    ) -> Dict[str, Any]:
        entry = self._require_visible(job_id, tenant, owner)
        if entry.get("status") in TERMINAL_STATUSES:
            return self._public_status(entry)
        updated, cancelled_now = self.store.request_cancel(job_id)
        if updated is None:
            raise DatasetRunNotFound(f"Unknown dataset run '{job_id}'.")
        if cancelled_now:
            with self._lock:
                future = self._futures.get(job_id)
            if future is not None:
                future.cancel()
        return self._public_status(updated)

    def retry_run(
        self,
        job_id: str,
        *,
        tenant: Optional[str] = None,
        owner: str = "anonymous",
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        entry = self._require_visible(job_id, tenant, owner)
        if entry.get("status") not in TERMINAL_STATUSES:
            raise DatasetRunNotTerminal("Only terminal dataset runs can be retried.")
        params = DatasetRunSubmitRequest(**(entry.get("params") or {}))
        return self.submit_run(
            str(entry.get("dataset_id")),
            params=params,
            tenant=entry.get("tenant"),
            owner=str(entry.get("owner") or owner),
            request_id=request_id,
            retry_of=job_id,
        )

    def resume_run(
        self,
        job_id: str,
        *,
        tenant: Optional[str] = None,
        owner: str = "anonymous",
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        entry = self._require_visible(job_id, tenant, owner)
        if entry.get("status") not in (STATUS_CANCELLED, STATUS_FAILED):
            raise DatasetRunNotTerminal("Only cancelled or failed runs can be resumed.")
        completed = int(entry.get("completed_cases") or 0)
        total = int(entry.get("total_cases") or 0)
        if completed < 1 or completed >= total:
            raise DatasetRunNotResumable(
                "This run has no completed cases left to resume from."
            )
        prior = [
            dict(row)
            for row in (entry.get("case_results") or [])
            if int(row.get("case_index", -1)) < completed
        ]
        params = DatasetRunSubmitRequest(**(entry.get("params") or {}))
        return self.submit_run(
            str(entry.get("dataset_id")),
            params=params,
            tenant=entry.get("tenant"),
            owner=str(entry.get("owner") or owner),
            request_id=request_id,
            resume_of=job_id,
            resume_from=completed,
            prior_results=prior,
        )

    # -- worker -----------------------------------------------------------

    def _progress(
        self, job_id: str, stage: str, percent: int, message: str
    ) -> Optional[Dict[str, Any]]:
        entry = self.store.get(job_id)
        if entry is None or entry.get("status") in TERMINAL_STATUSES:
            return None
        _append_event(entry, STATUS_RUNNING, stage, message, percent=percent)
        return self.store.update(
            job_id,
            stage=stage,
            progress={"stage": stage, "percent": percent, "message": message},
            events=entry.get("events") or [],
        )

    def _mark_cancelled(self, job_id: str) -> None:
        entry = self.store.get(job_id)
        if entry is None or entry.get("status") in TERMINAL_STATUSES:
            return
        events = list(entry.get("events") or [])
        marker = {
            "timestamp": _now(),
            "status": STATUS_CANCELLED,
            "stage": STATUS_CANCELLED,
            "message": "Cancelled",
            "percent": int((entry.get("progress") or {}).get("percent", 0)),
        }
        events.append(marker)
        self.store.update(
            job_id,
            status=STATUS_CANCELLED,
            stage=STATUS_CANCELLED,
            finished_at=_now(),
            progress={
                "stage": STATUS_CANCELLED,
                "percent": marker["percent"],
                "message": "Cancelled",
            },
            events=events[-MAX_EVENTS:],
        )

    def _run_case(
        self,
        case: EvalCase,
        index: int,
        docs: Optional[List[Dict[str, Any]]],
        top_k: Optional[int],
        evaluator: Optional[str],
    ) -> Dict[str, Any]:
        service = self.evaluation_service
        if service is None:
            raise EvalDatasetServiceError(
                "Evaluation service is not ready.",
                failure_tags=["evaluation_not_ready"],
            )
        run = service.experiment_runner.run_single_experiment(
            docs=docs,
            query=case.query,
            top_k=int(top_k or case.metadata.get("top_k") or 3),
        )
        metrics = _case_metrics(run, case)
        if case.reference:
            try:
                evaluation = service.evaluate(
                    query=case.query,
                    response=str(run.get("response") or ""),
                    retrieved_docs=run.get("retrieved_documents") or run.get("retrieved_docs_with_scores"),
                    ground_truth=case.reference,
                    evaluator=evaluator,
                )
                for key, value in (evaluation.get("metrics") or {}).items():
                    metrics.setdefault(key, value)
            except Exception:
                # Ground-truth scoring is best-effort; retrieval metrics remain.
                pass
        retrieved = run.get("retrieved_docs_with_scores") or run.get("retrieved_documents") or []
        latency = run.get("latency_summary") or {}
        cost = run.get("cost") or {}
        return {
            "case_index": int(index),
            "status": STATUS_COMPLETED,
            "metrics": _round_metrics(metrics),
            "num_retrieved_docs": len(retrieved),
            "cost_usd": round(float(cost.get("estimated_cost_usd") or 0.0), 6),
            "latency_ms": round(float(latency.get("total_ms") or 0.0), 3),
        }

    @staticmethod
    def _aggregate(results: List[Dict[str, Any]]) -> Dict[str, Any]:
        completed = [row for row in results if row.get("status") == STATUS_COMPLETED]
        failed = len(results) - len(completed)
        totals: Dict[str, List[float]] = {}
        for row in completed:
            for key, value in (row.get("metrics") or {}).items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    totals.setdefault(str(key), []).append(float(value))
        metrics = {
            key: round(sum(values) / len(values), 6)
            for key, values in sorted(totals.items())
            if values
        }
        return {
            "num_cases": len(results),
            "completed_cases": len(completed),
            "failed_cases": failed,
            "metrics": metrics,
            "total_cost_usd": round(
                sum(float(row.get("cost_usd") or 0.0) for row in results), 6
            ),
            "total_latency_ms": round(
                sum(float(row.get("latency_ms") or 0.0) for row in results), 3
            ),
        }

    def _run(self, job_id: str) -> None:
        entry = self.store.get(job_id)
        if entry is None or entry.get("status") in TERMINAL_STATUSES:
            return
        params = entry.get("params") or {}
        started = _now()
        self.store.update(
            job_id,
            status=STATUS_RUNNING,
            started_at=started,
            stage="loading_dataset",
            progress={"stage": "loading_dataset", "percent": 5, "message": "Loading dataset"},
            events=[
                *(entry.get("events") or []),
                {
                    "timestamp": started,
                    "status": STATUS_RUNNING,
                    "stage": "loading_dataset",
                    "message": "Loading dataset",
                    "percent": 5,
                },
            ][-MAX_EVENTS:],
        )
        try:
            dataset = self._load_dataset(str(entry.get("dataset_id")))
            cases = dataset.cases[: int(entry.get("total_cases") or len(dataset.cases))]
            docs = _docs_with_ids(dataset.docs) if dataset.docs else None
            results = [
                dict(row) for row in (entry.get("case_results") or [])
            ]
            start_index = int(entry.get("resume_from") or 0)
            deadline = time.time() + self.timeout_seconds
            for offset, case in enumerate(cases[start_index:], start=start_index):
                current = self.store.get(job_id)
                if current is None:
                    return
                if current.get("status") in TERMINAL_STATUSES or current.get(
                    "cancel_requested"
                ):
                    self._mark_cancelled(job_id)
                    return
                if time.time() > deadline:
                    raise DatasetRunTimeout(
                        f"Dataset run exceeded the {self.timeout_seconds}s timeout."
                    )
                try:
                    row = self._run_case(
                        case,
                        offset,
                        docs,
                        params.get("top_k"),
                        params.get("evaluator"),
                    )
                    results.append(row)
                except Exception as exc:  # noqa: BLE001 - one bad case must not abort
                    results.append(
                        {
                            "case_index": int(offset),
                            "status": STATUS_FAILED,
                            "metrics": {},
                            "num_retrieved_docs": 0,
                            "cost_usd": 0.0,
                            "latency_ms": 0.0,
                            "failure_type": FailureClassifier.classify_exception(exc),
                            "error": str(exc)[:200],
                        }
                    )
                done = offset + 1
                total = len(cases)
                percent = 5 + int(90 * done / total) if total else 95
                self.store.update(
                    job_id,
                    completed_cases=done,
                    failed_cases=sum(
                        1 for item in results if item.get("status") == STATUS_FAILED
                    ),
                    case_results=results,
                )
                self._progress(
                    job_id,
                    "running_cases",
                    percent,
                    f"Ran {done}/{total} cases",
                )
            aggregates = self._aggregate(results)
            progress = self.store.get(job_id) or {}
            events = list(progress.get("events") or [])
            events.append(
                {
                    "timestamp": _now(),
                    "status": STATUS_RUNNING,
                    "stage": "aggregating",
                    "message": "Aggregating metrics",
                    "percent": 98,
                }
            )
            self.store.update(
                job_id,
                stage="aggregating",
                progress={"stage": "aggregating", "percent": 98, "message": "Aggregating metrics"},
                events=events[-MAX_EVENTS:],
            )
            final_status = (
                STATUS_FAILED
                if aggregates["num_cases"] and not aggregates["completed_cases"]
                else STATUS_COMPLETED
            )
            events = list((self.store.get(job_id) or {}).get("events") or [])
            events.append(
                {
                    "timestamp": _now(),
                    "status": final_status,
                    "stage": final_status,
                    "message": final_status.capitalize(),
                    "percent": 100 if final_status == STATUS_COMPLETED else 98,
                }
            )
            self.store.update(
                job_id,
                status=final_status,
                stage=final_status,
                finished_at=_now(),
                progress={
                    "stage": final_status,
                    "percent": 100 if final_status == STATUS_COMPLETED else 98,
                    "message": final_status.capitalize(),
                },
                aggregates=aggregates,
                case_results=results,
                events=events[-MAX_EVENTS:],
                error=(
                    "All dataset cases failed."
                    if final_status == STATUS_FAILED
                    else None
                ),
                failure_type=(
                    FailureType.EVALUATION_FAILURE.value
                    if final_status == STATUS_FAILED
                    else None
                ),
            )
        except DatasetRunTimeout as exc:
            self.store.update(
                job_id,
                status=STATUS_FAILED,
                stage=STATUS_FAILED,
                finished_at=_now(),
                error=str(exc),
                failure_type=exc.failure_type,
                failure_tags=list(exc.failure_tags),
            )
        except Exception as exc:  # noqa: BLE001 - surfaced through the job
            self.store.update(
                job_id,
                status=STATUS_FAILED,
                stage=STATUS_FAILED,
                finished_at=_now(),
                error=str(exc)[:300],
                failure_type=FailureClassifier.classify_exception(exc),
            )
        finally:
            with self._lock:
                self._futures.pop(job_id, None)


def register_dataset_routes(
    application: FastAPI,
    error_envelope: Callable[..., dict],
) -> None:
    def _request_id(request: Request) -> str:
        return str(getattr(request.state, "request_id", None) or uuid.uuid4())

    def _service(request: Request) -> Tuple[Optional[EvalDatasetService], Optional[JSONResponse]]:
        service = getattr(request.app.state, "dataset_runs", None)
        if service is None:
            return None, JSONResponse(
                status_code=503,
                content=error_envelope(
                    "Dataset run service is not ready.",
                    FailureType.NOT_READY.value,
                    [],
                    _request_id(request),
                ),
            )
        return service, None

    def _error(request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, EvalDatasetServiceError):
            status_code = exc.status_code
            failure_type = exc.failure_type
            tags = list(exc.failure_tags)
        elif isinstance(exc, EvalDatasetValidationError):
            status_code = 400
            failure_type = FailureType.EVALUATION_FAILURE.value
            tags = ["invalid_eval_dataset"]
        else:
            status_code = 400
            failure_type = FailureType.INVALID_REQUEST.value
            tags = ["invalid_dataset_request"]
        return JSONResponse(
            status_code=status_code,
            content=error_envelope(str(exc), failure_type, tags, _request_id(request)),
        )

    @application.get("/v1/eval/datasets", response_model=EvalDatasetsResponse)
    def list_datasets(request: Request):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        result = service.catalog()
        return EvalDatasetsResponse(**result, request_id=_request_id(request))

    @application.post(
        "/v1/eval/datasets/{dataset_id}:run",
        response_model=DatasetRunSubmitResponse,
        status_code=202,
    )
    def run_dataset(request: Request, dataset_id: str, payload: DatasetRunSubmitRequest):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        try:
            entry = service.submit_run(
                dataset_id,
                params=payload,
                tenant=getattr(request.state, "tenant_id", None),
                owner=operation_owner(request),
                request_id=_request_id(request),
            )
            result = service._submit_response(entry)
        except Exception as exc:  # noqa: BLE001 - mapped below
            return _error(request, exc)
        result["request_id"] = _request_id(request)
        return DatasetRunSubmitResponse(**result)

    @application.get(
        "/v1/eval/datasets/runs/{job_id}", response_model=DatasetRunStatusResponse
    )
    def dataset_run_status(request: Request, job_id: str):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        result = service.get_run(
            job_id,
            tenant=getattr(request.state, "tenant_id", None),
            owner=operation_owner(request),
        )
        if result is None:
            return _error(request, DatasetRunNotFound(f"Unknown dataset run '{job_id}'."))
        result["request_id"] = _request_id(request)
        return DatasetRunStatusResponse(**result)

    @application.post(
        "/v1/eval/datasets/runs/{job_id}:cancel",
        response_model=DatasetRunStatusResponse,
    )
    def cancel_dataset_run(request: Request, job_id: str):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        try:
            result = service.cancel_run(
                job_id,
                tenant=getattr(request.state, "tenant_id", None),
                owner=operation_owner(request),
            )
        except Exception as exc:  # noqa: BLE001 - mapped below
            return _error(request, exc)
        result["request_id"] = _request_id(request)
        return DatasetRunStatusResponse(**result)

    @application.post(
        "/v1/eval/datasets/runs/{job_id}:retry",
        response_model=DatasetRunSubmitResponse,
        status_code=202,
    )
    def retry_dataset_run(request: Request, job_id: str):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        try:
            entry = service.retry_run(
                job_id,
                tenant=getattr(request.state, "tenant_id", None),
                owner=operation_owner(request),
                request_id=_request_id(request),
            )
            result = service._submit_response(entry)
        except Exception as exc:  # noqa: BLE001 - mapped below
            return _error(request, exc)
        result["request_id"] = _request_id(request)
        return DatasetRunSubmitResponse(**result)

    @application.post(
        "/v1/eval/datasets/runs/{job_id}:resume",
        response_model=DatasetRunSubmitResponse,
        status_code=202,
    )
    def resume_dataset_run(request: Request, job_id: str):
        service, error = _service(request)
        if error is not None:
            return error
        assert service is not None
        try:
            entry = service.resume_run(
                job_id,
                tenant=getattr(request.state, "tenant_id", None),
                owner=operation_owner(request),
                request_id=_request_id(request),
            )
            result = service._submit_response(entry)
        except Exception as exc:  # noqa: BLE001 - mapped below
            return _error(request, exc)
        result["request_id"] = _request_id(request)
        return DatasetRunSubmitResponse(**result)
