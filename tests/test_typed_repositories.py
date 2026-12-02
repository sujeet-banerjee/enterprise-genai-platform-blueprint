"""Tests for typed persistence repositories (issue #297)."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import create_app
from core.config.schema import RepositoriesConfig
from core.config.validator import ConfigValidationError, load_and_validate
from core.repositories import (
    DEFAULT_NAMESPACES,
    TypedRepository,
    build_repositories,
    repository_key,
)
from core.services.backup_restore import export_store, restore_store
from core.services.store_backends import MemoryStore, SQLiteStore

REPO_BASE = Path(__file__).resolve().parents[1]


class _CanonicalStore(MemoryStore):
    def set(
        self,
        key: str,
        value: Dict[str, Any],
        ttl_seconds: Optional[float] = None,
    ) -> None:
        canonical = dict(value)
        canonical["canonical"] = True
        super().set(key, canonical, ttl_seconds=ttl_seconds)


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _repo(store: Any, namespace: str = "operations", **kwargs: Any) -> TypedRepository:
    return TypedRepository(store, namespace, **kwargs)


def test_namespace_key_conventions():
    assert DEFAULT_NAMESPACES["runs"] == "runs:run"
    assert DEFAULT_NAMESPACES["traces"] == "runs:trace"
    assert DEFAULT_NAMESPACES["flagged_runs"] == "flagged:run"
    assert DEFAULT_NAMESPACES["identity_memberships"] == "identity:membership"
    assert repository_key("rbac:apikey", "digest") == "rbac:apikey:digest"


def test_put_get_update_delete_roundtrip():
    repo = _repo(MemoryStore())
    created = repo.put("op-1", {"status": "queued"}, tenant="t1", owner="alice")
    assert created["key"] == "operations:op-1"
    assert created["id"] == "op-1"
    assert created["schema_version"] == 1
    assert created["created_at"] == created["updated_at"]
    assert created["data"] == {"status": "queued"}
    updated = repo.update("op-1", {"status": "running"})
    assert updated is not None
    assert updated["data"]["status"] == "running"
    assert repo.delete("op-1", tenant="t1", owner="alice") is True
    assert repo.get("op-1") is None


def test_tenant_and_owner_scope_is_enforced():
    repo = _repo(MemoryStore())
    repo.put("op-1", {"status": "queued"}, tenant="t1", owner="alice")
    assert repo.get("op-1", tenant="t1") is not None
    assert repo.get("op-1", tenant="t2") is None
    assert repo.get("op-1", tenant="t1", owner="bob") is None
    assert repo.delete("op-1", tenant="t2") is False


def test_namespace_isolation_on_shared_store():
    store = MemoryStore()
    operations = _repo(store, "operations")
    approvals = _repo(store, "approvals")
    operations.put("1", {"kind": "operation"})
    approvals.put("1", {"kind": "approval"})
    assert operations.get("1")["data"]["kind"] == "operation"
    assert approvals.get("1")["data"]["kind"] == "approval"
    assert len(store.list(prefix="operations:")) == 1
    assert len(store.list(prefix="approvals:")) == 1


def test_ttl_expires_repository_record():
    now = [100.0]
    repo = _repo(
        MemoryStore(),
        "ephemeral",
        ttl_seconds=5,
        clock=lambda: now[0],
    )
    record = repo.put("temp", {"status": "queued"})
    assert record["ttl_seconds"] == 5
    assert record["expires_at"] == 105
    assert repo.get("temp") is not None
    now[0] = 105
    assert repo.get("temp") is None


def test_memory_and_sqlite_repositories_are_parity(tmp_path):
    stores = [MemoryStore(), SQLiteStore(path=tmp_path / "repos.db")]
    for store in stores:
        repo = _repo(store, "parity")
        repo.put("p1", {"status": "running"}, tenant="t1", owner="alice")
        page = repo.list(tenant="t1", owner="alice")
        assert page.total == 1
        assert page.items[0]["data"]["status"] == "running"


def test_list_filters_sorts_and_paginates_deterministically():
    counter = itertools.count(1)
    repo = _repo(
        MemoryStore(),
        "operations",
        clock=lambda: float(next(counter)),
        sortable_fields=("created_at", "updated_at", "id", "status"),
    )
    for identifier in ("c", "a", "b"):
        repo.put(identifier, {"status": "queued"}, tenant="t1")
    first = repo.list(tenant="t1", sort_by="id", page=1, page_size=2)
    second = repo.list(tenant="t1", sort_by="id", page=2, page_size=2)
    assert [item["id"] for item in first.items] == ["a", "b"]
    assert [item["id"] for item in second.items] == ["c"]
    assert first.total == 3
    assert first.has_more is True
    assert second.has_more is False
    reverse = repo.list(tenant="t1", sort_by="id", order="desc", page_size=3)
    assert [item["id"] for item in reverse.items] == ["c", "b", "a"]
    filtered = repo.list(tenant="t1", filters={"status": "queued"})
    assert filtered.total == 3


def test_list_rejects_invalid_arguments():
    repo = _repo(MemoryStore())
    with pytest.raises(ValueError):
        repo.list(sort_by="unknown")
    with pytest.raises(ValueError):
        repo.list(order="sideways")
    with pytest.raises(ValueError):
        repo.list(page=0)
    with pytest.raises(ValueError):
        repo.list(page_size=1000)


def test_put_returns_store_authoritative_record():
    repo = _repo(_CanonicalStore())
    record = repo.put("op-1", {"status": "queued"})
    assert record["canonical"] is True
    assert repo.get("op-1")["canonical"] is True


def test_key_stored_in_value_survives_backup_restore(tmp_path):
    store = MemoryStore()
    repo = _repo(store, "operations")
    repo.put("op-1", {"status": "queued"}, tenant="t1")
    backup = tmp_path / "backup.json"
    export_store(store, backup)
    restored = MemoryStore()
    assert restore_store(restored, backup)["restored"] == 1
    assert restored.get("operations:op-1")["key"] == "operations:op-1"


def test_redaction_masks_secret_like_metadata():
    repo = _repo(MemoryStore(), "operations")
    record = repo.put(
        "op-1",
        {"status": "queued"},
        metadata={"api_key": "sk-secret", "request_id": "r-1"},
    )
    assert record["metadata"]["api_key"] == "[REDACTED]"
    assert record["metadata"]["request_id"] == "r-1"


def test_repository_health_reports_namespace():
    health = _repo(MemoryStore(), "approvals").health()
    assert health["status"] == "ok"
    assert health["namespace"] == "approvals"
    assert health["entries"] == 0


def test_repository_mode_rejects_unknown_value(tmp_path):
    valid = _write(tmp_path / "valid.yaml", "backend: memory\n")
    bad = _write(
        tmp_path / "bad.yaml",
        "backend: memory\nrepositories:\n  mode: bogus\n",
    )
    assert load_and_validate(valid, kind="persistence")["backend"] == "memory"
    with pytest.raises(ConfigValidationError):
        load_and_validate(bad, kind="persistence")
    with pytest.raises(ValidationError):
        RepositoriesConfig(mode="bogus")


def test_build_repositories_namespaced_memory_uses_separate_stores(tmp_path):
    config = _write(
        tmp_path / "persistence.yaml",
        "backend: memory\nrepositories:\n  enabled: true\n  mode: namespaced\n",
    )
    bundle = build_repositories(config_path=str(config), store=MemoryStore())
    assert bundle.enabled is True
    assert bundle.mode == "namespaced"
    assert bundle.operations.store is not bundle.approvals.store
    assert len(bundle.stores) == len(DEFAULT_NAMESPACES)


def test_build_repositories_shared_mode_reuses_store(tmp_path):
    config = _write(
        tmp_path / "persistence.yaml",
        "backend: memory\nrepositories:\n  enabled: true\n  mode: shared\n",
    )
    store = MemoryStore()
    bundle = build_repositories(config_path=str(config), store=store)
    assert bundle.operations.store is store
    assert bundle.approvals.store is store
    assert bundle.stores == [store]


def test_ready_exposes_repository_health(tmp_path):
    persistence = _write(
        tmp_path / "persistence.yaml",
        "backend: memory\nrepositories:\n  enabled: true\n  mode: namespaced\n",
    )
    app = create_app(
        models_config_path=REPO_BASE / "config" / "models.yaml",
        prompt_config_path=REPO_BASE / "config" / "prompt_config.yaml",
        retrieval_config_path=REPO_BASE / "config" / "retrieval.yaml",
        persistence_config_path=persistence,
        pipeline_builder=lambda **_ignored: object(),
    )
    with TestClient(app) as client:
        body = client.get("/ready").json()
    assert body["status"] == "ready"
    assert body["repositories"]["status"] == "ok"
    assert body["repositories"]["mode"] == "namespaced"
    assert body["repositories"]["repositories"]["operations"]["status"] == "ok"
