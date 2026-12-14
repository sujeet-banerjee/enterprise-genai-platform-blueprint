"""Typed persistence repositories over ``BaseStore`` (issue #297)."""

from core.repositories.base import RepositoryPage, TypedRepository
from core.repositories.bundle import RepositorySet, build_repositories
from core.repositories.namespaces import (
    DEFAULT_NAMESPACES,
    repository_key,
    resolve_namespaces,
)

__all__ = [
    "DEFAULT_NAMESPACES",
    "RepositoryPage",
    "RepositorySet",
    "TypedRepository",
    "build_repositories",
    "repository_key",
    "resolve_namespaces",
]
