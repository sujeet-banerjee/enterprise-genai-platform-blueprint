"""Build and expose typed repositories from persistence config (#297)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config.validator import load_and_validate
from core.repositories.base import DEFAULT_SCHEMA_VERSION, TypedRepository
from core.repositories.namespaces import resolve_namespaces
from core.services.base_store import BaseStore, build_store
from core.services.store_backends import MemoryStore

MODES = ("shared", "namespaced")


@dataclass
class RepositorySet:
    repositories: Dict[str, TypedRepository]
    stores: List[BaseStore]
    enabled: bool
    mode: str
    schema_version: int

    def get(self, name: str) -> TypedRepository:
        try:
            return self.repositories[name]
        except KeyError:
            raise KeyError(f"Unknown repository: {name}") from None

    def __getattr__(self, name: str) -> TypedRepository:
        repositories = self.__dict__.get("repositories", {})
        if name in repositories:
            return repositories[name]
        raise AttributeError(name)

    def health(self) -> Dict[str, Any]:
        return {
            "status": "ok",
            "enabled": self.enabled,
            "mode": self.mode,
            "schema_version": self.schema_version,
            "repositories": {
                name: repository.health()
                for name, repository in self.repositories.items()
            },
        }


def build_repositories(
    config_path: Optional[str] = None,
    *,
    store: Optional[BaseStore] = None,
    redactor: Any = None,
) -> RepositorySet:
    path = Path(config_path).resolve() if config_path is not None else None
    config = load_and_validate(path, kind="persistence") if path is not None else {}
    settings = config.get("repositories") or {}
    enabled = bool(settings.get("enabled", False))
    mode = str(settings.get("mode", "shared")).strip().lower()
    if mode not in MODES:
        raise ValueError(f"Unknown repository mode: {mode}")
    schema_version = int(settings.get("schema_version", DEFAULT_SCHEMA_VERSION))
    ttl_seconds = settings.get("ttl_seconds")
    if ttl_seconds is not None:
        ttl_seconds = float(ttl_seconds)
    max_page_size = int(settings.get("max_page_size", 500))
    list_limit = int(settings.get("list_limit", 10000))
    namespaces = resolve_namespaces(settings.get("namespaces"))

    base_store = store or build_store(config_path=str(path) if path else None)
    backend = str(base_store.health().get("backend", "")).lower()
    split_stores = enabled and mode == "namespaced" and backend == "memory"
    max_entries = int(config.get("max_entries") or config.get("max_runs") or 1000)

    repositories: Dict[str, TypedRepository] = {}
    stores: List[BaseStore] = []
    for name, namespace in namespaces.items():
        repository_store: BaseStore
        if split_stores:
            repository_store = MemoryStore(max_entries=max_entries)
            stores.append(repository_store)
        else:
            repository_store = base_store
        repositories[name] = TypedRepository(
            repository_store,
            namespace,
            schema_version=schema_version,
            ttl_seconds=ttl_seconds,
            redactor=redactor,
            list_limit=list_limit,
            max_page_size=max_page_size,
        )
    if not split_stores:
        stores = [base_store]
    unique_stores = list(dict.fromkeys(stores))
    return RepositorySet(
        repositories=repositories,
        stores=unique_stores,
        enabled=enabled,
        mode=mode,
        schema_version=schema_version,
    )
