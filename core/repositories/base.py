"""Typed repository envelope over ``BaseStore`` (issue #297)."""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass
from functools import cmp_to_key
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.repositories.namespaces import repository_key
from core.services.base_store import BaseStore

DEFAULT_SCHEMA_VERSION = 1
DEFAULT_SORT_FIELDS: Tuple[str, ...] = (
    "created_at",
    "updated_at",
    "id",
    "key",
)
_SECRET_MARKERS: Tuple[str, ...] = (
    "password",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "credential",
)


def _is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SECRET_MARKERS)


def _mask_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if _is_secret_key(str(key)) else _mask_secrets(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_mask_secrets(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_mask_secrets(item) for item in value)
    return value


def _redact(value: Any, redactor: Any) -> Any:
    safe = copy.deepcopy(value)
    if redactor is None:
        return _mask_secrets(safe)
    if hasattr(redactor, "redact_obj"):
        try:
            result = redactor.redact_obj(safe)
        except Exception:
            result = _mask_secrets(safe)
    elif callable(redactor):
        try:
            result = redactor(safe)
        except Exception:
            result = _mask_secrets(safe)
    else:
        result = _mask_secrets(safe)
    return safe if result is None else result


def _compare_values(left: Any, right: Any) -> int:
    if left is None and right is None:
        return 0
    if left is None:
        return -1
    if right is None:
        return 1
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return (left > right) - (left < right)
    left_text = str(left)
    right_text = str(right)
    return (left_text > right_text) - (left_text < right_text)


@dataclass
class RepositoryPage:
    items: List[Dict[str, Any]]
    total: int
    page: int
    page_size: int
    has_more: bool


class TypedRepository:
    def __init__(
        self,
        store: BaseStore,
        namespace: str,
        *,
        schema_version: int = DEFAULT_SCHEMA_VERSION,
        ttl_seconds: Optional[float] = None,
        redactor: Any = None,
        clock: Optional[Callable[[], float]] = None,
        list_limit: int = 10000,
        max_page_size: int = 500,
        sortable_fields: Optional[Sequence[str]] = None,
    ) -> None:
        if not namespace or not namespace.strip():
            raise ValueError("repository namespace cannot be empty")
        if schema_version < 1:
            raise ValueError("schema_version must be >= 1")
        if ttl_seconds is not None and ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be > 0 when provided")
        if list_limit < 1 or max_page_size < 1:
            raise ValueError("list_limit and max_page_size must be >= 1")
        self.store = store
        self.namespace = namespace.strip()
        self.schema_version = int(schema_version)
        self.default_ttl_seconds = ttl_seconds
        self.redactor = redactor
        self.clock = clock or time.time
        self.list_limit = int(list_limit)
        self.max_page_size = int(max_page_size)
        self.sortable_fields = tuple(sortable_fields or DEFAULT_SORT_FIELDS)

    @property
    def key_prefix(self) -> str:
        return f"{self.namespace}:"

    def key(self, identifier: object) -> str:
        return repository_key(self.namespace, identifier)

    def _now(self) -> float:
        return float(self.clock())

    def _ttl(self, ttl_seconds: Optional[float]) -> Optional[float]:
        value = self.default_ttl_seconds if ttl_seconds is None else ttl_seconds
        if value is None or value <= 0:
            return None
        return float(value)

    def _read(self, key: str) -> Optional[Dict[str, Any]]:
        record = self.store.get(key)
        if not isinstance(record, dict):
            return None
        record.setdefault("key", key)
        version = int(record.get("schema_version", self.schema_version))
        if version > self.schema_version:
            raise ValueError(
                f"Unsupported repository schema version {version} for {key}"
            )
        expires_at = record.get("expires_at")
        if expires_at is not None:
            try:
                expired = float(expires_at) <= self._now()
            except (TypeError, ValueError):
                expired = False
            if expired:
                self.store.delete(key)
                return None
        return record

    @staticmethod
    def _visible(
        record: Dict[str, Any],
        tenant: Optional[str],
        org: Optional[str],
        owner: Optional[str],
        workspace: Optional[str],
        app: Optional[str],
    ) -> bool:
        expected = {
            "tenant": tenant,
            "org": org,
            "owner": owner,
            "workspace": workspace,
            "app": app,
        }
        for field, value in expected.items():
            if value is not None and record.get(field) != value:
                return False
        return True

    @staticmethod
    def _field_value(record: Dict[str, Any], field: str) -> Any:
        if field in record:
            return record.get(field)
        data = record.get("data")
        if isinstance(data, dict):
            return data.get(field)
        return None

    def put(
        self,
        identifier: object,
        data: Dict[str, Any],
        *,
        tenant: Optional[str] = None,
        org: Optional[str] = None,
        owner: Optional[str] = None,
        workspace: Optional[str] = None,
        app: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        ttl_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        key = self.key(identifier)
        existing = self._read(key)
        now = self._now()
        ttl = self._ttl(ttl_seconds)
        envelope: Dict[str, Any] = {
            "key": key,
            "namespace": self.namespace,
            "id": str(identifier),
            "schema_version": self.schema_version,
            "created_at": (existing or {}).get("created_at", now),
            "updated_at": now,
            "tenant": tenant if tenant is not None else (existing or {}).get("tenant"),
            "org": org if org is not None else (existing or {}).get("org"),
            "owner": owner if owner is not None else (existing or {}).get("owner"),
            "workspace": workspace
            if workspace is not None
            else (existing or {}).get("workspace"),
            "app": app if app is not None else (existing or {}).get("app"),
            "ttl_seconds": ttl,
            "expires_at": now + ttl if ttl is not None else None,
            "data": _redact(data or {}, self.redactor),
            "metadata": _redact(metadata or {}, self.redactor),
        }
        self.store.set(key, envelope, ttl_seconds=ttl)
        stored = self._read(key)
        if stored is None:
            raise RuntimeError(f"repository write was not persisted: {key}")
        return stored

    def get(
        self,
        identifier: object,
        *,
        tenant: Optional[str] = None,
        org: Optional[str] = None,
        owner: Optional[str] = None,
        workspace: Optional[str] = None,
        app: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        record = self._read(self.key(identifier))
        if record is None:
            return None
        if not self._visible(record, tenant, org, owner, workspace, app):
            return None
        return record

    def update(
        self,
        identifier: object,
        patch: Dict[str, Any],
        *,
        tenant: Optional[str] = None,
        org: Optional[str] = None,
        owner: Optional[str] = None,
        workspace: Optional[str] = None,
        app: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        current = self.get(
            identifier,
            tenant=tenant,
            org=org,
            owner=owner,
            workspace=workspace,
            app=app,
        )
        if current is None:
            return None
        data = copy.deepcopy(current.get("data") or {})
        if not isinstance(data, dict):
            data = {}
        data.update(patch or {})
        return self.put(
            identifier,
            data,
            tenant=tenant if tenant is not None else current.get("tenant"),
            org=org if org is not None else current.get("org"),
            owner=owner if owner is not None else current.get("owner"),
            workspace=workspace
            if workspace is not None
            else current.get("workspace"),
            app=app if app is not None else current.get("app"),
            metadata=current.get("metadata"),
            ttl_seconds=current.get("ttl_seconds"),
        )

    def delete(
        self,
        identifier: object,
        *,
        tenant: Optional[str] = None,
        org: Optional[str] = None,
        owner: Optional[str] = None,
        workspace: Optional[str] = None,
        app: Optional[str] = None,
    ) -> bool:
        record = self.get(
            identifier,
            tenant=tenant,
            org=org,
            owner=owner,
            workspace=workspace,
            app=app,
        )
        if record is None:
            return False
        self.store.delete(record["key"])
        return True

    def list(
        self,
        *,
        tenant: Optional[str] = None,
        org: Optional[str] = None,
        owner: Optional[str] = None,
        workspace: Optional[str] = None,
        app: Optional[str] = None,
        filters: Optional[Dict[str, Any]] = None,
        created_after: Optional[Any] = None,
        updated_after: Optional[Any] = None,
        sort_by: str = "updated_at",
        order: str = "asc",
        page: int = 1,
        page_size: int = 100,
    ) -> RepositoryPage:
        if sort_by not in self.sortable_fields:
            raise ValueError(f"Unsupported sort_by: {sort_by}")
        if order not in ("asc", "desc"):
            raise ValueError("order must be 'asc' or 'desc'")
        if page < 1 or page_size < 1 or page_size > self.max_page_size:
            raise ValueError("invalid page or page_size")
        items: List[Dict[str, Any]] = []
        for candidate in self.store.list(prefix=self.key_prefix, limit=self.list_limit):
            if not isinstance(candidate, dict):
                continue
            key = candidate.get("key") or self.key(candidate.get("id", ""))
            record = self._read(key)
            if record is None:
                continue
            if not self._visible(record, tenant, org, owner, workspace, app):
                continue
            if created_after is not None:
                if _compare_values(record.get("created_at"), created_after) < 0:
                    continue
            if updated_after is not None:
                if _compare_values(record.get("updated_at"), updated_after) < 0:
                    continue
            if filters and not all(
                (
                    self._field_value(record, field) in expected
                    if isinstance(expected, (list, tuple, set))
                    else self._field_value(record, field) == expected
                )
                for field, expected in filters.items()
            ):
                continue
            items.append(record)

        def compare(left: Dict[str, Any], right: Dict[str, Any]) -> int:
            primary = _compare_values(
                self._field_value(left, sort_by),
                self._field_value(right, sort_by),
            )
            result = primary if primary != 0 else _compare_values(
                left.get("key"), right.get("key")
            )
            return -result if order == "desc" else result

        items.sort(key=cmp_to_key(compare))
        total = len(items)
        start = (page - 1) * page_size
        page_items = items[start : start + page_size]
        return RepositoryPage(
            items=page_items,
            total=total,
            page=page,
            page_size=page_size,
            has_more=start + page_size < total,
        )

    def health(self) -> Dict[str, Any]:
        entries = self.store.list(prefix=self.key_prefix, limit=self.list_limit)
        return {
            "status": "ok",
            "namespace": self.namespace,
            "schema_version": self.schema_version,
            "entries": len(entries),
            "default_ttl_seconds": self.default_ttl_seconds,
        }
