"""Config-driven third-party identity provider registry (issue #299)."""

from __future__ import annotations

import copy
import hashlib
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.config.secrets import find_secret_refs, resolve_secrets
from core.services.identity import (
    DEFAULT_ROLE,
    IdentityResolver,
    JwtVerifier,
    ScimDirectory,
    ScimUser,
)

_PROVIDER_ID = re.compile(r"^[A-Za-z0-9_.:-]+$")
_SNAPSHOT_ID = "registry"
_TOKEN_PREFIX = "scim-token:"
_SENSITIVE_KEYS = {
    "secret",
    "client_secret",
    "token",
    "tokens",
    "api_key",
    "password",
    "private_key",
    "credential",
    "credentials",
}

BUILTIN_PRESETS: Dict[str, Dict[str, Any]] = {
    "generic": {
        "claims": {
            "subject": "sub",
            "groups": "groups",
            "role": "role",
            "tenant": "tenant",
            "workspace": "workspace",
            "app": "app",
            "email": "email",
            "cost_center": "cost_center",
        }
    },
    "keycloak": {
        "claims": {
            "subject": "sub",
            "groups": "realm_access.roles",
            "role": "role",
            "tenant": "tenant",
            "workspace": "workspace",
            "app": "app",
            "email": "preferred_username",
            "cost_center": "cost_center",
        }
    },
    "okta": {
        "claims": {
            "subject": "sub",
            "groups": "groups",
            "role": "role",
            "tenant": "tenant",
            "workspace": "workspace",
            "app": "app",
            "email": "email",
            "cost_center": "cost_center",
        }
    },
    "azure_ad": {
        "claims": {
            "subject": "oid",
            "groups": "roles",
            "role": "role",
            "tenant": "tid",
            "workspace": "workspace",
            "app": "app",
            "email": "preferred_username",
            "cost_center": "cost_center",
        }
    },
    "google": {
        "claims": {
            "subject": "sub",
            "groups": "groups",
            "role": "role",
            "tenant": "hd",
            "workspace": "workspace",
            "app": "app",
            "email": "email",
            "cost_center": "cost_center",
        }
    },
    "saml_bridge": {
        "claims": {
            "subject": "sub",
            "groups": "groups",
            "role": "role",
            "tenant": "tenant",
            "workspace": "workspace",
            "app": "app",
            "email": "email",
            "cost_center": "cost_center",
        }
    },
}

SUPPORTED_TYPES = {"oidc", "scim", "saml_bridge"}


class AuthProviderError(ValueError):
    def __init__(self, message: str, *, reason: str = "invalid_provider"):
        super().__init__(message)
        self.reason = reason
        self.failure_tags = [f"auth_provider_{reason}"]


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _is_secret_ref(value: Any) -> bool:
    return isinstance(value, str) and bool(list(find_secret_refs(value)))


def _sanitize(value: Any, *, display: bool) -> Any:
    if isinstance(value, dict):
        sanitized: Dict[str, Any] = {}
        for key, item in value.items():
            name = str(key).lower()
            if name in _SENSITIVE_KEYS:
                if not display and _is_secret_ref(item):
                    sanitized[str(key)] = item
                else:
                    sanitized[str(key)] = "[REDACTED]"
            else:
                sanitized[str(key)] = _sanitize(item, display=display)
        return sanitized
    if isinstance(value, list):
        return [_sanitize(item, display=display) for item in value]
    return value


def _env_alias(key: str) -> str:
    digest = hashlib.sha1(str(key).encode("utf-8")).hexdigest()[:10]
    return f"envref_{digest}"


def _storage_view(value: Any) -> Any:
    if isinstance(value, dict):
        stored: Dict[str, Any] = {}
        envrefs: Dict[str, str] = {}
        for key, item in value.items():
            name = str(key).lower()
            if name in _SENSITIVE_KEYS:
                stored[str(key)] = "[REDACTED]"
                if _is_secret_ref(item) or (
                    isinstance(item, (list, tuple))
                    and item
                    and all(_is_secret_ref(token) for token in item)
                ):
                    alias = _env_alias(str(key))
                    stored[alias] = list(item) if isinstance(item, (list, tuple)) else item
                    envrefs[alias] = str(key)
            else:
                stored[str(key)] = _storage_view(item)
        if envrefs:
            stored["__envrefs__"] = envrefs
        return stored
    if isinstance(value, list):
        return [_storage_view(item) for item in value]
    return value


def _restore_secret_refs(value: Any) -> Any:
    if isinstance(value, dict):
        restored = {str(key): _restore_secret_refs(item) for key, item in value.items()}
        envrefs = restored.pop("__envrefs__", {})
        if isinstance(envrefs, dict):
            for alias, target in envrefs.items():
                alias_key = str(alias)
                target_key = str(target)
                if alias_key in restored and (
                    target_key not in restored or restored[target_key] == "[REDACTED]"
                ):
                    restored[target_key] = restored[alias_key]
                restored.pop(alias_key, None)
        return restored
    if isinstance(value, list):
        return [_restore_secret_refs(item) for item in value]
    return value


def _redact_provider(provider: Dict[str, Any]) -> Dict[str, Any]:
    safe = _sanitize(provider, display=True)
    return safe if isinstance(safe, dict) else {}


def _has_literal_secret(value: Any) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in _SENSITIVE_KEYS:
                if isinstance(item, (dict, list)):
                    if _has_literal_secret(item):
                        return True
                elif isinstance(item, str) and item and not _is_secret_ref(item):
                    return True
            elif _has_literal_secret(item):
                return True
        return False
    if isinstance(value, list):
        return any(_has_literal_secret(item) for item in value)
    return False


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item).strip()]
    return []


def _tenant_allowed(provider: Dict[str, Any], tenant: Optional[str]) -> bool:
    scope = _as_list(provider.get("tenant_scope"))
    if not scope or "*" in scope:
        return True
    if not tenant:
        return False
    return tenant in scope


class AuthProviderRegistry:
    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        repository: Optional[Any] = None,
        verifier_factory: Optional[Callable[[Dict[str, Any]], JwtVerifier]] = None,
    ) -> None:
        config = config or {}
        self.enabled = bool(config.get("enabled", False))
        self.default_provider = str(config.get("default_provider") or "")
        self.config_presets = {
            str(name): dict(value) if isinstance(value, dict) else {}
            for name, value in (config.get("presets") or {}).items()
        }
        self._seed: Dict[str, Dict[str, Any]] = {}
        for name, value in (config.get("providers") or {}).items():
            provider = dict(value) if isinstance(value, dict) else {}
            provider["id"] = str(name)
            self._seed[str(name)] = provider
        self.repository = repository
        self._verifier_factory = verifier_factory
        self._providers = copy.deepcopy(self._seed)
        self._deleted: List[str] = []
        self._load_persisted()

    def _load_persisted(self) -> None:
        if self.repository is None:
            return
        record = self.repository.get(_SNAPSHOT_ID)
        data = (record or {}).get("data") or {}
        if not isinstance(data, dict):
            return
        deleted = _as_list(data.get("deleted"))
        providers = data.get("providers") or {}
        self._deleted = [provider_id for provider_id in deleted if provider_id in self._seed]
        self._providers = copy.deepcopy(self._seed)
        for provider_id in self._deleted:
            self._providers.pop(provider_id, None)
        if isinstance(providers, dict):
            for name, value in providers.items():
                provider_id = str(name)
                if provider_id in self._deleted or not _PROVIDER_ID.match(provider_id):
                    continue
                overridden = _restore_secret_refs(value)
                overridden = dict(overridden) if isinstance(overridden, dict) else {}
                overridden["id"] = provider_id
                base = self._providers.get(provider_id, {})
                self._providers[provider_id] = _deep_merge(base, overridden)

    def _save(self) -> None:
        if self.repository is None:
            return
        providers = {
            provider_id: _storage_view(provider)
            for provider_id, provider in self._providers.items()
        }
        self.repository.put(
            _SNAPSHOT_ID,
            {"providers": providers, "deleted": list(self._deleted)},
        )

    def _preset(self, provider: Dict[str, Any]) -> Dict[str, Any]:
        name = str(provider.get("preset") or "generic")
        configured = self.config_presets.get(name)
        if configured is None:
            configured = BUILTIN_PRESETS.get(name, BUILTIN_PRESETS["generic"])
        return dict(configured)

    def _merged(self, provider: Dict[str, Any]) -> Dict[str, Any]:
        preset = self._preset(provider)
        merged = _deep_merge(preset, provider)
        merged.setdefault("type", "oidc")
        merged.setdefault("enabled", True)
        merged.setdefault("priority", 0)
        merged.setdefault("claims", {})
        merged["tenant_scope"] = _as_list(merged.get("tenant_scope"))
        merged["algorithms"] = _as_list(merged.get("algorithms")) or ["RS256"]
        if not merged.get("default_role"):
            merged["default_role"] = DEFAULT_ROLE
        return merged

    def list_providers(self, tenant: Optional[str] = None) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for provider_id, provider in self._providers.items():
            merged = self._merged(provider)
            if tenant is not None and not _tenant_allowed(merged, tenant):
                continue
            result.append(_redact_provider(merged))
        result.sort(key=lambda item: (-int(item.get("priority") or 0), str(item.get("id"))))
        return result

    def describe(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "default_provider": self.default_provider,
            "providers": self.list_providers(),
            "presets": sorted(set(BUILTIN_PRESETS) | set(self.config_presets)),
        }

    def resolve(
        self, provider_id: Optional[str] = None, tenant: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        if not self.enabled:
            return None
        candidates: List[Tuple[int, str, Dict[str, Any]]] = []
        for name, provider in self._providers.items():
            merged = self._merged(provider)
            if not bool(merged.get("enabled", True)):
                continue
            if not _tenant_allowed(merged, tenant):
                continue
            candidates.append((int(merged.get("priority") or 0), name, merged))
        if not candidates:
            return None
        if provider_id:
            for _, name, provider in candidates:
                if name == provider_id:
                    return provider
            raise AuthProviderError(
                f"Auth provider '{provider_id}' is unavailable for this tenant.",
                reason="unknown_provider",
            )
        if self.default_provider:
            for _, name, provider in candidates:
                if name == self.default_provider:
                    return provider
        candidates.sort(key=lambda item: (-item[0], item[1]))
        return candidates[0][2]

    def validate(
        self, provider_id: Optional[str] = None, tenant: Optional[str] = None
    ) -> Dict[str, Any]:
        try:
            provider = self.resolve(provider_id, tenant)
        except AuthProviderError as exc:
            return {
                "ok": False,
                "provider_id": provider_id,
                "type": None,
                "errors": [str(exc)],
                "tags": list(exc.failure_tags),
            }
        if provider is None:
            return {
                "ok": False,
                "provider_id": provider_id or self.default_provider or None,
                "type": None,
                "errors": ["No enabled auth provider matched the request."],
                "tags": ["auth_provider_not_found"],
            }
        provider_type = str(provider.get("type") or "oidc")
        errors: List[str] = []
        if provider_type == "saml":
            errors.append(
                "Direct SAML validation is not supported; configure a SAML-to-OIDC bridge."
            )
        elif provider_type not in SUPPORTED_TYPES:
            errors.append(f"Unsupported auth provider type '{provider_type}'.")
        elif provider_type in {"oidc", "saml_bridge"}:
            if not provider.get("issuer"):
                errors.append("issuer is required for OIDC providers.")
            if not provider.get("jwks_uri") and not provider.get("secret"):
                errors.append("jwks_uri or secret is required for OIDC providers.")
            if provider_type == "saml_bridge" and not provider.get("bridge_metadata"):
                errors.append("bridge_metadata is recommended for SAML bridge providers.")
        elif provider_type == "scim":
            scim = provider.get("scim") or {}
            if not isinstance(scim, dict) or not bool(scim.get("enabled")):
                errors.append("scim.enabled must be true for SCIM providers.")
        return {
            "ok": not errors,
            "provider_id": provider.get("id"),
            "type": provider_type,
            "errors": errors,
            "tags": [] if not errors else ["auth_provider_invalid"],
        }

    def build_identity_config(
        self, provider_id: Optional[str] = None, tenant: Optional[str] = None
    ) -> Dict[str, Any]:
        provider = self.resolve(provider_id, tenant)
        if provider is None:
            raise AuthProviderError(
                "No enabled auth provider matched the request.", reason="not_found"
            )
        provider_type = str(provider.get("type") or "oidc")
        validation = self.validate(provider_id, tenant)
        if provider_type == "saml" or not validation["ok"]:
            raise AuthProviderError(
                "; ".join(validation["errors"]),
                reason="unsupported_saml" if provider_type == "saml" else "invalid_provider",
            )
        claims = provider.get("claims") or {}
        scim = provider.get("scim") or {}
        saml = provider.get("saml") or {}
        return {
            "enabled": provider_type in {"oidc", "saml_bridge"},
            "issuer": provider.get("issuer") or "",
            "jwks_uri": provider.get("jwks_uri") or "",
            "audience": provider.get("audience") or "",
            "algorithms": _as_list(provider.get("algorithms")) or ["RS256"],
            "secret": resolve_secrets(provider.get("secret") or ""),
            "leeway_seconds": int(provider.get("leeway_seconds") or 0),
            "subject_claim": claims.get("subject") or "sub",
            "group_claim": claims.get("groups") or "groups",
            "role_claim": claims.get("role") or "role",
            "tenant_claim": claims.get("tenant") or "tenant",
            "workspace_claim": claims.get("workspace") or "workspace",
            "app_claim": claims.get("app") or "app",
            "cost_center_claim": claims.get("cost_center") or "cost_center",
            "email_claim": claims.get("email") or "email",
            "group_role_map": dict(provider.get("group_role_map") or {}),
            "default_role": str(provider.get("default_role") or DEFAULT_ROLE),
            "allow_anonymous": bool(provider.get("allow_anonymous", False)),
            "allow_api_keys": bool(provider.get("allow_api_keys", True)),
            "scim": {
                "enabled": bool(scim.get("enabled")) if isinstance(scim, dict) else False,
                "tokens": (
                    [str(resolve_secrets(token)) for token in scim.get("tokens") or []]
                    if isinstance(scim, dict)
                    else []
                ),
            },
            "saml": {
                "enabled": False,
                "entity_id": saml.get("entity_id") if isinstance(saml, dict) else None,
                "metadata_url": saml.get("metadata_url") if isinstance(saml, dict) else None,
            },
        }

    def build_identity_resolver(
        self,
        provider_id: Optional[str] = None,
        tenant: Optional[str] = None,
        *,
        access: Optional[Any] = None,
        directory: Optional[Any] = None,
    ) -> Optional[IdentityResolver]:
        provider = self.resolve(provider_id, tenant)
        if provider is None:
            return None
        identity_config = self.build_identity_config(provider_id, tenant)
        if self._verifier_factory is not None and identity_config["enabled"]:
            verifier = self._verifier_factory(provider)
            return IdentityResolver(
                enabled=True,
                verifier=verifier,
                access=access,
                subject_claim=identity_config["subject_claim"],
                group_claim=identity_config["group_claim"],
                role_claim=identity_config["role_claim"],
                tenant_claim=identity_config["tenant_claim"],
                workspace_claim=identity_config["workspace_claim"],
                app_claim=identity_config["app_claim"],
                cost_center_claim=identity_config["cost_center_claim"],
                email_claim=identity_config["email_claim"],
                group_role_map=identity_config["group_role_map"],
                default_role=identity_config["default_role"],
                allow_anonymous=identity_config["allow_anonymous"],
                allow_api_keys=identity_config["allow_api_keys"],
                directory=directory,
                scim_enabled=identity_config["scim"]["enabled"],
                scim_tokens=identity_config["scim"]["tokens"],
            )
        return IdentityResolver.from_config(identity_config, access=access, directory=directory)

    def upsert_provider(self, provider_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        provider_id = str(provider_id).strip()
        if not _PROVIDER_ID.match(provider_id):
            raise AuthProviderError("Invalid provider id.", reason="invalid_provider_id")
        patch = dict(data or {})
        patch.pop("id", None)
        if _has_literal_secret(patch):
            raise AuthProviderError(
                "Secrets must use env:VAR or ${VAR} references.",
                reason="literal_secret",
            )
        provider_type = str(patch.get("type") or "oidc")
        if provider_type not in SUPPORTED_TYPES:
            raise AuthProviderError(
                f"Unsupported auth provider type '{provider_type}'.",
                reason="invalid_provider_type",
            )
        base = self._providers.get(provider_id, {})
        merged = _deep_merge(base, patch)
        merged["id"] = provider_id
        self._providers[provider_id] = merged
        if provider_id in self._deleted:
            self._deleted.remove(provider_id)
        self._save()
        return _redact_provider(self._merged(merged))

    def delete_provider(self, provider_id: str) -> bool:
        provider_id = str(provider_id)
        if provider_id not in self._providers:
            return False
        self._providers.pop(provider_id, None)
        if provider_id not in self._deleted:
            self._deleted.append(provider_id)
        self._save()
        return True


class RepositoryScimDirectory(ScimDirectory):
    """SCIM directory projection backed by typed repositories (issue #299)."""

    def __init__(self, users: Any, groups: Any, providers: Any) -> None:
        super().__init__()
        self._users_repo = users
        self._groups_repo = groups
        self._providers_repo = providers

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(str(token).encode("utf-8")).hexdigest()

    def _set_token(self, token: str, user_id: str) -> None:
        if not token or self._providers_repo is None:
            return
        self._providers_repo.put(
            _TOKEN_PREFIX + self._digest(token),
            {"user_id": str(user_id)},
        )

    def _drop_tokens(self, digests: Iterable[str]) -> None:
        if self._providers_repo is None:
            return
        for digest in digests:
            self._providers_repo.delete(_TOKEN_PREFIX + str(digest))

    def upsert_user(
        self,
        user_id: str,
        user_name: str,
        *,
        active: bool = True,
        external_id: Optional[str] = None,
        display_name: Optional[str] = None,
        token: Optional[str] = None,
        roles: Optional[Iterable[str]] = None,
    ) -> ScimUser:
        if self._users_repo is None:
            return super().upsert_user(
                user_id,
                user_name,
                active=active,
                external_id=external_id,
                display_name=display_name,
                roles=roles,
            )
        existing = self._users_repo.get(str(user_id)) or {}
        existing_data = existing.get("data") or {}
        old_digests = _as_list(existing_data.get("token_digests"))
        user = ScimUser(
            id=str(user_id),
            user_name=str(user_name),
            active=bool(active),
            external_id=str(external_id) if external_id else None,
            display_name=display_name,
            roles=(
                [str(role) for role in roles]
                if roles is not None
                else _as_list(existing_data.get("roles"))
            ),
        )
        digests: List[str] = []
        if token:
            digest = self._digest(token)
            self._set_token(token, user.id)
            digests.append(digest)
        self._users_repo.put(
            user.id,
            {
                "user_name": user.user_name,
                "active": user.active,
                "external_id": user.external_id,
                "display_name": user.display_name,
                "token_digests": digests,
                "roles": list(user.roles),
            },
        )
        self._drop_tokens([item for item in old_digests if item not in digests])
        return user

    def delete_user(self, user_id: str) -> bool:
        if self._users_repo is None:
            return super().delete_user(user_id)
        existing = self._users_repo.get(str(user_id)) or {}
        digests = _as_list((existing.get("data") or {}).get("token_digests"))
        self._drop_tokens(digests)
        return bool(self._users_repo.delete(str(user_id)))

    def get_user(self, user_id: str) -> Optional[ScimUser]:
        if self._users_repo is None:
            return super().get_user(user_id)
        record = self._users_repo.get(str(user_id))
        data = (record or {}).get("data") or {}
        if not data:
            return None
        return ScimUser(
            id=str(user_id),
            user_name=str(data.get("user_name") or user_id),
            active=bool(data.get("active", True)),
            external_id=data.get("external_id"),
            display_name=data.get("display_name"),
            roles=_as_list(data.get("roles")),
        )

    def users(self) -> List[ScimUser]:
        if self._users_repo is None:
            return super().users()
        result: List[ScimUser] = []
        for record in self._users_repo.list(page_size=500).items:
            data = record.get("data") or {}
            result.append(
                ScimUser(
                    id=str(record.get("id") or data.get("user_name")),
                    user_name=str(data.get("user_name") or record.get("id")),
                    active=bool(data.get("active", True)),
                    external_id=data.get("external_id"),
                    display_name=data.get("display_name"),
                    roles=_as_list(data.get("roles")),
                )
            )
        return result

    def set_user_roles(self, user_id: str, roles: Iterable[str]) -> bool:
        if self._users_repo is None:
            return super().set_user_roles(user_id, roles)
        user = self.get_user(str(user_id))
        if user is None:
            return False
        return self.upsert_user(
            user.id,
            user.user_name,
            active=user.active,
            external_id=user.external_id,
            display_name=user.display_name,
            roles=roles,
        ) is not None

    def authenticate_token(self, token: str) -> Optional[ScimUser]:
        if not token or self._providers_repo is None:
            return None
        record = self._providers_repo.get(_TOKEN_PREFIX + self._digest(token))
        user_id = ((record or {}).get("data") or {}).get("user_id")
        return self.get_user(str(user_id)) if user_id else None

    def upsert_group(
        self, group_id: str, display_name: str, member_ids: Iterable[str]
    ) -> Dict[str, Any]:
        group = {
            "id": str(group_id),
            "display_name": str(display_name),
            "members": sorted({str(item) for item in member_ids}),
        }
        if self._groups_repo is None:
            return super().upsert_group(group_id, display_name, member_ids)
        self._groups_repo.put(group["id"], dict(group))
        return group

    def delete_group(self, group_id: str) -> bool:
        if self._groups_repo is None:
            return super().delete_group(group_id)
        return bool(self._groups_repo.delete(str(group_id)))

    def groups(self) -> List[Dict[str, Any]]:
        if self._groups_repo is None:
            return super().groups()
        return [
            {
                "id": str(record.get("id")),
                "display_name": str((record.get("data") or {}).get("display_name") or ""),
                "members": list((record.get("data") or {}).get("members") or []),
            }
            for record in self._groups_repo.list(page_size=500).items
        ]

    def _identifiers(self, identity: str) -> set[str]:
        identity = str(identity)
        ids = {identity}
        for user in self.users():
            if identity in {user.id, user.user_name, user.external_id}:
                ids.add(user.id)
        return ids

    def groups_for(self, identity: str) -> List[str]:
        ids = self._identifiers(identity)
        membership: List[str] = []
        for group in self.groups():
            if ids.intersection(group.get("members") or []):
                membership.append(str(group.get("display_name") or ""))
        return sorted(item for item in membership if item)

    def active(self, identity: str) -> bool:
        ids = self._identifiers(identity)
        for user in self.users():
            if user.id in ids:
                return user.active
        return True
