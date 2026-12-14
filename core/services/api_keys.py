"""Per-tenant API keys with digest-only persistence (issue #300)."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.repositories.base import TypedRepository

_TENANT_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_DEFAULT_SECRET_ENV = "GENAI_API_KEYS_HMAC_SECRET"
_DEFAULT_PREFIX = "gak_"


@dataclass(frozen=True)
class ApiKeySettings:
    enabled: bool = False
    hmac_secret_env: str = _DEFAULT_SECRET_ENV
    key_prefix: str = _DEFAULT_PREFIX
    default_roles: Tuple[str, ...] = ()
    max_page_size: int = 100

    @classmethod
    def from_config(cls, config: Optional[Dict[str, Any]]) -> "ApiKeySettings":
        section = (config or {}).get("api_keys") or {}
        if not isinstance(section, dict):
            section = {}
        roles = section.get("default_roles") or []
        if isinstance(roles, str):
            roles = [roles]
        return cls(
            enabled=bool(section.get("enabled", False)),
            hmac_secret_env=str(section.get("hmac_secret_env") or _DEFAULT_SECRET_ENV),
            key_prefix=str(section.get("key_prefix") or _DEFAULT_PREFIX),
            default_roles=tuple(str(role) for role in roles if role),
            max_page_size=int(section.get("max_page_size") or 100),
        )


class ApiKeyError(RuntimeError):
    def __init__(self, message: str, *, code: str, tags: Optional[Sequence[str]] = None):
        super().__init__(message)
        self.code = code
        self.failure_tags = list(tags or [f"api_key_{code}"])


class TenantApiKeyService:
    def __init__(
        self,
        repository: Optional[TypedRepository],
        settings: Optional[ApiKeySettings] = None,
        *,
        access: Any = None,
        clock: Optional[Any] = None,
    ) -> None:
        self.settings = settings or ApiKeySettings()
        self.repository = repository
        self.access = access
        self.clock = clock or time.time
        self._secret: Optional[str] = None
        if self.settings.enabled:
            if repository is None:
                raise ValueError("tenant API keys require typed repositories")
            self._secret = os.environ.get(self.settings.hmac_secret_env, "")
            if not self._secret:
                raise ValueError(
                    f"Missing API key HMAC secret: set {self.settings.hmac_secret_env}"
                )

    @property
    def enabled(self) -> bool:
        return self.settings.enabled and self.repository is not None

    def _now(self) -> float:
        return float(self.clock())

    def _digest(self, raw_key: str) -> str:
        if not self._secret:
            raise ValueError("API key HMAC secret is not configured")
        return hmac.new(
            self._secret.encode("utf-8"), raw_key.encode("utf-8"), hashlib.sha256
        ).hexdigest()

    def _repository(self) -> TypedRepository:
        if self.repository is None:
            raise ValueError("tenant API keys are not configured")
        return self.repository

    @staticmethod
    def _validate_tenant(tenant_id: str) -> str:
        value = str(tenant_id).strip()
        if not _TENANT_ID.match(value):
            raise ValueError("invalid tenant id")
        return value

    def _role_capabilities(self, role: str) -> set[str]:
        if self.access is None:
            return set()
        return set(str(item) for item in self.access.capabilities(role))

    def _owner_capabilities(self, owner_role: str) -> set[str]:
        if self.access is not None and self.access.enabled:
            return self._role_capabilities(owner_role)
        return {
            "query",
            "batch",
            "evaluate",
            "experiment",
            "rebuild",
            "introspect",
            "governance",
            "audit",
            "approve",
        }

    def _resolve_scope(
        self,
        roles: Optional[Sequence[str]],
        capabilities: Optional[Sequence[str]],
        owner_role: str,
    ) -> Tuple[List[str], List[str]]:
        requested_roles = [str(role) for role in (roles or []) if role]
        if not requested_roles:
            requested_roles = list(self.settings.default_roles)
        if not requested_roles and self.access is not None:
            requested_roles = [self.access.default_role]
        allowed = self._owner_capabilities(owner_role)
        if self.access is not None and self.access.enabled:
            known = set(getattr(self.access, "roles", {}) or {})
            unknown = [role for role in requested_roles if role not in known]
            if unknown:
                raise ValueError(f"unknown role: {unknown[0]}")
        role_caps: set[str] = set()
        for role in requested_roles:
            role_caps.update(self._role_capabilities(role))
        if role_caps and not role_caps.issubset(allowed):
            raise ValueError("role capabilities exceed owner permissions")
        if capabilities is not None:
            requested_caps = {str(item) for item in capabilities if item}
            if not requested_caps.issubset(allowed):
                raise ValueError("requested capabilities exceed owner permissions")
            effective = requested_caps & (role_caps or allowed)
        else:
            effective = role_caps or allowed
        return sorted(set(requested_roles)), sorted(effective)

    @staticmethod
    def _expires_at(value: Any) -> Optional[float]:
        if value is None or value == "":
            return None
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("expires_at must be a numeric timestamp") from exc

    def _new_secret(self) -> Tuple[str, str, str]:
        raw = f"{self.settings.key_prefix}{secrets.token_urlsafe(32)}"
        return raw, raw[:12], self._digest(raw)

    @staticmethod
    def _public(record: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(record.get("data") or {})
        keys = (
            "key_id",
            "tenant",
            "org",
            "name",
            "visible_prefix",
            "roles",
            "capabilities",
            "status",
            "created_at",
            "created_by",
            "created_by_role",
            "expires_at",
            "last_used_at",
            "rotated_at",
            "rotation_count",
            "revoked_at",
            "revoked_by",
        )
        return {key: data.get(key) for key in keys if key in data}

    def _get(self, tenant_id: str, key_id: str) -> Dict[str, Any]:
        record = self._repository().get(key_id, tenant=self._validate_tenant(tenant_id))
        if record is None:
            raise ApiKeyError("API key not found.", code="not_found")
        return record

    def create(
        self,
        tenant_id: str,
        name: str,
        *,
        roles: Optional[Sequence[str]] = None,
        capabilities: Optional[Sequence[str]] = None,
        org: Optional[str] = None,
        workspace: Optional[str] = None,
        app: Optional[str] = None,
        expires_at: Any = None,
        created_by: Optional[str] = None,
        created_by_role: str = "admin",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Dict[str, Any], str]:
        tenant = self._validate_tenant(tenant_id)
        safe_roles, safe_caps = self._resolve_scope(roles, capabilities, created_by_role)
        raw, prefix, digest = self._new_secret()
        now = self._now()
        key_id = secrets.token_hex(12)
        data: Dict[str, Any] = {
            "key_id": key_id,
            "tenant": tenant,
            "org": org,
            "name": str(name or "api-key"),
            "visible_prefix": prefix,
            "digest": digest,
            "digest_algorithm": "hmac-sha256",
            "roles": safe_roles,
            "capabilities": safe_caps,
            "status": "active",
            "created_at": now,
            "created_by": created_by,
            "created_by_role": created_by_role,
            "expires_at": self._expires_at(expires_at),
            "last_used_at": None,
            "rotated_at": None,
            "rotation_count": 0,
            "revoked_at": None,
            "revoked_by": None,
        }
        record = self._repository().put(
            key_id,
            data,
            tenant=tenant,
            org=org,
            owner=created_by,
            workspace=workspace,
            app=app,
            metadata=metadata or {},
        )
        return self._public(record), raw

    def list(self, tenant_id: str) -> List[Dict[str, Any]]:
        page = self._repository().list(
            tenant=self._validate_tenant(tenant_id),
            sort_by="created_at",
            order="desc",
            page=1,
            page_size=self.settings.max_page_size,
        )
        return [self._public(item) for item in page.items]

    def get(self, tenant_id: str, key_id: str) -> Dict[str, Any]:
        return self._public(self._get(tenant_id, key_id))

    def rotate(
        self,
        tenant_id: str,
        key_id: str,
        *,
        roles: Optional[Sequence[str]] = None,
        capabilities: Optional[Sequence[str]] = None,
        expires_at: Any = None,
        rotated_by: Optional[str] = None,
        rotated_by_role: str = "admin",
    ) -> Tuple[Dict[str, Any], str]:
        record = self._get(tenant_id, key_id)
        data = dict(record.get("data") or {})
        if data.get("status") != "active":
            raise ApiKeyError("API key is not active.", code="invalid_state")
        safe_roles, safe_caps = self._resolve_scope(
            roles if roles is not None else data.get("roles"),
            capabilities if capabilities is not None else data.get("capabilities"),
            rotated_by_role,
        )
        raw, prefix, digest = self._new_secret()
        patch: Dict[str, Any] = {
            "visible_prefix": prefix,
            "digest": digest,
            "roles": safe_roles,
            "capabilities": safe_caps,
            "rotated_at": self._now(),
            "rotation_count": int(data.get("rotation_count") or 0) + 1,
        }
        if expires_at is not None:
            patch["expires_at"] = self._expires_at(expires_at)
        updated = self._repository().update(
            str(record.get("id") or data.get("key_id")),
            patch,
            tenant=self._validate_tenant(tenant_id),
            org=record.get("org"),
            owner=record.get("owner"),
            workspace=record.get("workspace"),
            app=record.get("app"),
        )
        if updated is None:
            raise ApiKeyError("API key not found.", code="not_found")
        return self._public(updated), raw

    def revoke(
        self, tenant_id: str, key_id: str, *, revoked_by: Optional[str] = None
    ) -> Dict[str, Any]:
        record = self._get(tenant_id, key_id)
        updated = self._repository().update(
            str(record.get("id") or (record.get("data") or {}).get("key_id")),
            {"status": "revoked", "revoked_at": self._now(), "revoked_by": revoked_by},
            tenant=self._validate_tenant(tenant_id),
            org=record.get("org"),
            owner=record.get("owner"),
            workspace=record.get("workspace"),
            app=record.get("app"),
        )
        if updated is None:
            raise ApiKeyError("API key not found.", code="not_found")
        return self._public(updated)

    def authenticate(self, raw_key: Optional[str]) -> Optional[Dict[str, Any]]:
        if not self.enabled or not raw_key:
            return None
        digest = self._digest(raw_key)
        page = 1
        while True:
            result = self._repository().list(
                page=page, page_size=self.settings.max_page_size
            )
            for record in result.items:
                data = record.get("data") or {}
                stored = str(data.get("digest") or "")
                if not hmac.compare_digest(stored, digest):
                    continue
                if data.get("status") == "revoked":
                    raise ApiKeyError("API key has been revoked.", code="revoked")
                expires_at = data.get("expires_at")
                if expires_at is not None:
                    try:
                        expired = float(expires_at) <= self._now()
                    except (TypeError, ValueError):
                        expired = False
                    if expired:
                        raise ApiKeyError("API key has expired.", code="expired")
                self._repository().update(
                    str(record.get("id") or data.get("key_id")),
                    {"last_used_at": self._now()},
                    tenant=record.get("tenant"),
                    org=record.get("org"),
                    owner=record.get("owner"),
                    workspace=record.get("workspace"),
                    app=record.get("app"),
                )
                return self._public(record)
            if not result.has_more:
                return None
            page += 1

    def role_for(self, record: Dict[str, Any]) -> str:
        roles = record.get("roles") or []
        if roles:
            return str(roles[0])
        if self.access is not None:
            return self.access.default_role
        return "admin"

    def capabilities_for(self, record: Dict[str, Any]) -> List[str]:
        capabilities = {str(item) for item in (record.get("capabilities") or [])}
        role_caps = self._role_capabilities(self.role_for(record))
        capabilities |= role_caps
        owner_caps = self._owner_capabilities(str(record.get("created_by_role") or "admin"))
        if owner_caps:
            capabilities &= owner_caps
        return sorted(capabilities)
