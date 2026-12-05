import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple, Union

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.admin_api import register_admin_routes
from app.api_key_api import register_api_key_routes
from app.approval_api import register_approval_routes
from app.audit_api import register_audit_routes
from app.auth_provider_api import register_auth_provider_routes
from app.bootstrap import (
    assemble_components,
    generation_config_from_model,
    load_config,
    validate_startup_configs,
)
from app.evaluation_api import EvaluationService, register_evaluation_routes
from app.introspection import IntrospectionService
from app.operations_api import operation_owner, register_operations_routes
from app.ops_api import RunHistory, register_ops_routes
from app.pipeline import RAGPipeline
from app.schemas import (
    AccessResponse,
    AdminTenantListResponse,
    AdminUserListResponse,
    EffectiveConfigResponse,
    EmbeddingModelsResponse,
    EvaluatorsResponse,
    GuardrailsResponse,
    ModelsResponse,
    QueryRequest,
    RerankersResponse,
    RetrieversResponse,
    TenantInfo,
    TenantsResponse,
    TenantUpdateRequest,
)
from app.scim_api import register_scim_routes
from app.whatif_api import PipelineRebuildService, describe_pipeline, register_whatif_routes
from core.config.generation_config import GenerationConfig
from core.repositories import build_repositories
from core.services.access_control import AccessController
from core.services.acl import AclSettings
from core.services.admin import AdminService
from core.services.api_keys import ApiKeyError, ApiKeySettings, TenantApiKeyService
from core.services.attribution import (
    AttributionContext,
    AttributionSettings,
    reset_attribution,
    set_attribution,
)
from core.services.audit_log import AuditLogger
from core.services.auth_providers import (
    AuthProviderRegistry,
    RepositoryScimDirectory,
)
from core.services.failure_classifier import FailureType
from core.services.flagged_runs import FlaggedRunService
from core.services.identity import (
    IdentityAuthError,
    IdentityResolver,
    JwtVerifier,
    Principal,
    ScimDirectory,
)
from core.services.operation_jobs import OperationJobsService
from core.services.rate_limit import (
    RateLimiter,
    RateLimitSettings,
    resolve_rate_key,
)
from core.services.telemetry import PrometheusCollector
from core.services.tenancy import (
    TenantResolver,
    TenantScopeError,
    UnknownTenantError,
)

BASE_DIR = Path(__file__).resolve().parent.parent


def _config_dir() -> Path:
    """Resolve the config directory (issue #65 / G0).

    Defaults to ``<repo>/config`` so behaviour is unchanged. Set
    ``GENAI_CONFIG_DIR`` to point at a mounted config directory (e.g. a
    Kubernetes ConfigMap) - this is the seam every deployment mode relies on.
    """
    override = os.environ.get("GENAI_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return BASE_DIR / "config"


CONFIG_DIR = _config_dir()
PROMPT_CONFIG_PATH = CONFIG_DIR / "prompt_config.yaml"
MODELS_CONFIG_PATH = CONFIG_DIR / "models.yaml"
RETRIEVAL_CONFIG_PATH = CONFIG_DIR / "retrieval.yaml"
GOVERNANCE_CONFIG_PATH = CONFIG_DIR / "governance.yaml"
OBSERVABILITY_CONFIG_PATH = CONFIG_DIR / "observability.yaml"
API_CONFIG_PATH = CONFIG_DIR / "api.yaml"
AUDIT_CONFIG_PATH = CONFIG_DIR / "audit.yaml"
ACCESS_CONTROL_CONFIG_PATH = CONFIG_DIR / "access_control.yaml"
RESILIENCE_CONFIG_PATH = CONFIG_DIR / "resilience.yaml"
GUARDRAILS_CONFIG_PATH = CONFIG_DIR / "guardrails.yaml"
PERSISTENCE_CONFIG_PATH = CONFIG_DIR / "persistence.yaml"
TENANTS_CONFIG_PATH = CONFIG_DIR / "tenants.yaml"
IDENTITY_CONFIG_PATH = CONFIG_DIR / "identity.yaml"
AUTH_PROVIDERS_CONFIG_PATH = CONFIG_DIR / "auth_providers.yaml"
ATTRIBUTION_CONFIG_PATH = CONFIG_DIR / "attribution.yaml"
ACL_CONFIG_PATH = CONFIG_DIR / "acl.yaml"

# Endpoints that never require an API key (liveness/readiness + OpenAPI docs).
_PUBLIC_PATHS = {"/health", "/ready", "/metrics", "/docs", "/redoc", "/openapi.json"}
_SCIM_PREFIX = "/scim/v2/"


def _load_config(config_path: Optional[Path], *, validate: bool = True) -> dict:
    """Load a config file, resolving secret references (issue #46).

    Thin alias for :func:`app.bootstrap.load_config` (kept for backward
    compatibility with existing importers).
    """
    return load_config(config_path, validate=validate)


def _load_auth_provider_config(config_path: Optional[Path]) -> dict:
    """Load auth provider config without resolving secret references.

    The registry persists only environment references; resolved values stay in
    memory inside the built JWT verifier and are never written back to stores.
    """
    validate_startup_configs(config_path)
    if config_path is None or not config_path.exists():
        return {}
    with open(config_path, "r") as handle:
        loaded = yaml.safe_load(handle) or {}
    return loaded if isinstance(loaded, dict) else {}


def _validate_startup_configs(*paths: Optional[Path]) -> None:
    """Alias for :func:`app.bootstrap.validate_startup_configs` (issue #46)."""
    validate_startup_configs(*paths)


def _generation_config_from_model(model_cfg: dict) -> GenerationConfig:
    """Alias for :func:`app.bootstrap.generation_config_from_model` (issue #12)."""
    return generation_config_from_model(model_cfg)


def build_pipeline(
    models_config_path: Path = MODELS_CONFIG_PATH,
    prompt_config_path: Path = PROMPT_CONFIG_PATH,
    retrieval_config_path: Path = RETRIEVAL_CONFIG_PATH,
    governance_config_path: Optional[Path] = None,
    observability_config_path: Optional[Path] = None,
    resilience_config_path: Optional[Path] = None,
    guardrails_config_path: Optional[Path] = None,
    acl_config_path: Optional[Path] = None,
) -> RAGPipeline:
    """
    Composition root: assemble the RAG pipeline by resolving every pluggable
    component from configuration.

    The actual assembly lives in :func:`app.bootstrap.assemble_components` so the
    experiment runner (issue #75) shares the exact same wiring; this function is
    a thin wrapper that also injects the config paths into the pipeline.
    """
    components = assemble_components(
        models_config_path=models_config_path,
        prompt_config_path=prompt_config_path,
        retrieval_config_path=retrieval_config_path,
        governance_config_path=governance_config_path,
        observability_config_path=observability_config_path,
        resilience_config_path=resilience_config_path,
        guardrails_config_path=guardrails_config_path,
        acl_config_path=acl_config_path,
    )
    return components.build_pipeline(
        config_path=str(retrieval_config_path),
        governance_config_path=str(governance_config_path) if governance_config_path else None,
        observability_config_path=(
            str(observability_config_path) if observability_config_path else None
        ),
        max_query_chars=components.max_query_chars,
    )


class BatchQueryRequest(BaseModel):
    queries: list[str] = Field(
        ...,
        min_length=1,
        description="Queries to run through the RAG pipeline (sequential or parallel).",
    )
    top_k: Optional[int] = Field(None, ge=1, description="Override the number of retrieved documents.")
    include_trace: bool = Field(
        True, description="Include the redacted observability trace in each result."
    )
    parallel: bool = Field(
        False,
        description="Run queries concurrently through a thread pool (issue #27). "
        "Results always preserve input order.",
    )
    max_workers: Optional[int] = Field(
        None,
        ge=1,
        description="Concurrency for parallel batches; capped by api.batch_max_workers.",
    )
    rerank: Optional[bool] = Field(
        None,
        description="Override reranking.enabled for every query in this batch.",
    )
    flag_run: bool = Field(
        False,
        description="Persist metadata-only evidence for every query in this batch.",
    )


def _error_envelope(
    error: str,
    failure_type: Optional[str],
    failure_tags: list,
    request_id: str,
) -> dict:
    return {
        "error": error,
        "failure_type": failure_type or "unknown_failure",
        "failure_tags": list(failure_tags or []),
        "request_id": request_id,
    }


def _record_pii_audit(
    audit: Any,
    request_id: str,
    result: dict,
    tenant: Optional[str] = None,
    attribution: Optional[dict] = None,
) -> None:
    """Record PII / DLP decisions in the audit trail (issue #54).

    Only the **class** and a **count** are stored - the matched value never
    reaches the audit trail, the trace or the response body.
    """
    decisions = result.get("guardrail_decisions") or []
    for decision in decisions:
        if not isinstance(decision, dict):
            continue
        if decision.get("guardrail") != "pii":
            continue
        outcome = str(decision.get("decision") or "")
        if outcome not in ("redact", "block"):
            continue
        details = decision.get("details") or {}
        counts = details.get("classes") if isinstance(details, dict) else None
        counts = counts if isinstance(counts, dict) else {}
        audit.record(
            "pii",
            "detect",
            "redacted" if outcome == "redact" else "blocked",
            details={
                "classes": sorted(str(name) for name in counts),
                "counts": {str(name): int(value) for name, value in counts.items()},
                "total": int(details.get("total") or 0) if isinstance(details, dict) else 0,
            },
            request_id=request_id,
            tenant=tenant,
            attribution=attribution,
        )


def create_app(
    models_config_path: Path = MODELS_CONFIG_PATH,
    prompt_config_path: Path = PROMPT_CONFIG_PATH,
    retrieval_config_path: Path = RETRIEVAL_CONFIG_PATH,
    governance_config_path: Path = GOVERNANCE_CONFIG_PATH,
    observability_config_path: Path = OBSERVABILITY_CONFIG_PATH,
    api_config_path: Path = API_CONFIG_PATH,
    audit_config_path: Path = AUDIT_CONFIG_PATH,
    access_control_config_path: Path = ACCESS_CONTROL_CONFIG_PATH,
    resilience_config_path: Path = RESILIENCE_CONFIG_PATH,
    guardrails_config_path: Path = GUARDRAILS_CONFIG_PATH,
    tenants_config_path: Path = TENANTS_CONFIG_PATH,
    identity_config_path: Path = IDENTITY_CONFIG_PATH,
    auth_providers_config_path: Path = AUTH_PROVIDERS_CONFIG_PATH,
    attribution_config_path: Path = ATTRIBUTION_CONFIG_PATH,
    acl_config_path: Path = ACL_CONFIG_PATH,
    persistence_config_path: Path = PERSISTENCE_CONFIG_PATH,
    pipeline_builder: Callable[..., RAGPipeline] = build_pipeline,
) -> FastAPI:
    """
    FastAPI application factory (issue #30).

    The pipeline is built in the lifespan startup hook rather than at import
    time, so a failed model load fails the container loudly and importing this
    module stays side-effect free. ``pipeline_builder`` is injectable so tests
    can supply a lightweight pipeline.
    """
    api_config = _load_config(api_config_path)
    require_api_key = bool(api_config.get("require_api_key", False))
    expected_api_key = str(api_config.get("api_key") or "")
    allow_rebuild = bool(api_config.get("allow_rebuild", False))
    max_batch_size = int(api_config.get("max_batch_size", 25))
    batch_max_workers = int(api_config.get("batch_max_workers", 4))
    approvals_page_size_max = int(api_config.get("approvals_page_size_max", 100))
    approvals_bulk_max = int(api_config.get("approvals_bulk_max", 25))
    audit_export_max_rows = int(api_config.get("audit_export_max_rows", 1000))
    metrics_view_config = api_config.get("metrics") or {}
    if not isinstance(metrics_view_config, dict):
        metrics_view_config = {}
    guardrail_history_config = api_config.get("guardrail_history") or {}
    if not isinstance(guardrail_history_config, dict):
        guardrail_history_config = {}
    rate_limit_settings = RateLimitSettings.from_config(api_config)
    api_key_settings = ApiKeySettings.from_config(api_config)

    access_config = _load_config(access_control_config_path) or {}
    access_controller = AccessController.from_config(access_config)
    # Tenant / workspace model (issue #48): off by default -> implicit default.
    tenant_resolver = TenantResolver.from_config(_load_config(tenants_config_path) or {})
    # Identity (issue #49): OIDC bearer tokens + SCIM, off by default.
    scim_directory = ScimDirectory()
    auth_providers_config = _load_auth_provider_config(auth_providers_config_path) or {}
    auth_provider_registry = AuthProviderRegistry(auth_providers_config)
    selected_provider = auth_provider_registry.resolve()
    if auth_provider_registry.enabled and selected_provider is not None:
        identity_config = auth_provider_registry.build_identity_config(
            selected_provider["id"]
        )
    else:
        identity_config = _load_config(identity_config_path) or {}
    identity_resolver = IdentityResolver.from_config(
        identity_config,
        access=access_controller,
        directory=scim_directory,
    )
    identity_resolver_cache: Dict[str, IdentityResolver] = {}
    deny_resolver = IdentityResolver(
        enabled=True,
        verifier=JwtVerifier(secret=uuid.uuid4().hex),
        access=access_controller,
        allow_api_keys=False,
        allow_anonymous=False,
        default_role="viewer",
    )
    # Attribution (issue #50): dimensions always present; per-user/cost-center
    # dimensions are opt-in via config/attribution.yaml.
    attribution_settings = AttributionSettings.from_config(
        _load_config(attribution_config_path) or {}
    )
    # Permission-aware retrieval (issue #51): off by default. The resolved
    # settings are stored on the app so request handling can decide whether to
    # pass caller identity into the pipeline.
    acl_settings = AclSettings.from_config(_load_config(acl_config_path) or {})

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.acl = acl_settings
        application.state.pipeline = pipeline_builder(
            models_config_path=models_config_path,
            prompt_config_path=prompt_config_path,
            retrieval_config_path=retrieval_config_path,
            governance_config_path=governance_config_path,
            observability_config_path=observability_config_path,
            resilience_config_path=resilience_config_path,
            guardrails_config_path=guardrails_config_path,
            acl_config_path=acl_config_path,
        )
        application.state.introspect = IntrospectionService(
            models_config_path=models_config_path,
            retrieval_config_path=retrieval_config_path,
            prompt_config_path=prompt_config_path,
            governance_config_path=governance_config_path,
            observability_config_path=observability_config_path,
            api_config_path=api_config_path,
            guardrails_config_path=guardrails_config_path,
            tenants_config_path=tenants_config_path,
            identity_config_path=identity_config_path,
            auth_providers_config_path=auth_providers_config_path,
            attribution_config_path=attribution_config_path,
            acl_config_path=acl_config_path,
        )
        try:
            from core.services.base_store import build_store

            _exp_store = build_store(config_path=str(persistence_config_path))
        except Exception:
            _exp_store = None
        from core.services.approval import ApprovalService
        application.state.approvals = ApprovalService(config_path=str(_config_dir() / "policies.yaml"))
        try:
            from core.services.base_store import build_store

            _store = build_store(config_path=str(persistence_config_path))
        except Exception:
            _store = None
        ops_cfg_raw = api_config.get("operations")
        ops_cfg = ops_cfg_raw if isinstance(ops_cfg_raw, dict) else {}
        ttl_raw = ops_cfg.get("store_ttl_seconds")
        application.state.operations = OperationJobsService(
            enabled=bool(ops_cfg.get("enabled", True)),
            max_workers=int(ops_cfg.get("max_workers", 2)),
            max_operations=int(ops_cfg.get("max_operations", 500)),
            recent_window_seconds=int(ops_cfg.get("recent_window_seconds", 3600)),
            store=_store,
            store_ttl_seconds=int(ttl_raw) if ttl_raw is not None else None,
        )
        application.state.operations_list_limit_default = int(
            ops_cfg.get("list_limit_default", 100)
        )
        application.state.operations_list_limit_max = int(
            ops_cfg.get("list_limit_max", 500)
        )
        application.state.redactor = None
        application.state.history = RunHistory(
            max_runs=int(api_config.get("history_max_runs", 1000)),
            max_traces=int(api_config.get("trace_store_max", 500)),
            observability_config_path=observability_config_path,
            store=_store,
            max_window_seconds=float(
                metrics_view_config.get("window_max_seconds", 604800)
            ),
            export_max_rows=int(metrics_view_config.get("export_max_rows", 1000)),
            series_bucket_seconds=int(
                metrics_view_config.get("series_bucket_seconds", 3600)
            ),
            series_max_points=int(metrics_view_config.get("series_max_points", 240)),
            series_max_models=int(metrics_view_config.get("series_max_models", 50)),
            max_decisions=int(guardrail_history_config.get("max_decisions", 1000)),
            decision_page_size_max=int(
                guardrail_history_config.get("page_size_max", 100)
            ),
        )
        application.state.redactor = application.state.history.redactor
        try:
            application.state.repositories = build_repositories(
                config_path=str(persistence_config_path),
                store=_store,
                redactor=application.state.history.redactor,
            )
        except Exception:
            application.state.repositories = None
        repositories = getattr(application.state, "repositories", None)
        application.state.flagged_runs = FlaggedRunService(
            repositories.flagged_runs if repositories is not None else None
        )
        application.state.api_keys = TenantApiKeyService(
            repositories.tenant_api_keys if repositories is not None else None,
            api_key_settings,
            access=access_controller,
        )
        if repositories is not None:
            auth_provider_registry.repository = repositories.auth_providers
            auth_provider_registry._load_persisted()
            if auth_provider_registry.enabled:
                persistent_directory = RepositoryScimDirectory(
                    repositories.identity_users,
                    repositories.identity_groups,
                    repositories.auth_providers,
                )
                identity_resolver.directory = persistent_directory
                for cached in identity_resolver_cache.values():
                    cached.directory = persistent_directory
        from app.eval_trends import EvalTrendStore
        application.state.eval_trends = EvalTrendStore(
            max_entries=int(api_config.get("eval_trend_max_entries", 2000)),
            config_dir=_config_dir(),
            store=_store,
        )
        application.state.evaluate = EvaluationService(
            models_config_path=models_config_path,
            prompt_config_path=prompt_config_path,
            retrieval_config_path=retrieval_config_path,
            governance_config_path=governance_config_path,
            observability_config_path=observability_config_path,
            resilience_config_path=resilience_config_path,
            guardrails_config_path=guardrails_config_path,
            acl_config_path=acl_config_path,
            store=_exp_store,
            trend_store=application.state.eval_trends,
        )
        # Prometheus collector (issue #44): optional dependency; a no-op when
        # prometheus-client is not installed.
        application.state.telemetry = PrometheusCollector()
        # Audit log (issue #28): structured, append-only, off by default. It
        # reuses the history redactor so the trail never stores secrets.
        audit_config = _load_config(audit_config_path) or {}
        try:
            from core.services.base_store import build_store

            _audit_store = build_store(config_path=str(persistence_config_path))
        except Exception:
            _audit_store = None
        application.state.audit = AuditLogger.from_config(
            audit_config, redactor=application.state.history.redactor, store=_audit_store
        )
        application.state.admin = AdminService(
            access_controller,
            repositories=getattr(application.state, "repositories", None),
            identity=identity_resolver,
            tenancy=tenant_resolver,
            audit=application.state.audit,
            redactor=application.state.history.redactor,
            superusers=access_config.get("superusers"),
            organizations=access_config.get("organizations"),
        )
        repository_stores = list(
            getattr(getattr(application.state, "repositories", None), "stores", []) or []
        )
        application.state.persistence_stores = list(
            dict.fromkeys(
                [
                    store
                    for store in (_exp_store, _store, _audit_store, *repository_stores)
                    if store is not None
                ]
            )
        )
        audit_logger = application.state.audit
        audit_logger.record(
            "config", "startup", "success", details={"config_revision": 0}
        )
        application.state.config_revision = 0
        application.state.rebuild = PipelineRebuildService(
            pipeline_builder=pipeline_builder,
            base_paths={
                "models_config_path": models_config_path,
                "prompt_config_path": prompt_config_path,
                "retrieval_config_path": retrieval_config_path,
                "governance_config_path": governance_config_path,
                "observability_config_path": observability_config_path,
                "api_config_path": api_config_path,
                "resilience_config_path": resilience_config_path,
                "guardrails_config_path": guardrails_config_path,
                "acl_config_path": acl_config_path,
                "auth_providers_config_path": auth_providers_config_path,
            },
            allow_rebuild=allow_rebuild,
        )
        application.state.ready = True
        try:
            yield
        finally:
            application.state.ready = False
            evaluation_service = getattr(application.state, "evaluate", None)
            if evaluation_service is not None:
                evaluation_service.shutdown()
            rebuild_service = getattr(application.state, "rebuild", None)
            if rebuild_service is not None:
                rebuild_service.cleanup()
            operations_service = getattr(application.state, "operations", None)
            if operations_service is not None:
                operations_service.shutdown()
            audit_logger = getattr(application.state, "audit", None)
            if audit_logger is not None:
                audit_logger.close()
            for store in getattr(application.state, "persistence_stores", []):
                try:
                    store.close()
                except Exception:
                    pass

    application = FastAPI(
        title="Enterprise GenAI RAG Platform",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.state.tenants = tenant_resolver
    application.state.identity = identity_resolver
    application.state.identity_config = identity_config
    application.state.auth_providers = auth_provider_registry
    application.state.access = access_controller
    application.state.approvals_page_size_max = approvals_page_size_max
    application.state.approvals_bulk_max = approvals_bulk_max
    application.state.audit_export_max_rows = audit_export_max_rows
    application.state.rate_limit = rate_limit_settings
    application.state.rate_limiter = RateLimiter(rate_limit_settings)

    def _path_capability(
        path: str, method: str = "GET"
    ) -> Optional[Union[str, Tuple[str, ...]]]:
        """Map a request path to the capability required to access it (issue #29).

        Returns ``None`` for public/unmapped paths (no capability required).
        """
        if path in _PUBLIC_PATHS:
            return None
        if path in ("/query", "/v1/query"):
            return "query"
        if path == "/v1/query:batch":
            return "batch"
        if path == "/v1/evaluate":
            return "evaluate"
        if path == "/v1/experiments" or path.startswith("/v1/experiments/"):
            return "experiment"
        if path == "/v1/operations" or path.startswith("/v1/operations/"):
            return "query"
        if path == "/v1/pipeline:rebuild":
            return "rebuild"
        if path.startswith("/v1/admin/auth-providers"):
            return ("rebuild", "auth_provider_manage")
        if path.startswith("/v1/admin/tenants/") and "/api-keys" in path:
            return ("rebuild", "api_key_manage")
        if path == "/v1/admin/roles":
            return "role_read" if method in ("GET", "HEAD") else "role_write"
        if path == "/v1/admin/superusers":
            return "role_read" if method in ("GET", "HEAD") else "global_superuser"
        if path == "/v1/admin/organizations":
            return "identity_read"
        if path.startswith("/v1/admin/tenants/") and "/users/" in path and path.endswith("/roles"):
            return "role_write"
        if path.startswith("/v1/admin/tenants/") and "/users" in path:
            return "identity_read" if method in ("GET", "HEAD") else "identity_write"
        if path == "/v1/admin/users":
            return "identity_read"
        if path == "/v1/admin/tenants" or path.startswith("/v1/admin/tenants/"):
            return "tenant_admin"
        if (
            path == "/v1/approvals"
            or path.startswith("/v1/approvals/")
            or path.startswith("/v1/approvals:")
        ):
            return "approve"
        if path == "/v1/audit/purge":
            return "governance"
        if path == "/v1/audit" or path.startswith("/v1/audit/"):
            return "audit"
        if path in (
            "/v1/governance/status",
            "/v1/metrics",
            "/v1/attribution",
        ) or path.startswith("/v1/traces/"):
            return "governance"
        if path == "/v1/guardrails/decisions":
            return "governance"
        if path in (
            "/v1/access",
            "/v1/config",
            "/v1/models",
            "/v1/embedding-models",
            "/v1/retrievers",
            "/v1/rerankers",
            "/v1/evaluators",
            "/v1/guardrails",
            "/v1/tenants",
        ):
            return "introspect"
        return None

    @application.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id

        provided_key = request.headers.get("X-API-Key")
        authorization = request.headers.get("Authorization")
        tenant_header = request.headers.get("X-Tenant-ID")

        def active_identity_resolver() -> IdentityResolver:
            if not auth_provider_registry.enabled:
                return identity_resolver
            provider = auth_provider_registry.resolve(tenant=tenant_header)
            if provider is None:
                return deny_resolver
            provider_id = str(provider.get("id") or "")
            cached = identity_resolver_cache.get(provider_id)
            if cached is not None:
                return cached
            resolver = auth_provider_registry.build_identity_resolver(
                provider_id,
                tenant=tenant_header,
                access=access_controller,
                directory=identity_resolver.directory,
            )
            if resolver is None:
                return deny_resolver
            identity_resolver_cache[provider_id] = resolver
            return resolver

        current_identity = active_identity_resolver()

        # SCIM provisioning (issue #49) uses a dedicated bearer token instead of
        # end-user identity. It is never public: disabled -> 404, bad token -> 401.
        if request.url.path.startswith(_SCIM_PREFIX):
            if not current_identity.scim_enabled:
                return JSONResponse(
                    status_code=404,
                    content=_error_envelope(
                        "SCIM provisioning is not enabled.",
                        FailureType.NOT_READY.value,
                        ["scim_disabled"],
                        request_id,
                    ),
                    headers={"X-Request-ID": request_id},
                )
            if not current_identity.scim_authorized(authorization):
                return JSONResponse(
                    status_code=401,
                    content=_error_envelope(
                        "Missing or invalid SCIM bearer token.",
                        FailureType.UNAUTHORIZED.value,
                        ["identity_scim_unauthorized"],
                        request_id,
                    ),
                    headers={"X-Request-ID": request_id},
                )
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response

        principal = None
        tenant_key_record: Dict[str, Any] | None = None
        key_capabilities: list[str] | None = None
        effective_identity_enabled = current_identity.enabled
        bearer_present = bool(authorization and authorization.lower().startswith("bearer "))
        api_key_service = getattr(application.state, "api_keys", None)
        if (
            not bearer_present
            and provided_key
            and request.url.path not in _PUBLIC_PATHS
            and isinstance(api_key_service, TenantApiKeyService)
            and api_key_service.enabled
        ):
            try:
                tenant_key_record = api_key_service.authenticate(provided_key)
            except ApiKeyError as exc:
                return JSONResponse(
                    status_code=401,
                    content=_error_envelope(
                        str(exc),
                        FailureType.UNAUTHORIZED.value,
                        list(exc.failure_tags),
                        request_id,
                    ),
                    headers={"X-Request-ID": request_id},
                )
            if tenant_key_record is None and provided_key.startswith(
                api_key_service.settings.key_prefix
            ):
                return JSONResponse(
                    status_code=401,
                    content=_error_envelope(
                        "Unknown API key.",
                        FailureType.UNAUTHORIZED.value,
                        ["api_key_unknown"],
                        request_id,
                    ),
                    headers={"X-Request-ID": request_id},
                )
            if tenant_key_record is not None:
                key_role = api_key_service.role_for(tenant_key_record)
                key_capabilities = api_key_service.capabilities_for(tenant_key_record)
                principal = Principal(
                    subject=f"api-key:{tenant_key_record.get('key_id')}",
                    role=key_role,
                    tenant=(
                        str(tenant_key_record.get("tenant"))
                        if tenant_key_record.get("tenant")
                        else None
                    ),
                    workspace=tenant_key_record.get("workspace"),
                    app=tenant_key_record.get("app"),
                    auth_method="tenant_api_key",
                )
                effective_identity_enabled = True
                request.state.api_key_id = tenant_key_record.get("key_id")

        if tenant_key_record is not None and principal is not None:
            request.state.principal = principal
            request.state.subject = principal.subject
            request.state.groups = []
            role = principal.role
            request.state.auth_method = "tenant_api_key"
        elif current_identity.enabled and request.url.path not in _PUBLIC_PATHS:
            try:
                principal = current_identity.authenticate(authorization, provided_key)
            except IdentityAuthError as exc:
                return JSONResponse(
                    status_code=401,
                    content=_error_envelope(
                        str(exc),
                        FailureType.UNAUTHORIZED.value,
                        list(exc.failure_tags),
                        request_id,
                    ),
                    headers={"X-Request-ID": request_id},
                )
            request.state.principal = principal
            request.state.subject = principal.subject if principal else None
            request.state.groups = list(principal.groups) if principal else []
            role = principal.role if principal else access_controller.default_role
            request.state.auth_method = (
                principal.auth_method if principal is not None else "anonymous"
            )
        else:
            if (
                require_api_key
                and expected_api_key
                and request.url.path not in _PUBLIC_PATHS
                and provided_key != expected_api_key
            ):
                return JSONResponse(
                    status_code=401,
                    content=_error_envelope(
                        "Missing or invalid API key.",
                        FailureType.UNAUTHORIZED.value,
                        [],
                        request_id,
                    ),
                    headers={"X-Request-ID": request_id},
                )

            role = access_controller.resolve_role(provided_key)
            request.state.auth_method = "api_key" if provided_key else "anonymous"

        request.state.role = role
        request.state.capabilities = (
            list(key_capabilities)
            if key_capabilities is not None
            else access_controller.capabilities(role)
        )
        request.state.top_k_max = access_controller.top_k_max(role)
        request.state.allowed_models = access_controller.allowed_models(role)

        # Tenant resolution (issues #48/#223). When identity is enabled the
        # JWT tenant claim / service-account mapping binds the caller; a
        # contradicting X-Tenant-ID is rejected unless the role or key is
        # explicitly allowlisted by tenants.header_override. Identity-disabled
        # deployments keep the legacy trusted-gateway ordering.
        try:
            tenant = tenant_resolver.resolve(
                tenant_header=tenant_header,
                api_key=provided_key,
                principal_tenant=principal.tenant if principal is not None else None,
                principal_role=role if principal is not None else None,
                identity_enabled=effective_identity_enabled,
            )
        except UnknownTenantError as exc:
            return JSONResponse(
                status_code=400,
                content=_error_envelope(
                    str(exc),
                    FailureType.UNKNOWN_TENANT.value,
                    ["unknown_tenant"],
                    request_id,
                ),
                headers={"X-Request-ID": request_id},
            )
        except TenantScopeError as exc:
            audit_logger = getattr(application.state, "audit", None)
            if audit_logger is not None:
                audit_logger.record(
                    event_type="tenant",
                    action="tenant_override",
                    outcome="denied",
                    details={
                        "requested_tenant": exc.requested,
                        "authenticated_tenant": exc.bound,
                        "reason": "header_scope_mismatch",
                    },
                    request_id=request_id,
                    tenant=exc.bound,
                )
            return JSONResponse(
                status_code=403,
                content=_error_envelope(
                    str(exc),
                    FailureType.FORBIDDEN.value,
                    ["forbidden_tenant_scope"],
                    request_id,
                ),
                headers={"X-Request-ID": request_id},
            )
        request.state.tenant = tenant
        request.state.tenant_id = tenant.id
        tenancy_on = bool(getattr(tenant_resolver, "enabled", False))
        attribution = attribution_settings.build(
            tenant=tenant.id if tenancy_on else None,
            workspace=(
                (tenant.workspace if tenancy_on else None)
                or (principal.workspace if principal is not None else None)
            ),
            app=(
                (tenant.app if tenancy_on else None)
                or (principal.app if principal is not None else None)
            ),
            user=principal.subject if principal is not None else None,
            cost_center=(
                (tenant.cost_center if tenancy_on else None)
                or (principal.cost_center if principal is not None else None)
            ),
        )
        request.state.attribution = attribution
        request.state.subject = principal.subject if principal else None
        request.state.workspace = principal.workspace if principal else None
        request.state.app = principal.app if principal else None
        request.state.identity_enabled = effective_identity_enabled

        required = _path_capability(request.url.path, request.method)
        effective_capabilities = list(getattr(request.state, "capabilities", []))
        if required is not None:
            needed = (required,) if isinstance(required, str) else required
            if not any(capability in effective_capabilities for capability in needed):
                return JSONResponse(
                    status_code=403,
                    content=_error_envelope(
                        f"Role '{role}' is not permitted to perform '{needed[0]}'.",
                        FailureType.FORBIDDEN.value,
                        [f"forbidden_{needed[0]}"],
                        request_id,
                    ),
                    headers={"X-Request-ID": request_id},
                )

        effective_scope, rate_key = resolve_rate_key(
            rate_limit_settings.scope,
            api_key=provided_key,
            subject=principal.subject if principal is not None else None,
            tenant=tenant.id,
            role=role,
            client_host=request.client.host if request.client else None,
            tenancy_enabled=tenancy_on,
        )
        decision = application.state.rate_limiter.acquire(rate_key, effective_scope)
        if not decision.allowed:
            telemetry = getattr(application.state, "telemetry", None)
            if telemetry is not None and hasattr(telemetry, "record_rate_limit"):
                telemetry.record_rate_limit(
                    decision.scope, decision.reason, tenant.id
                )
            message = (
                "Concurrent request limit exceeded."
                if decision.reason == "in_flight"
                else "Request rate limit exceeded."
            )
            tags = ["rate_limited", f"rate_limit_{decision.reason}"]
            return JSONResponse(
                status_code=429,
                content=_error_envelope(
                    message, FailureType.RATE_LIMITED.value, tags, request_id
                ),
                headers={
                    "X-Request-ID": request_id,
                    "Retry-After": str(decision.retry_after),
                },
            )

        token = set_attribution(attribution)
        try:
            response = await call_next(request)
        finally:
            application.state.rate_limiter.release(decision)
            reset_attribution(token)
        response.headers["X-Request-ID"] = request_id
        return response

    def _record_query_audit(
        request: Request,
        request_id: str,
        result: dict,
        tenant: Optional[str] = None,
        attribution: Optional[dict] = None,
    ) -> None:
        """Emit governance/policy audit events for a completed query (issue #28).

        Cost-governance rejections and retrieval-policy degradation are recorded
        with their failure taxonomy; successful governance-neutral queries are
        not, to keep the trail focused on decisions rather than every request.

        PII / DLP decisions (issue #54) are always recorded - both redaction and
        block - because "personal data left the system" is exactly the kind of
        event an auditor looks for. Only the **class** and a **count** are
        stored; the matched value never reaches the audit trail.

        Per-request rerank overrides and flagged runs (issue #310) are recorded
        as redacted review/control events. Only override/flag metadata is stored.
        """
        audit = getattr(request.app.state, "audit", None)
        if audit is None or not getattr(audit, "enabled", False):
            return

        _record_pii_audit(
            audit, request_id, result, tenant=tenant, attribution=attribution
        )

        rerank_override = result.get("rerank_override")
        flagged = bool(result.get("flagged", False))
        if rerank_override not in (None, "auto") or flagged:
            audit.record(
                "run_review",
                "flag_run" if flagged else "rerank_override",
                "flagged" if flagged else "applied",
                details={
                    "rerank_override": rerank_override or "auto",
                    "rerank_applied": bool(result.get("rerank_applied", False)),
                    "flagged": flagged,
                },
                request_id=request_id,
                tenant=tenant,
                attribution=attribution,
            )

        failure_type = result.get("failure_type")
        failure_tags = list(result.get("failure_tags") or [])
        if not failure_type and not failure_tags:
            return
        cost = result.get("cost") or {}
        audit.record(
            "governance",
            "cost_check",
            "denied" if failure_type else "degraded",
            details={
                "failure_type": failure_type,
                "failure_tags": failure_tags,
                "cost_usd": float(cost.get("estimated_cost_usd") or 0.0),
                "rerank_applied": bool(result.get("rerank_applied", False)),
                "flagged": flagged,
            },
            request_id=request_id,
            tenant=tenant,
            attribution=attribution,
        )

    def _execute_query(
        request: Request,
        payload: QueryRequest,
        request_id: Optional[str] = None,
    ) -> tuple[dict, int]:
        """Run one query and return (result envelope, http status).

        Failures never raise: the caller decides how to present the envelope so
        a batch can keep going after an individual query fails (issue #39).
        """
        request_id = request_id or getattr(request.state, "request_id", None) or str(uuid.uuid4())
        pipeline = getattr(request.app.state, "pipeline", None)
        rerank_override = (
            "auto" if payload.rerank is None else ("on" if payload.rerank else "off")
        )
        if pipeline is None:
            envelope = _error_envelope(
                "Pipeline is not ready.", FailureType.NOT_READY.value, [], request_id
            )
            envelope.update(
                {
                    "rerank_override": rerank_override,
                    "rerank_applied": False,
                    "flagged": bool(payload.flag_run),
                }
            )
            return envelope, 503
        # RBAC persona cap: clamp retrieval depth to the role's top_k_max (#29).
        role_top_k_max = getattr(request.state, "top_k_max", None)
        tenant = getattr(request.state, "tenant", None)
        tenancy_enabled = bool(getattr(tenant_resolver, "enabled", False))
        tenant_id = getattr(tenant, "id", None) if tenancy_enabled else None
        attribution = getattr(request.state, "attribution", None)
        if not isinstance(attribution, AttributionContext):
            attribution = AttributionContext()
        effective_top_k = payload.top_k
        if effective_top_k is None and tenant_id is not None:
            overlay_top_k = tenant_resolver.overlay(tenant_id, "retrieval").get("top_k")
            if isinstance(overlay_top_k, int):
                effective_top_k = overlay_top_k
        tenant_top_k_max = getattr(tenant, "top_k_max", None) if tenancy_enabled else None
        for cap in (role_top_k_max, tenant_top_k_max):
            if cap is not None:
                effective_top_k = cap if effective_top_k is None else min(effective_top_k, cap)

        history = getattr(request.app.state, "history", None)

        # Per-tenant budget cap (issue #48): how much this tenant has spent in
        # the retained history window. Enforced before spending more.
        budget_cap = getattr(tenant, "budget_cap_usd", None) if tenancy_enabled else None
        if budget_cap is not None and history is not None:
            spent = history.spend_window(tenant_id)["total_cost_usd"]
            if spent >= float(budget_cap):
                envelope = _error_envelope(
                    f"Tenant '{tenant_id}' has reached its budget cap "
                    f"({spent:.6f} >= {float(budget_cap):.6f} USD).",
                    FailureType.COST_LIMIT_EXCEEDED.value,
                    ["tenant_budget_exceeded"],
                    request_id,
                )
                envelope.update(
                    {
                        "tenant": tenant_id,
                        "workspace": getattr(tenant, "workspace", None),
                        "app": getattr(tenant, "app", None),
                        "attribution": attribution.dimensions(),
                        "rerank_override": rerank_override,
                        "rerank_applied": False,
                        "flagged": bool(payload.flag_run),
                    }
                )
                flagged_runs = getattr(request.app.state, "flagged_runs", None)
                if payload.flag_run and flagged_runs is not None:
                    try:
                        flagged_runs.record(
                            request_id=request_id,
                            query=payload.query,
                            result=envelope,
                            tenant=tenant_id,
                            owner=operation_owner(request),
                            workspace=getattr(tenant, "workspace", None)
                            if tenancy_enabled
                            else None,
                            app=getattr(tenant, "app", None) if tenancy_enabled else None,
                            rerank_override=payload.rerank,
                        )
                    except Exception:
                        pass
                _record_query_audit(
                    request,
                    request_id,
                    envelope,
                    tenant=tenant_id,
                    attribution=attribution.dimensions(),
                )
                return envelope, 402

        # Attribution is request-scoped (set by the middleware via the context
        # variable) so the pipeline picks it up without every builder having to
        # accept a new keyword argument. Keeps legacy pipeline surfaces working.
        pipeline_kwargs: dict = {}
        if tenancy_enabled:
            pipeline_kwargs.update(
                {
                    "tenant": tenant_id,
                    "workspace": getattr(tenant, "workspace", None),
                    "app": getattr(tenant, "app", None),
                }
            )
        acl_settings = getattr(request.app.state, "acl", None)
        if acl_settings is not None and acl_settings.enabled:
            # Permission-aware retrieval (issue #51): the caller's resolved role
            # and directory groups travel with the request; the pipeline filters
            # retrieved candidates before prompt construction.
            pipeline_kwargs.update(
                {
                    "role": getattr(request.state, "role", None),
                    "groups": list(getattr(request.state, "groups", None) or []),
                }
            )
        run_kwargs = dict(pipeline_kwargs)
        try:
            import inspect

            run_params = inspect.signature(pipeline.run).parameters
            if payload.rerank is not None and (
                "rerank" in run_params
                or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in run_params.values())
            ):
                run_kwargs["rerank"] = payload.rerank
        except (TypeError, ValueError):  # pragma: no cover - legacy callables
            pass
        try:
            result = pipeline.run(
                payload.query,
                top_k=effective_top_k,
                raise_on_failure=False,
                request_id=request_id,
                **run_kwargs,
            )
        except Exception as exc:  # pragma: no cover - defensive
            envelope = _error_envelope(
                str(exc), FailureType.UNKNOWN_FAILURE.value, [], request_id
            )
            envelope.update(
                {
                    "rerank_override": rerank_override,
                    "rerank_applied": False,
                    "flagged": bool(payload.flag_run),
                }
            )
            flagged_runs = getattr(request.app.state, "flagged_runs", None)
            if payload.flag_run and flagged_runs is not None:
                try:
                    flagged_runs.record(
                        request_id=request_id,
                        query=payload.query,
                        result=envelope,
                        tenant=tenant_id,
                        owner=operation_owner(request),
                        workspace=getattr(tenant, "workspace", None)
                        if tenancy_enabled
                        else None,
                        app=getattr(tenant, "app", None) if tenancy_enabled else None,
                        rerank_override=payload.rerank,
                    )
                except Exception:
                    pass
            if history is not None:
                history.record(
                    request_id,
                    envelope,
                    tenant=tenant_id,
                    attribution=attribution.dimensions(),
                )
            telemetry = getattr(request.app.state, "telemetry", None)
            if telemetry is not None:
                telemetry.record(envelope)
            _record_query_audit(
                request,
                request_id,
                envelope,
                tenant=tenant_id,
                attribution=attribution.dimensions(),
            )
            return envelope, 500

        # Every response carries the attribution dimensions (default when a
        # lightweight/legacy pipeline does not populate them).
        result.setdefault("attribution", attribution.dimensions())

        if history is not None:
            history.record(
                request_id,
                result,
                tenant=tenant_id,
                attribution=attribution.dimensions(),
            )

        telemetry = getattr(request.app.state, "telemetry", None)
        if telemetry is not None:
            telemetry.record(result)

        # Ensure flagged runs are visible to the audit/evidence trail (#311):
        # the pipeline always returns ``flagged=False`` mid-run, so reflect the
        # caller's flag before recording the audit decision.
        result["flagged"] = bool(payload.flag_run)
        _record_query_audit(
            request,
            request_id,
            result,
            tenant=tenant_id,
            attribution=attribution.dimensions(),
        )

        flagged_runs = getattr(request.app.state, "flagged_runs", None)
        if payload.flag_run and flagged_runs is not None:
            try:
                flagged_runs.record(
                    request_id=request_id,
                    query=payload.query,
                    result=result,
                    tenant=tenant_id,
                    owner=operation_owner(request),
                    workspace=getattr(tenant, "workspace", None) if tenancy_enabled else None,
                    app=getattr(tenant, "app", None) if tenancy_enabled else None,
                    rerank_override=payload.rerank,
                )
            except Exception:
                pass

        payload_dict = dict(result)
        payload_dict.setdefault("error", None)
        payload_dict.setdefault("failure_type", None)
        payload_dict.setdefault("rerank_applied", False)
        payload_dict.setdefault("flagged", False)
        payload_dict["request_id"] = request_id
        payload_dict["flagged"] = bool(payload.flag_run)
        if not payload.include_trace:
            payload_dict.pop("observability", None)

        if payload_dict.get("error"):
            failure_type = payload_dict.get("failure_type")
            if failure_type == FailureType.COST_LIMIT_EXCEEDED.value:
                status_code = 402
            elif failure_type == FailureType.QUERY_TOO_LONG.value:
                status_code = 400
            elif failure_type in (
                FailureType.GUARDRAIL_INPUT_BLOCKED.value,
                FailureType.GUARDRAIL_OUTPUT_BLOCKED.value,
            ):
                status_code = 403
            else:
                status_code = 500
            return payload_dict, status_code
        return payload_dict, 200

    def _run_query(request: Request, payload: QueryRequest) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or str(uuid.uuid4())
        body, status_code = _execute_query(request, payload, request_id)
        return JSONResponse(status_code=status_code, content=body)

    @application.get("/health")
    def health():
        return {"status": "ok"}

    @application.get("/v1/access", response_model=AccessResponse)
    def access_endpoint(request: Request):
        """Report the calling persona's role and effective permissions (#29)."""
        role = getattr(request.state, "role", access_controller.default_role)
        info = access_controller.describe(role)
        tenant = getattr(request.state, "tenant", None)
        return AccessResponse(
            enabled=access_controller.enabled,
            role=info["role"],
            capabilities=getattr(request.state, "capabilities", info["capabilities"]),
            top_k_max=info["top_k_max"],
            allowed_models=info["allowed_models"],
        tenant=(
            TenantInfo(**tenant_resolver.describe(tenant.id))
            if tenant is not None
            else None
        ),
        identity_enabled=getattr(request.state, "identity_enabled", identity_resolver.enabled),
        auth_method=getattr(request.state, "auth_method", "anonymous"),
        subject=getattr(request.state, "subject", None),
        groups=getattr(request.state, "groups", []),
        workspace=getattr(request.state, "workspace", None),
        app=getattr(request.state, "app", None),
        request_id=getattr(request.state, "request_id", None),
    )

    @application.get("/v1/tenants", response_model=TenantsResponse)
    def tenants_endpoint(request: Request):
        """Introspect tenant configuration and the caller's resolved tenant (#48)."""
        tenant = getattr(request.state, "tenant", None)
        current = TenantInfo(
            **tenant_resolver.describe(tenant.id if tenant is not None else tenant_resolver.default_tenant)
        )
        return TenantsResponse(
            enabled=tenant_resolver.enabled,
            default_tenant=tenant_resolver.default_tenant,
            current=current,
            tenants=[TenantInfo(**item) for item in tenant_resolver.describe_all()],
            header_override=tenant_resolver.describe_header_override(
                role=getattr(request.state, "role", None),
                api_key=request.headers.get("X-API-Key"),
            ),
            request_id=getattr(request.state, "request_id", None),
        )

    @application.get("/v1/admin/tenants", response_model=AdminTenantListResponse)
    def admin_tenants_list(request: Request):
        role = getattr(request.state, "role", access_controller.default_role)
        if not access_controller.has_capability(role, "tenant_admin") and not access_controller.has_capability(role, "rebuild"):
            return JSONResponse(
                status_code=403,
                content=_error_envelope(
                    error="admin capability required",
                    failure_type=FailureType.UNKNOWN_FAILURE.value,
                    failure_tags=["forbidden", "admin_required"],
                    request_id=getattr(request.state, "request_id", str(uuid.uuid4())),
                ),
            )
        redactor = getattr(request.app.state, "redactor", None)
        tenants = []
        for item in tenant_resolver.describe_all():
            t = dict(item)
            if redactor is not None:
                t = redactor.redact_obj(t)
            tenants.append(t)
        return AdminTenantListResponse(
            enabled=tenant_resolver.enabled,
            tenants=tenants,
            request_id=getattr(request.state, "request_id", None),
        )

    @application.post("/v1/admin/tenants/{tenant_id}", response_model=AdminTenantListResponse)
    def admin_tenants_update(tenant_id: str, payload: TenantUpdateRequest, request: Request):
        role = getattr(request.state, "role", access_controller.default_role)
        if not access_controller.has_capability(role, "tenant_admin") and not access_controller.has_capability(role, "rebuild"):
            return JSONResponse(
                status_code=403,
                content=_error_envelope(
                    error="admin capability required",
                    failure_type=FailureType.UNKNOWN_FAILURE.value,
                    failure_tags=["forbidden", "admin_required"],
                    request_id=getattr(request.state, "request_id", str(uuid.uuid4())),
                ),
            )
        redactor = getattr(request.app.state, "redactor", None)
        updated = []
        for item in tenant_resolver.describe_all():
            t = dict(item)
            if t.get("id") == tenant_id:
                data = payload.model_dump(exclude_none=True)
                t.update(data)
            if redactor is not None:
                t = redactor.redact_obj(t)
            updated.append(t)
        return AdminTenantListResponse(
            enabled=tenant_resolver.enabled,
            tenants=updated,
            request_id=getattr(request.state, "request_id", None),
        )

    @application.get("/v1/admin/users", response_model=AdminUserListResponse)
    def admin_users_list(request: Request):
        role = getattr(request.state, "role", access_controller.default_role)
        if not access_controller.has_capability(role, "identity_read") and not access_controller.has_capability(role, "rebuild"):
            return JSONResponse(
                status_code=403,
                content=_error_envelope(
                    error="admin capability required",
                    failure_type=FailureType.UNKNOWN_FAILURE.value,
                    failure_tags=["forbidden", "admin_required"],
                    request_id=getattr(request.state, "request_id", str(uuid.uuid4())),
                ),
            )
        redactor = getattr(request.app.state, "redactor", None)
        users = []
        if identity_resolver is not None and getattr(identity_resolver, "directory", None) is not None:
            directory = identity_resolver.directory
            for user in getattr(directory, "_users", {}).values():
                u = {
                    "id": getattr(user, "id", None),
                    "userName": getattr(user, "userName", None),
                    "active": getattr(user, "active", True),
                    "groups": list(getattr(user, "groups", []) or []),
                    "role": getattr(user, "role", None),
                }
                if redactor is not None:
                    u = redactor.redact_obj(u)
                users.append(u)
        return AdminUserListResponse(
            enabled=identity_resolver.enabled if identity_resolver is not None else False,
            users=users,
            request_id=getattr(request.state, "request_id", None),
        )

    @application.get("/ready")
    def ready(request: Request):
        pipeline = getattr(request.app.state, "pipeline", None)
        if getattr(request.app.state, "ready", False) and pipeline is not None:
            repositories = getattr(request.app.state, "repositories", None)
            return {
                "status": "ready",
                "config_revision": int(getattr(request.app.state, "config_revision", 0)),
                "components": describe_pipeline(pipeline),
                "repositories": (
                    repositories.health()
                    if repositories is not None
                    else {"status": "unavailable"}
                ),
            }
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "reason": "pipeline not initialised"},
        )

    @application.post("/v1/query")
    def query_v1(request: Request, payload: QueryRequest):
        return _run_query(request, payload)

    @application.post("/query")
    def query_legacy(request: Request, payload: QueryRequest):
        return _run_query(request, payload)

    @application.post("/v1/query:batch")
    def query_batch(request: Request, payload: BatchQueryRequest):
        base_request_id = getattr(request.state, "request_id", None) or str(uuid.uuid4())

        if len(payload.queries) > max_batch_size:
            return JSONResponse(
                status_code=400,
                content=_error_envelope(
                    f"Batch size {len(payload.queries)} exceeds max_batch_size {max_batch_size}.",
                    FailureType.BATCH_TOO_LARGE.value,
                    [FailureType.BATCH_TOO_LARGE.value],
                    base_request_id,
                ),
            )

        pipeline = getattr(request.app.state, "pipeline", None)
        if pipeline is None:
            return JSONResponse(
                status_code=503,
                content=_error_envelope(
                    "Pipeline is not ready.",
                    FailureType.NOT_READY.value,
                    [],
                    base_request_id,
                ),
            )

        results = []
        if payload.parallel and len(payload.queries) > 1:
            # Parallel inference: run all queries through a bounded thread pool,
            # preserving input order (issue #27).
            from concurrent.futures import ThreadPoolExecutor

            workers = min(payload.max_workers or batch_max_workers, len(payload.queries))
            workers = max(1, min(workers, batch_max_workers))

            def _run_one(index: int, query: str):
                item_request = QueryRequest(
                    query=query,
                    top_k=payload.top_k,
                    include_trace=payload.include_trace,
                    rerank=payload.rerank,
                    flag_run=payload.flag_run,
                )
                return _execute_query(
                    request, item_request, f"{base_request_id}-{index}"
                )[0]

            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [
                    pool.submit(_run_one, index, query)
                    for index, query in enumerate(payload.queries)
                ]
                results = [future.result() for future in futures]
        else:
            for index, query in enumerate(payload.queries):
                item_request = QueryRequest(
                    query=query,
                    top_k=payload.top_k,
                    include_trace=payload.include_trace,
                    rerank=payload.rerank,
                    flag_run=payload.flag_run,
                )
                body, _status = _execute_query(
                    request, item_request, f"{base_request_id}-{index}"
                )
                results.append(body)

        succeeded = sum(1 for item in results if not item.get("error"))
        by_failure_type: dict = {}
        for item in results:
            failure_type = item.get("failure_type")
            if failure_type:
                by_failure_type[failure_type] = by_failure_type.get(failure_type, 0) + 1

        total_cost = sum(
            float((item.get("cost") or {}).get("estimated_cost_usd") or 0.0)
            for item in results
        )
        total_latency = sum(
            float((item.get("latency") or {}).get("total_ms") or 0.0)
            for item in results
        )

        return JSONResponse(
            status_code=200,
            content={
                "results": results,
                "summary": {
                    "batch_size": len(results),
                    "succeeded": succeeded,
                    "failed": len(results) - succeeded,
                    "by_failure_type": by_failure_type,
                    "total_cost_usd": round(total_cost, 6),
                    "total_latency_ms": round(total_latency, 4),
                },
                "request_id": base_request_id,
            },
        )

    def _introspection(request: Request):
        service = getattr(request.app.state, "introspect", None)
        if service is None:
            request_id = getattr(request.state, "request_id", None) or str(uuid.uuid4())
            return None, JSONResponse(
                status_code=503,
                content=_error_envelope(
                    "Introspection is not ready.",
                    FailureType.NOT_READY.value,
                    [],
                    request_id,
                ),
            )
        return service, None

    @application.get("/v1/config", response_model=EffectiveConfigResponse)
    def config_endpoint(request: Request):
        service, error = _introspection(request)
        if error is not None:
            return error
        return EffectiveConfigResponse(config=service.effective_config())

    @application.get("/v1/models", response_model=ModelsResponse)
    def models_endpoint(request: Request):
        service, error = _introspection(request)
        if error is not None:
            return error
        return ModelsResponse(**service.list_models())

    @application.get("/v1/embedding-models", response_model=EmbeddingModelsResponse)
    def embedding_models_endpoint(request: Request):
        service, error = _introspection(request)
        if error is not None:
            return error
        return EmbeddingModelsResponse(**service.list_embedding_models())

    @application.get("/v1/retrievers", response_model=RetrieversResponse)
    def retrievers_endpoint(request: Request):
        service, error = _introspection(request)
        if error is not None:
            return error
        return RetrieversResponse(**service.list_retrievers())

    @application.get("/v1/rerankers", response_model=RerankersResponse)
    def rerankers_endpoint(request: Request):
        service, error = _introspection(request)
        if error is not None:
            return error
        return RerankersResponse(**service.list_rerankers())

    @application.get("/v1/evaluators", response_model=EvaluatorsResponse)
    def evaluators_endpoint(request: Request):
        service, error = _introspection(request)
        if error is not None:
            return error
        return EvaluatorsResponse(**service.list_evaluators())

    @application.get("/v1/guardrails", response_model=GuardrailsResponse)
    def guardrails_endpoint(request: Request):
        service, error = _introspection(request)
        if error is not None:
            return error
        return GuardrailsResponse(**service.list_guardrails())

    register_evaluation_routes(application, _error_envelope)
    register_whatif_routes(application, _error_envelope)

    def _record_operation_completion(request: Request, final: dict) -> None:
        """Record only runner-level exceptions.

        `_execute_query` already records normal successful/governed results in
        history, telemetry and audit; re-recording them here would double-count.
        """
        result = final.get("result")
        if isinstance(result, dict) and result:
            return
        request_id = str(final.get("id") or final.get("request_id") or "")
        current_attribution = getattr(request.state, "attribution", None)
        attribution = (
            current_attribution.dimensions()
            if isinstance(current_attribution, AttributionContext)
            else None
        )
        envelope = _error_envelope(
            str(final.get("error") or "Async operation failed."),
            final.get("failure_type") or FailureType.UNKNOWN_FAILURE.value,
            list(final.get("failure_tags") or []),
            request_id,
        )
        envelope.update(
            {
                "attribution": attribution,
                "observability": {"request_id": request_id, "status": "failed"},
            }
        )
        tenant = getattr(request.state, "tenant_id", None)
        history = getattr(request.app.state, "history", None)
        if history is not None and request_id:
            history.record(request_id, envelope, tenant=tenant, attribution=attribution)
        telemetry = getattr(request.app.state, "telemetry", None)
        if telemetry is not None:
            telemetry.record(envelope)
        _record_query_audit(
            request, request_id, envelope, tenant=tenant, attribution=attribution
        )

    register_operations_routes(
        application,
        error_envelope=_error_envelope,
        execute_query=_execute_query,
        on_complete=_record_operation_completion,
    )
    register_ops_routes(application, _error_envelope)
    register_audit_routes(application, _error_envelope)
    register_approval_routes(application, _error_envelope)
    register_auth_provider_routes(application, _error_envelope)
    register_api_key_routes(application, _error_envelope)
    register_admin_routes(application, _error_envelope)
    register_scim_routes(application, _error_envelope)

    return application


app = create_app()
