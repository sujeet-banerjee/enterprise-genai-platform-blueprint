"""Governance status, trace lookup and metrics endpoints (issue #38).

A bounded in-memory ``RunHistory`` is fed from each ``RAGPipeline.run`` result by
the query endpoint. It backs a spend window (governance status), a LRU of
redacted traces and aggregate latency/failure/cost metrics.
"""

import csv
import io
import math
import threading
import time
import uuid
from collections import Counter, OrderedDict, deque
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.schemas import (
    AttributionReportResponse,
    EvalAlertsResponse,
    EvalTrendsResponse,
    GovernanceStatusResponse,
    GuardrailDecisionsResponse,
    MetricsResponse,
    ModelSeriesResponse,
    TraceResponse,
)
from core.registry.pii_registry import PiiRegistry
from core.services.attribution import AttributionContext, current_attribution
from core.services.failure_classifier import FailureType
from core.services.observability import SensitiveDataRedactor

_LATENCY_SUFFIXES = ("_ms",)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_CSV_COLUMNS = (
    "request_id",
    "timestamp",
    "tenant",
    "workspace",
    "app",
    "user",
    "cost_center",
    "model",
    "success",
    "failure_type",
    "failure_tags",
    "total_latency_ms",
)


def _parse_timestamp(value: Any, name: str) -> Optional[float]:
    """Parse an epoch seconds or ISO-8601 timestamp filter."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError as exc:
        raise ValueError(f"Invalid {name}: {value!r}") from exc


def _csv_cell(value: Any, redactor: SensitiveDataRedactor) -> str:
    text = "" if value is None else str(value)
    text = redactor.redact_text(text)
    if text.startswith(_FORMULA_PREFIXES):
        text = "'" + text
    return text


def _build_redactor(observability_config_path: Optional[Path]) -> SensitiveDataRedactor:
    config: dict = {}
    if observability_config_path:
        try:
            with open(observability_config_path, "r") as handle:
                loaded = yaml.safe_load(handle) or {}
            config = loaded if isinstance(loaded, dict) else {}
        except OSError:
            config = {}
    # PII / DLP scrubbing (issue #54): traces and metrics must not carry
    # personal data either.
    pii_registry = PiiRegistry(config=config)
    pii_detector = pii_registry.build_detector()
    return SensitiveDataRedactor(
        enabled=bool(config.get("redact_sensitive_data", True)),
        patterns=config.get("sensitive_patterns"),
        pii_detector=pii_detector,
        pii_classes=pii_registry.classes() if pii_detector is not None else None,
    )


def _percentile(values: List[float], percentile: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    rank = int(math.ceil((percentile / 100.0) * len(ordered))) - 1
    rank = max(0, min(rank, len(ordered) - 1))
    return round(ordered[rank], 4)


def _latency_stat(values: List[float]) -> Dict[str, Any]:
    if not values:
        return {"count": 0, "mean": None, "p50": None, "p95": None}
    return {
        "count": len(values),
        "mean": round(sum(values) / len(values), 4),
        "p50": _percentile(values, 50),
        "p95": _percentile(values, 95),
    }


class RunHistory:
    """Bounded run-history + redacted trace store."""

    def __init__(
        self,
        max_runs: int = 1000,
        max_traces: int = 500,
        redactor: Optional[SensitiveDataRedactor] = None,
        observability_config_path: Optional[Any] = None,
        store: Optional[Any] = None,
        max_window_seconds: float = 604800.0,
        export_max_rows: int = 1000,
        series_bucket_seconds: int = 3600,
        series_max_points: int = 240,
        series_max_models: int = 50,
        max_decisions: int = 1000,
        decision_page_size_max: int = 100,
    ):
        self.max_runs = int(max_runs)
        self.max_traces = int(max_traces)
        self.max_window_seconds = float(max_window_seconds)
        self.export_max_rows = int(export_max_rows)
        self.series_bucket_seconds = int(series_bucket_seconds)
        self.series_max_points = int(series_max_points)
        self.series_max_models = int(series_max_models)
        self.max_decisions = int(max_decisions)
        self.decision_page_size_max = max(1, int(decision_page_size_max))
        self._runs: Deque[Dict[str, Any]] = deque(maxlen=self.max_runs)
        self._traces: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._lock = threading.Lock()
        if redactor is None:
            redactor = _build_redactor(observability_config_path)
        self._redactor = redactor
        self._store = store
        self._store_prefix = "runs"

    @property
    def redactor(self) -> SensitiveDataRedactor:
        return self._redactor

    def redact(self, obj: Any) -> Any:
        return self._redactor.redact_obj(obj)

    def _stored_runs(self) -> List[Dict[str, Any]]:
        """Read run records from the shared store (issue #206)."""
        if self._store is None:
            return []
        try:
            items = self._store.list(
                prefix=f"{self._store_prefix}:run:", limit=max(self.max_runs, 10000)
            )
        except Exception:
            return []
        runs = [item for item in items if isinstance(item, dict)]
        runs.sort(key=lambda item: float(item.get("timestamp") or 0.0), reverse=True)
        return runs[: self.max_runs]

    def _stored_traces(self) -> "OrderedDict[str, Dict[str, Any]]":
        """Read redacted traces from the shared store (issue #206)."""
        if self._store is None:
            return OrderedDict()
        try:
            items = self._store.list(
                prefix=f"{self._store_prefix}:trace:", limit=max(self.max_traces, 10000)
            )
        except Exception:
            return OrderedDict()
        traces: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        for item in sorted(items, key=lambda entry: float(entry.get("timestamp") or 0.0)):
            if not isinstance(item, dict):
                continue
            request_id = str(item.get("request_id") or "")
            payload = item.get("trace") if "trace" in item else item
            if request_id and isinstance(payload, dict):
                traces[request_id] = payload
        return traces

    # -- ingestion --------------------------------------------------------

    def record(
        self,
        request_id: str,
        result: Dict[str, Any],
        tenant: Optional[str] = None,
        attribution: Optional[Dict[str, Any]] = None,
        timestamp: Optional[float] = None,
    ) -> None:
        cost = result.get("cost") or {}
        latency = {
            key: float(value)
            for key, value in (result.get("latency") or {}).items()
            if isinstance(value, (int, float))
        }
        failure_type = result.get("failure_type")
        failure_tags = [str(tag) for tag in (result.get("failure_tags") or [])]
        recorded_at = round(
            float(timestamp if timestamp is not None else time.time()), 6
        )
        cache_hit = result.get("cache_hit") is True
        guardrail_decisions: List[Dict[str, str]] = []
        guardrail_history: List[Dict[str, Any]] = []
        # Cache hits replay the original decisions without running a guardrail
        # (issue #87), so they are excluded from hit-rate aggregation. They are
        # still recorded in the per-decision history with ``replayed=True`` so
        # the console can explain the replay without inflating hit-rate (#313).
        for decision in result.get("guardrail_decisions") or []:
            if not isinstance(decision, dict):
                continue
            name = str(decision.get("guardrail") or "unknown")
            outcome = str(decision.get("decision") or "allow")
            stage = str(decision.get("stage") or "")
            if not cache_hit:
                guardrail_decisions.append(
                    {
                        "guardrail": name,
                        "decision": outcome,
                        "stage": stage,
                    }
                )
            if (
                self.max_decisions <= 0
                or len(guardrail_history) >= self.max_decisions
            ):
                continue
            labels = [
                self._redactor.redact_text(str(label))
                for label in (decision.get("labels") or [])
            ]
            reason = decision.get("reason")
            guardrail_history.append(
                {
                    "request_id": request_id,
                    "guardrail": name,
                    "decision": outcome,
                    "stage": stage,
                    "labels": labels,
                    "reason": self._redactor.redact_text(str(reason))
                    if reason is not None
                    else None,
                    "timestamp": recorded_at,
                    "replayed": cache_hit,
                }
            )
        raw_attribution = attribution
        if raw_attribution is None:
            raw_attribution = result.get("attribution")
        if isinstance(raw_attribution, dict):
            dimensions = AttributionContext.from_values(
                tenant=raw_attribution.get("tenant"),
                workspace=raw_attribution.get("workspace"),
                app=raw_attribution.get("app"),
                user=raw_attribution.get("user"),
                cost_center=raw_attribution.get("cost_center"),
            ).dimensions()
        else:
            context = current_attribution() or AttributionContext()
            dimensions = context.dimensions()
        trace = result.get("observability")
        model = None
        if isinstance(trace, dict):
            model = trace.get("llm_model")
        if not model:
            model = result.get("llm_model")
        entry = {
            "request_id": request_id,
            "timestamp": recorded_at,
            "tenant": tenant if tenant is not None else result.get("tenant"),
            "attribution": dimensions,
            "model": str(model or "unknown"),
            "success": not result.get("error") and not failure_type,
            "failure_type": failure_type,
            "failure_tags": failure_tags,
            "cost_usd": float(cost.get("estimated_cost_usd") or 0.0),
            "latency": latency,
            "guardrail_decisions": guardrail_decisions,
            "guardrail_history": guardrail_history,
        }
        with self._lock:
            self._runs.append(entry)
            if isinstance(trace, (dict, list)) and request_id:
                self._traces[request_id] = self._redactor.redact_obj(trace)
                self._traces.move_to_end(request_id)
                while len(self._traces) > self.max_traces:
                    self._traces.popitem(last=False)
            if self._store is not None:
                try:
                    self._store.set(f"{self._store_prefix}:run:{request_id}", entry)
                    tr = self._traces.get(request_id)
                    if tr is not None:
                        self._store.set(
                            f"{self._store_prefix}:trace:{request_id}",
                            {
                                "request_id": request_id,
                                "timestamp": round(time.time(), 6),
                                "trace": tr,
                            },
                        )
                        stored_traces = self._store.list(
                            prefix=f"{self._store_prefix}:trace:", limit=10000
                        )
                        if len(stored_traces) > self.max_traces:
                            stored_traces.sort(
                                key=lambda entry: float(entry.get("timestamp") or 0.0)
                            )
                            for old in stored_traces[: len(stored_traces) - self.max_traces]:
                                old_id = str(old.get("request_id") or "")
                                if old_id:
                                    self._store.delete(f"{self._store_prefix}:trace:{old_id}")
                except Exception:
                    pass


    # -- reads ------------------------------------------------------------

    def trace(self, request_id: str, tenant: Optional[str] = None) -> Optional[Any]:
        stored = None
        if self._store is not None:
            try:
                stored_record = self._store.get(f"{self._store_prefix}:trace:{request_id}")
                if isinstance(stored_record, dict) and "trace" in stored_record:
                    stored = stored_record.get("trace")
                else:
                    stored = stored_record
            except Exception:
                stored = None
        with self._lock:
            trace = stored if stored is not None else self._traces.get(request_id)
            if (
                trace is not None
                and tenant is not None
                and isinstance(trace, dict)
                and trace.get("tenant") not in (None, tenant)
            ):
                return None
            if trace is None:
                return None
            return dict(trace) if isinstance(trace, dict) else trace

    def run_count(self) -> int:
        stored = self._stored_runs()
        if stored:
            return len(stored)
        with self._lock:
            return len(self._runs)

    def trace_count(self) -> int:
        stored = self._stored_traces()
        if stored:
            return len(stored)
        with self._lock:
            return len(self._traces)

    def _runs_for(
        self,
        tenant: Optional[str],
        *,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        stored = self._stored_runs()
        if stored:
            runs = stored
        else:
            with self._lock:
                runs = list(self._runs)
        if tenant is not None:
            runs = [entry for entry in runs if entry.get("tenant") == str(tenant)]
        if since is not None:
            runs = [
                entry
                for entry in runs
                if float(entry.get("timestamp") or 0.0) >= float(since)
            ]
        if until is not None:
            runs = [
                entry
                for entry in runs
                if float(entry.get("timestamp") or 0.0) <= float(until)
            ]
        if app is not None:
            runs = [
                entry
                for entry in runs
                if str((entry.get("attribution") or {}).get("app") or "default")
                == str(app)
            ]
        if user is not None:
            runs = [
                entry
                for entry in runs
                if str((entry.get("attribution") or {}).get("user") or "default")
                == str(user)
            ]
        if model is not None:
            runs = [entry for entry in runs if str(entry.get("model") or "") == str(model)]
        return runs

    def spend_window(
        self,
        tenant: Optional[str] = None,
        *,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        runs = self._runs_for(
            tenant, since=since, until=until, app=app, user=user, model=model
        )
        costs = [entry["cost_usd"] for entry in runs]
        total = sum(costs)
        payload: Dict[str, Any] = {
            "window_size": self.max_runs,
            "requests": len(runs),
            "total_cost_usd": round(total, 6),
            "mean_cost_usd": round(total / len(runs), 6) if runs else 0.0,
        }
        if tenant is not None:
            payload["tenant"] = str(tenant)
        return payload

    def attribution_report(
        self,
        window_seconds: Optional[float] = None,
        tenant: Optional[str] = None,
        now: Optional[float] = None,
        *,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Aggregate spend + request counts by attribution dimension (#50).

        ``window_seconds``/``since``/``until`` filter on the recorded timestamp;
        omitted means the whole retained history. Dimensions are always present,
        defaulting to ``default`` so single-tenant deployments still produce a
        report.
        """
        cutoff: Optional[float] = None
        if window_seconds is not None:
            cutoff = float(now if now is not None else time.time()) - max(
                0.0, float(window_seconds)
            )
        if since is not None:
            cutoff = float(since) if cutoff is None else max(cutoff, float(since))
        runs = self._runs_for(
            tenant,
            since=cutoff,
            until=until,
            app=app,
            user=user,
            model=model,
        )

        groups: Dict[str, Dict[str, Dict[str, Any]]] = {
            "by_tenant": {},
            "by_workspace": {},
            "by_app": {},
            "by_user": {},
            "by_cost_center": {},
        }
        keys = {
            "by_tenant": "tenant",
            "by_workspace": "workspace",
            "by_app": "app",
            "by_user": "user",
            "by_cost_center": "cost_center",
        }

        def _bump(bucket: Dict[str, Dict[str, Any]], name: str, entry: Dict[str, Any]) -> None:
            stats = bucket.setdefault(
                name, {"requests": 0, "failures": 0, "cost_usd": 0.0}
            )
            stats["requests"] += 1
            if not entry.get("success", True):
                stats["failures"] += 1
            stats["cost_usd"] += float(entry.get("cost_usd") or 0.0)

        for entry in runs:
            dimensions = entry.get("attribution") or {}
            for group_name, dimension in keys.items():
                value = str(dimensions.get(dimension) or "default")
                _bump(groups[group_name], value, entry)

        for bucket in groups.values():
            for stats in bucket.values():
                stats["cost_usd"] = round(stats["cost_usd"], 6)

        total_cost = round(sum(float(entry.get("cost_usd") or 0.0) for entry in runs), 6)
        payload: Dict[str, Any] = {
            "window_seconds": float(window_seconds) if window_seconds is not None else None,
            "since": round(cutoff, 6) if cutoff is not None else None,
            "total_requests": len(runs),
            "total_cost_usd": total_cost,
            **groups,
        }
        if until is not None:
            payload["until"] = round(float(until), 6)
        for filter_key, filter_value in (("app", app), ("user", user), ("model", model)):
            if filter_value is not None:
                payload[filter_key] = str(filter_value)
        if tenant is not None:
            payload["tenant"] = str(tenant)
        return payload

    def metrics(
        self,
        tenant: Optional[str] = None,
        *,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        runs = self._runs_for(
            tenant, since=since, until=until, app=app, user=user, model=model
        )

        total = len(runs)
        success_count = sum(1 for entry in runs if entry["success"])
        failure_count = total - success_count

        by_type: Counter = Counter(
            entry["failure_type"] for entry in runs if entry["failure_type"]
        )
        by_tag: Counter = Counter(
            tag for entry in runs for tag in entry["failure_tags"]
        )

        stage_values: Dict[str, List[float]] = {}
        total_values: List[float] = []
        for entry in runs:
            latency = entry["latency"]
            if "total_ms" in latency:
                total_values.append(latency["total_ms"])
            for key, value in latency.items():
                if key.startswith("total") or key.endswith(_LATENCY_SUFFIXES):
                    continue
                stage_values.setdefault(key, []).append(value)

        costs = [entry["cost_usd"] for entry in runs]
        priced = [value for value in costs if value > 0]

        by_guardrail: Dict[str, Dict[str, int]] = {}
        for entry in runs:
            for decision in entry.get("guardrail_decisions") or []:
                counts = by_guardrail.setdefault(
                    decision["guardrail"], {"allow": 0, "redact": 0, "block": 0}
                )
                outcome = decision["decision"]
                counts[outcome] = counts.get(outcome, 0) + 1
        by_decision = {
            name: sum(counts.get(name, 0) for counts in by_guardrail.values())
            for name in ("allow", "redact", "block")
        }

        return {
            "total_runs": total,
            "success_count": success_count,
            "failure_count": failure_count,
            "failure_rate": round(failure_count / total, 6) if total else 0.0,
            "latency_ms": {
                stage: _latency_stat(values) for stage, values in sorted(stage_values.items())
            },
            "total_latency_ms": _latency_stat(total_values),
            "failures_by_type": dict(by_type),
            "failures_by_tag": dict(by_tag),
            "cost": {
                "total_cost_usd": round(sum(costs), 6),
                "mean_cost_usd": round(sum(costs) / total, 6) if total else 0.0,
                "priced_runs": len(priced),
            },
            "guardrails": {
                "by_guardrail": {name: by_guardrail[name] for name in sorted(by_guardrail)},
                "by_decision": by_decision,
                "total_decisions": sum(by_decision.values()),
                "total_blocks": by_decision["block"],
            },
            **({"tenant": str(tenant)} if tenant is not None else {}),
        }

    def export_rows(
        self,
        tenant: Optional[str] = None,
        *,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> List[Dict[str, str]]:
        """Bounded, redacted CSV-ready rows for governance export (#312)."""
        runs = self._runs_for(
            tenant, since=since, until=until, app=app, user=user, model=model
        )
        runs = sorted(runs, key=lambda entry: float(entry.get("timestamp") or 0.0))
        cap = self.export_max_rows
        if limit is not None:
            cap = min(cap, max(0, int(limit)))
        rows: List[Dict[str, str]] = []
        for entry in runs[-cap:] if cap else []:
            dimensions = entry.get("attribution") or {}
            latency = entry.get("latency") or {}
            rows.append(
                {
                    "request_id": _csv_cell(entry.get("request_id"), self._redactor),
                    "timestamp": _csv_cell(entry.get("timestamp"), self._redactor),
                    "tenant": _csv_cell(entry.get("tenant"), self._redactor),
                    "workspace": _csv_cell(dimensions.get("workspace"), self._redactor),
                    "app": _csv_cell(dimensions.get("app"), self._redactor),
                    "user": _csv_cell(dimensions.get("user"), self._redactor),
                    "cost_center": _csv_cell(
                        dimensions.get("cost_center"), self._redactor
                    ),
                    "model": _csv_cell(entry.get("model"), self._redactor),
                    "success": _csv_cell(bool(entry.get("success")), self._redactor),
                    "failure_type": _csv_cell(
                        entry.get("failure_type") or "", self._redactor
                    ),
                    "failure_tags": _csv_cell(
                        ";".join(str(tag) for tag in entry.get("failure_tags") or []),
                        self._redactor,
                    ),
                    "total_latency_ms": _csv_cell(
                        latency.get("total_ms", ""), self._redactor
                    ),
                }
            )
        return rows

    def model_series(
        self,
        tenant: Optional[str] = None,
        *,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        bucket_seconds: Optional[int] = None,
        max_points: Optional[int] = None,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Per-model cost/latency totals plus a bounded time-bucket series (#312)."""
        runs = self._runs_for(
            tenant, since=since, until=until, app=app, user=user, model=model
        )
        bucket = max(1, int(bucket_seconds or self.series_bucket_seconds))
        point_cap = max(1, int(max_points or self.series_max_points))
        point_cap = min(point_cap, self.series_max_points)
        end = float(until if until is not None else (now or time.time()))
        start = float(since) if since is not None else end
        if since is None and runs:
            start = min(float(entry.get("timestamp") or 0.0) for entry in runs)
        if start > end:
            start = end
        span = max(0.0, end - start)
        if span / bucket > point_cap:
            bucket = max(1, int(math.ceil(span / point_cap)))

        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for entry in runs:
            grouped.setdefault(str(entry.get("model") or "unknown"), []).append(entry)

        entries: List[Dict[str, Any]] = []
        for name, model_runs in grouped.items():
            costs = sorted(float(entry.get("cost_usd") or 0.0) for entry in model_runs)
            latencies = sorted(
                float((entry.get("latency") or {}).get("total_ms") or 0.0)
                for entry in model_runs
            )
            failures = sum(1 for entry in model_runs if not entry.get("success"))
            buckets: Dict[int, List[Dict[str, Any]]] = {}
            for entry in model_runs:
                index = int(
                    max(0.0, float(entry.get("timestamp") or 0.0) - start) // bucket
                )
                buckets.setdefault(index, []).append(entry)
            series = []
            for index in sorted(buckets)[:point_cap]:
                bucket_runs = buckets[index]
                bucket_latency = [
                    float((entry.get("latency") or {}).get("total_ms") or 0.0)
                    for entry in bucket_runs
                ]
                series.append(
                    {
                        "bucket_start": round(start + index * bucket, 6),
                        "requests": len(bucket_runs),
                        "failures": sum(
                            1 for entry in bucket_runs if not entry.get("success")
                        ),
                        "cost_usd": round(
                            sum(
                                float(entry.get("cost_usd") or 0.0)
                                for entry in bucket_runs
                            ),
                            6,
                        ),
                        "mean_latency_ms": round(
                            sum(bucket_latency) / len(bucket_latency), 4
                        )
                        if bucket_latency
                        else None,
                    }
                )
            entries.append(
                {
                    "model": name,
                    "requests": len(model_runs),
                    "successes": len(model_runs) - failures,
                    "failures": failures,
                    "cost_usd": round(sum(costs), 6),
                    "latency_ms": _latency_stat(latencies),
                    "series": series,
                }
            )
        entries.sort(key=lambda item: (-item["cost_usd"], item["model"]))
        entries = entries[: self.series_max_models]
        payload: Dict[str, Any] = {
            "models": entries,
            "window_seconds": round(span, 6) if since is not None else None,
            "since": round(start, 6) if since is not None else None,
            "until": round(end, 6),
            "bucket_seconds": float(bucket),
            "max_points": point_cap,
        }
        if tenant is not None:
            payload["tenant"] = str(tenant)
        return payload

    def guardrail_decisions(
        self,
        tenant: Optional[str] = None,
        *,
        request_id: Optional[str] = None,
        guardrail: Optional[str] = None,
        decision: Optional[str] = None,
        stage: Optional[str] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """Bounded, redacted per-guardrail decision history (#313)."""
        runs = self._runs_for(tenant, since=since, until=until)
        rows: List[Dict[str, Any]] = []
        if self.max_decisions > 0:
            for entry in runs:
                for item in entry.get("guardrail_history") or []:
                    if not isinstance(item, dict):
                        continue
                    if request_id is not None and str(item.get("request_id")) != str(
                        request_id
                    ):
                        continue
                    if guardrail is not None and str(item.get("guardrail")) != str(
                        guardrail
                    ):
                        continue
                    if decision is not None and str(item.get("decision")) != str(
                        decision
                    ):
                        continue
                    if stage is not None and str(item.get("stage")) != str(stage):
                        continue
                    rows.append(
                        {
                            "request_id": str(item.get("request_id") or ""),
                            "tenant": entry.get("tenant"),
                            "guardrail": str(item.get("guardrail") or "unknown"),
                            "decision": str(item.get("decision") or "allow"),
                            "stage": str(item.get("stage") or ""),
                            "labels": list(item.get("labels") or []),
                            "reason": item.get("reason"),
                            "timestamp": float(item.get("timestamp") or 0.0),
                            "replayed": bool(item.get("replayed", False)),
                        }
                    )
        rows.sort(
            key=lambda row: (
                row["timestamp"],
                row["request_id"],
                row["guardrail"],
                row["stage"],
            ),
            reverse=True,
        )
        rows = rows[: self.max_decisions]
        total = len(rows)
        page = max(1, int(page))
        page_size = max(1, min(int(page_size), self.decision_page_size_max))
        start = (page - 1) * page_size
        items = rows[start : start + page_size]
        pages = int(math.ceil(total / page_size)) if total else 0
        payload: Dict[str, Any] = {
            "decisions": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
            "has_more": start + len(items) < total,
            "filters": {
                key: value
                for key, value in (
                    ("request_id", request_id),
                    ("guardrail", guardrail),
                    ("decision", decision),
                    ("stage", stage),
                )
                if value is not None
            },
            "since": round(float(since), 6) if since is not None else None,
            "until": round(float(until), 6) if until is not None else None,
        }
        if tenant is not None:
            payload["tenant"] = str(tenant)
        return payload


def register_ops_routes(
    application: FastAPI,
    error_envelope: Callable[..., dict],
) -> None:
    def _history(request: Request):
        history = getattr(request.app.state, "history", None)
        if history is None:
            request_id = getattr(request.state, "request_id", None) or str(uuid.uuid4())
            return None, JSONResponse(
                status_code=503,
                content=error_envelope(
                    "Run history is not ready.",
                    FailureType.NOT_READY.value,
                    [],
                    request_id,
                ),
            )
        return history, None



    def _eval_trends(request: Request):
        store = getattr(request.app.state, "eval_trends", None)
        if store is None:
            return None, JSONResponse(
                status_code=503,
                content=error_envelope(
                    "Eval trend store is not ready.",
                    FailureType.NOT_READY.value,
                    [],
                    _request_id(request),
                ),
            )
        return store, None

    def _request_id(request: Request) -> str:
        return getattr(request.state, "request_id", None) or str(uuid.uuid4())

    def _tenant_scope(request: Request, requested: Optional[str]):
        """Resolve the tenant filter for an ops read (issue #48).

        With tenancy enabled a caller can only read its own tenant; asking for a
        different tenant yields a 403 envelope. Disabled tenancy keeps the legacy
        behavior (no filter unless ``tenant`` is explicitly provided).
        """
        resolver = getattr(request.app.state, "tenants", None)
        caller = getattr(request.state, "tenant_id", None)
        if resolver is not None and getattr(resolver, "enabled", False):
            if requested is not None and str(requested) != str(caller):
                return None, JSONResponse(
                    status_code=403,
                    content=error_envelope(
                        f"Tenant scope '{requested}' is not permitted.",
                        FailureType.FORBIDDEN.value,
                        ["forbidden_tenant_scope"],
                        _request_id(request),
                    ),
                )
            return str(caller) if caller is not None else None, None
        return (str(requested) if requested is not None else None), None

    def _resolve_window(
        request: Request,
        history: Any,
        window_seconds: Optional[float],
        since_raw: Optional[str],
        until_raw: Optional[str],
    ):
        """Resolve bounded time filters, returning (window, error) (#312)."""
        request_id = _request_id(request)

        def _invalid(reason: str, tag: str):
            return None, JSONResponse(
                status_code=400,
                content=error_envelope(
                    reason,
                    FailureType.INVALID_REQUEST.value,
                    [tag],
                    request_id,
                ),
            )

        try:
            since = _parse_timestamp(since_raw, "since")
            until = _parse_timestamp(until_raw, "until")
        except ValueError as exc:
            return _invalid(str(exc), "invalid_time_filter")
        now = time.time()
        if until is None:
            until = now
        effective_since = since
        applied_window: Optional[float] = None
        if window_seconds is not None:
            try:
                requested = float(window_seconds)
            except (TypeError, ValueError):
                return _invalid("window_seconds must be a number.", "invalid_window")
            if requested < 0:
                return _invalid("window_seconds must be non-negative.", "invalid_window")
            applied_window = min(requested, history.max_window_seconds)
            cutoff = until - applied_window
            effective_since = (
                cutoff if effective_since is None else max(effective_since, cutoff)
            )
        if effective_since is not None and effective_since > until:
            return _invalid("since must be before until.", "invalid_time_filter")
        return {
            "since": effective_since,
            "until": until,
            "window_seconds": round(until - effective_since, 6)
            if effective_since is not None
            else None,
            "applied_window_seconds": applied_window,
        }, None

    @application.get(
        "/v1/guardrails/decisions", response_model=GuardrailDecisionsResponse
    )
    def guardrail_decisions_endpoint(
        request: Request,
        tenant: Optional[str] = None,
        request_id: Optional[str] = None,
        guardrail: Optional[str] = None,
        decision: Optional[str] = None,
        stage: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        page: int = 1,
        page_size: Optional[int] = None,
    ):
        """Bounded, redacted per-guardrail decision history (#313)."""
        history, error = _history(request)
        if error is not None:
            return error
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        effective_page_size = (
            min(50, history.decision_page_size_max)
            if page_size is None
            else int(page_size)
        )
        if (
            page < 1
            or effective_page_size < 1
            or effective_page_size > history.decision_page_size_max
        ):
            return JSONResponse(
                status_code=400,
                content=error_envelope(
                    "page must be >= 1 and page_size must be within the configured bound.",
                    FailureType.INVALID_REQUEST.value,
                    ["invalid_pagination"],
                    _request_id(request),
                ),
            )
        if decision is not None and decision not in ("allow", "redact", "block"):
            return JSONResponse(
                status_code=400,
                content=error_envelope(
                    "decision must be one of allow, redact or block.",
                    FailureType.INVALID_REQUEST.value,
                    ["invalid_decision"],
                    _request_id(request),
                ),
            )
        try:
            since_value = _parse_timestamp(since, "since")
            until_value = _parse_timestamp(until, "until")
        except ValueError as exc:
            return JSONResponse(
                status_code=400,
                content=error_envelope(
                    str(exc),
                    FailureType.INVALID_REQUEST.value,
                    ["invalid_time_filter"],
                    _request_id(request),
                ),
            )
        if (
            since_value is not None
            and until_value is not None
            and since_value > until_value
        ):
            return JSONResponse(
                status_code=400,
                content=error_envelope(
                    "since must be before until.",
                    FailureType.INVALID_REQUEST.value,
                    ["invalid_time_filter"],
                    _request_id(request),
                ),
            )
        payload = history.guardrail_decisions(
            scope,
            request_id=request_id,
            guardrail=guardrail,
            decision=decision,
            stage=stage,
            since=since_value,
            until=until_value,
            page=page,
            page_size=effective_page_size,
        )
        payload["request_id"] = _request_id(request)
        return GuardrailDecisionsResponse(**payload)

    @application.get("/v1/governance/status", response_model=GovernanceStatusResponse)
    def governance_status(
        request: Request,
        tenant: Optional[str] = None,
        window_seconds: Optional[float] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
    ):
        history, error = _history(request)
        if error is not None:
            return error
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        window, window_error = _resolve_window(request, history, window_seconds, since, until)
        if window_error is not None:
            return window_error
        request_id = _request_id(request)

        governance_config: Dict[str, Any] = {}
        introspect = getattr(request.app.state, "introspect", None)
        if introspect is not None:
            effective = introspect.effective_config()
            governance_config = effective.get("governance") or {}
            if not governance_config:
                retrieval_section = effective.get("retrieval") or {}
                governance_config = retrieval_section.get("governance") or {}

        redacted = history.redact(dict(governance_config))
        if not isinstance(redacted, dict):
            redacted = dict(governance_config)

        return GovernanceStatusResponse(
            enabled=bool(redacted.get("enabled", True)),
            max_cost_per_request_usd=redacted.get("max_cost_per_request_usd"),
            safety_margin_tokens=redacted.get("safety_margin_tokens"),
            avg_chunk_tokens=redacted.get("avg_chunk_tokens"),
            window=history.spend_window(
                scope,
                since=window["since"],
                until=window["until"],
                app=app,
                user=user,
                model=model,
            ),
            window_seconds=window["window_seconds"],
            since=window["since"],
            until=window["until"],
            app=app,
            user=user,
            model=model,
            request_id=request_id,
        )

    @application.get("/v1/traces/{request_id}", response_model=TraceResponse)
    def trace_lookup(request: Request, request_id: str, tenant: Optional[str] = None):
        history, error = _history(request)
        if error is not None:
            return error
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        trace = history.trace(request_id, tenant=scope)
        if trace is None:
            return JSONResponse(
                status_code=404,
                content=error_envelope(
                    f"No trace recorded for request_id '{request_id}'.",
                    FailureType.UNKNOWN_FAILURE.value,
                    ["trace_not_found"],
                    _request_id(request),
                ),
            )
        return JSONResponse(status_code=200, content=trace)

    @application.get("/v1/attribution", response_model=AttributionReportResponse)
    def attribution_endpoint(
        request: Request,
        tenant: Optional[str] = None,
        window_seconds: Optional[float] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
    ):
        """Spend + request counts grouped by tenant/app/user over a window (#50)."""
        history, error = _history(request)
        if error is not None:
            return error
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        window, window_error = _resolve_window(
            request, history, window_seconds, since, until
        )
        if window_error is not None:
            return window_error
        payload = history.attribution_report(
            window_seconds=None,
            tenant=scope,
            since=window["since"],
            until=window["until"],
            app=app,
            user=user,
            model=model,
        )
        payload["window_seconds"] = window["window_seconds"]
        payload["request_id"] = _request_id(request)
        return AttributionReportResponse(**payload)

    @application.get("/v1/metrics", response_model=MetricsResponse)
    def metrics_endpoint(
        request: Request,
        tenant: Optional[str] = None,
        window_seconds: Optional[float] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
    ):
        history, error = _history(request)
        if error is not None:
            return error
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        window, window_error = _resolve_window(
            request, history, window_seconds, since, until
        )
        if window_error is not None:
            return window_error
        payload = history.metrics(
            scope,
            since=window["since"],
            until=window["until"],
            app=app,
            user=user,
            model=model,
        )
        payload["window_seconds"] = window["window_seconds"]
        payload["since"] = window["since"]
        payload["until"] = window["until"]
        payload["filters"] = {
            key: value
            for key, value in (("app", app), ("user", user), ("model", model))
            if value is not None
        }
        eval_store = getattr(request.app.state, "eval_trends", None)
        if eval_store is not None:
            payload["eval"] = {
                "trends": eval_store.trends(tenant=scope, limit=50),
                "alerts": eval_store.alerts(tenant=scope),
            }
        ops = getattr(request.app.state, "operations", None)
        operations: dict[str, Any] = {"enabled": bool(ops and getattr(ops, "enabled", True))}
        if ops is not None:
            try:
                ops_items = ops.list_operations(owner=str(getattr(request.state, "subject", "") or f"tenant:{scope or 'default'}:anonymous"), tenant=scope, mine=False, recent_window_seconds=getattr(ops, "recent_window_seconds", 3600), limit=10000)
            except Exception:
                ops_items = []
            by_status: dict[str, int] = {}
            for item in ops_items:
                s = str(item.get("status") or "unknown")
                by_status[s] = by_status.get(s, 0) + 1
            operations.update({"total": len(ops_items), "by_status": by_status})
        payload["operations"] = operations
        payload["request_id"] = _request_id(request)
        return MetricsResponse(**payload)

    @application.get("/v1/metrics/models", response_model=ModelSeriesResponse)
    def metrics_models_endpoint(
        request: Request,
        tenant: Optional[str] = None,
        window_seconds: Optional[float] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        bucket_seconds: Optional[int] = None,
        max_points: Optional[int] = None,
    ):
        """Bounded per-model cost/latency totals and time series (#312)."""
        history, error = _history(request)
        if error is not None:
            return error
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        window, window_error = _resolve_window(
            request, history, window_seconds, since, until
        )
        if window_error is not None:
            return window_error
        if bucket_seconds is not None and int(bucket_seconds) < 1:
            return JSONResponse(
                status_code=400,
                content=error_envelope(
                    "bucket_seconds must be positive.",
                    FailureType.INVALID_REQUEST.value,
                    ["invalid_bucket"],
                    _request_id(request),
                ),
            )
        payload = history.model_series(
            scope,
            since=window["since"],
            until=window["until"],
            app=app,
            user=user,
            model=model,
            bucket_seconds=bucket_seconds,
            max_points=max_points,
        )
        payload["filters"] = {
            key: value
            for key, value in (("app", app), ("user", user), ("model", model))
            if value is not None
        }
        payload["request_id"] = _request_id(request)
        return ModelSeriesResponse(**payload)

    @application.get("/v1/governance/export.csv")
    def governance_export(
        request: Request,
        tenant: Optional[str] = None,
        window_seconds: Optional[float] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        limit: Optional[int] = None,
    ):
        """Redacted, formula-safe CSV export of the governance run window (#312)."""
        history, error = _history(request)
        if error is not None:
            return error
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        window, window_error = _resolve_window(
            request, history, window_seconds, since, until
        )
        if window_error is not None:
            return window_error
        rows = history.export_rows(
            scope,
            since=window["since"],
            until=window["until"],
            app=app,
            user=user,
            model=model,
            limit=limit,
        )
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=list(_CSV_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)
        return Response(
            content=buffer.getvalue(),
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="governance-export.csv"',
                "X-Request-ID": _request_id(request),
            },
        )

    @application.get("/v1/eval/trends", response_model=EvalTrendsResponse)
    def eval_trends_endpoint(
        request: Request,
        tenant: Optional[str] = None,
        evaluator: Optional[str] = None,
        dataset: Optional[str] = None,
        metric: Optional[str] = None,
        limit: int = 100,
    ):
        store, error = _eval_trends(request)
        if error is not None:
            return error
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        payload = store.trends(
            tenant=scope, evaluator=evaluator, dataset=dataset, metric=metric, limit=limit
        )
        payload["request_id"] = _request_id(request)
        return EvalTrendsResponse(**payload)

    @application.get("/v1/eval/alerts", response_model=EvalAlertsResponse)
    def eval_alerts_endpoint(request: Request, tenant: Optional[str] = None):
        store, error = _eval_trends(request)
        if error is not None:
            return error
        scope, scope_error = _tenant_scope(request, tenant)
        if scope_error is not None:
            return scope_error
        payload = store.alerts(tenant=scope)
        payload["request_id"] = _request_id(request)
        return EvalAlertsResponse(**payload)

    @application.get("/metrics")
    def prometheus_metrics(request: Request):
        """Prometheus text exposition (issue #44).

        Requires the optional ``prometheus-client`` extra; when it is absent the
        endpoint returns a 503 envelope explaining how to enable it.
        """
        telemetry = getattr(request.app.state, "telemetry", None)
        if telemetry is None or not telemetry.is_available():
            return JSONResponse(
                status_code=503,
                content=error_envelope(
                    "Prometheus metrics are unavailable; install the "
                    "'observability' extra (pip install -e \".[observability]\").",
                    FailureType.NOT_READY.value,
                    ["prometheus_not_installed"],
                    _request_id(request),
                ),
            )
        payload, content_type = telemetry.render()
        return Response(content=payload, media_type=content_type)
