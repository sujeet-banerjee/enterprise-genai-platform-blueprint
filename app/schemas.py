"""Typed response models for the introspection API (issue #35).

Every endpoint in `app/main.py` declares a `response_model` from this module so
the OpenAPI schema in `/docs` is self-describing.
"""

from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field


class ModelInfo(BaseModel):
    name: str
    active: bool
    provider: Optional[str] = None
    context_window: Optional[int] = None
    input_cost_per_1k: Optional[float] = None
    output_cost_per_1k: Optional[float] = None


class ActiveModelConfig(BaseModel):
    name: str
    context_window: Optional[int] = None
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    max_new_tokens: Optional[int] = None
    stop: Optional[Any] = None
    input_cost_per_1k: Optional[float] = None
    output_cost_per_1k: Optional[float] = None


class ModelsResponse(BaseModel):
    active: str
    models: List[ModelInfo]
    active_config: ActiveModelConfig


class EmbeddingModelInfo(BaseModel):
    name: str
    active: bool
    provider: Optional[str] = None
    model_name: Optional[str] = None
    dimension: Optional[int] = None


class EmbeddingModelsResponse(BaseModel):
    active: Optional[str] = None
    embedding_models: List[EmbeddingModelInfo]


class RetrieverInfo(BaseModel):
    key: str
    provider: Optional[str] = None
    options: Dict[str, Any] = {}


class RetrieversResponse(BaseModel):
    default_retriever: Optional[str] = None
    similarity_metric: Optional[str] = None
    providers: List[str] = []
    retrievers: List[RetrieverInfo] = []


class RerankerInfo(BaseModel):
    key: str
    provider: Optional[str] = None
    options: Dict[str, Any] = {}


class RerankersResponse(BaseModel):
    enabled: bool = True
    active_reranker: Optional[str] = None
    providers: List[str] = []
    rerankers: List[RerankerInfo] = []


class EvaluatorInfo(BaseModel):
    key: str
    provider: Optional[str] = None
    options: Dict[str, Any] = {}


class EvaluatorsResponse(BaseModel):
    enabled: bool = True
    active_evaluator: Optional[str] = None
    providers: List[str] = []
    evaluators: List[EvaluatorInfo] = []


class GuardrailInfo(BaseModel):
    """One resolved guardrail in an input/output chain (issue #86)."""

    provider: str
    type: Optional[str] = None
    stage: Optional[str] = None
    options: Dict[str, Any] = {}


class GuardrailsResponse(BaseModel):
    enabled: bool = False
    profile: str = "none"
    providers: List[str] = []
    input: List[GuardrailInfo] = []
    output: List[GuardrailInfo] = []
    errors: List[str] = []


class GuardrailDecisionRecord(BaseModel):
    """One redacted guardrail decision (issue #313)."""

    request_id: str
    tenant: Optional[str] = None
    guardrail: str
    decision: str
    stage: str = ""
    labels: List[str] = []
    reason: Optional[str] = None
    timestamp: float = 0.0
    replayed: bool = False


class GuardrailDecisionsResponse(BaseModel):
    decisions: List[GuardrailDecisionRecord] = []
    total: int = 0
    page: int = 1
    page_size: int = 50
    pages: int = 0
    has_more: bool = False
    filters: Dict[str, Any] = {}
    since: Optional[float] = None
    until: Optional[float] = None
    tenant: Optional[str] = None
    request_id: Optional[str] = None


class EffectiveConfigResponse(BaseModel):
    """Redacted effective configuration."""

    config: Dict[str, Any] = {}


class QueryRequest(BaseModel):
    query: str = Field(
        ..., min_length=1, description="The user query to run through the RAG pipeline."
    )
    top_k: Optional[int] = Field(
        None, ge=1, description="Override the number of retrieved documents."
    )
    include_trace: bool = Field(
        True, description="Include the redacted observability trace in the response."
    )
    rerank: Optional[bool] = Field(
        None,
        description="Override reranking.enabled for this request: true forces it on, false skips it.",
    )
    flag_run: bool = Field(
        False,
        description="Persist metadata-only evidence for this run for later review.",
    )


class OperationSubmitRequest(QueryRequest):
    """Async query submission (issue #279)."""


class OperationStatusResponse(BaseModel):
    id: str
    request_id: Optional[str] = None
    kind: str
    status: str
    stage: Optional[str] = None
    created_at: Optional[float] = None
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    updated_at: Optional[float] = None
    progress: Dict[str, Any] = {}
    tenant: Optional[str] = None
    workspace: Optional[str] = None
    app: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    failure_type: Optional[str] = None
    failure_tags: List[str] = []


class OperationSubmitResponse(OperationStatusResponse):
    pass


class OperationEvent(BaseModel):
    timestamp: Optional[float] = None
    status: Optional[str] = None
    stage: Optional[str] = None
    message: Optional[str] = None
    percent: Optional[int] = None
    failure_type: Optional[str] = None
    failure_tags: List[str] = []
    request_id: Optional[str] = None
    kind: Optional[str] = None
    tenant: Optional[str] = None


class OperationEventsResponse(BaseModel):
    events: List[OperationEvent] = []
    count: int = 0
    request_id: Optional[str] = None


class OperationListResponse(BaseModel):
    operations: List[OperationStatusResponse] = []
    count: int = 0
    total: int = 0
    page: int = 1
    page_size: int = 0
    has_more: bool = False
    request_id: Optional[str] = None


class EvaluateRequest(BaseModel):
    query: str
    response: str
    retrieved_docs: Optional[List[Union[str, Dict[str, Any]]]] = None
    ground_truth: Optional[Union[str, List[str]]] = None
    evaluator: Optional[str] = None
    top_k: Optional[int] = Field(default=None, ge=1, le=50)


class EvaluateResponse(BaseModel):
    evaluator: str
    evaluator_key: Optional[str] = None
    metrics: Dict[str, Any] = {}
    ground_truth: Optional[Union[str, List[str]]] = None
    ground_truth_used: bool = False
    num_retrieved_docs: int = 0
    docs_source: str = "request"
    request_id: Optional[str] = None


class ExperimentLaunchRequest(BaseModel):
    kind: Literal["single", "compare_embedding_models", "compare_chunking_strategies"] = "single"
    query: str
    docs: Optional[List[Union[str, Dict[str, Any]]]] = None
    documents_path: Optional[str] = None
    embedding_model: Optional[str] = None
    chunk_strategy: Optional[str] = None
    retriever_backend: Optional[str] = None
    use_reranker: Optional[bool] = None
    top_k: int = Field(default=3, ge=1, le=50)
    strategies: Optional[List[str]] = None
    model_names: Optional[List[str]] = None


class ExperimentLaunchResponse(BaseModel):
    id: str
    kind: str
    status: str
    tenant: Optional[str] = None
    request_id: Optional[str] = None


class ExperimentStatusResponse(BaseModel):
    id: str
    kind: str
    status: str
    tenant: Optional[str] = None
    created_at: float
    finished_at: Optional[float] = None
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    failure_type: Optional[str] = None
    request_id: Optional[str] = None


class RebuildOverrides(BaseModel):
    """Candidate configuration deltas for a runtime pipeline rebuild."""

    model_config = ConfigDict(extra="forbid")

    active_model: Optional[str] = None
    active_embedding_model: Optional[str] = None
    default_retriever: Optional[str] = None
    similarity_metric: Optional[str] = None
    top_k: Optional[int] = Field(default=None, ge=1, le=50)


class RebuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    overrides: RebuildOverrides = RebuildOverrides()
    governance: Optional[Dict[str, Any]] = None
    allow_governance_override: bool = False


class RebuildComponents(BaseModel):
    llm: Optional[str] = None
    retriever: Optional[str] = None
    reranker: Optional[str] = None
    evaluator: Optional[str] = None
    query_expander: Optional[str] = None


class RebuildResponse(BaseModel):
    status: str = "rebuilt"
    config_revision: int
    components: RebuildComponents
    applied_overrides: Dict[str, Any] = {}
    governance_overrides_applied: bool = False
    effective_config: Dict[str, Any] = {}
    request_id: Optional[str] = None


class RebuildAndRunRequest(BaseModel):
    """Async rebuild-and-run request (issue #317).

    Combines the ``/v1/pipeline:rebuild`` overrides with a single query so the
    whole swap-then-run flow is tracked as one bounded async operation.
    """

    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        ..., min_length=1, description="The query to run on the rebuilt pipeline."
    )
    top_k: Optional[int] = Field(
        None, ge=1, description="Override the number of retrieved documents."
    )
    include_trace: bool = Field(
        True, description="Include the redacted observability trace in the result."
    )
    rerank: Optional[bool] = Field(
        None,
        description="Override reranking.enabled for this query: true forces it on, false skips it.",
    )
    flag_run: bool = Field(
        False, description="Persist metadata-only evidence for the query run."
    )
    overrides: RebuildOverrides = RebuildOverrides()
    governance: Optional[Dict[str, Any]] = None
    allow_governance_override: bool = False


class LatencyStat(BaseModel):
    count: int = 0
    mean: Optional[float] = None
    p50: Optional[float] = None
    p95: Optional[float] = None


class GovernanceStatusResponse(BaseModel):
    enabled: bool = True
    max_cost_per_request_usd: Optional[float] = None
    safety_margin_tokens: Optional[int] = None
    avg_chunk_tokens: Optional[int] = None
    window: Dict[str, Any] = {}
    window_seconds: Optional[float] = None
    since: Optional[float] = None
    until: Optional[float] = None
    app: Optional[str] = None
    user: Optional[str] = None
    model: Optional[str] = None
    tenant: Optional[str] = None
    request_id: Optional[str] = None


class MetricsResponse(BaseModel):
    total_runs: int = 0
    success_count: int = 0
    failure_count: int = 0
    failure_rate: float = 0.0
    latency_ms: Dict[str, LatencyStat] = {}
    total_latency_ms: LatencyStat = LatencyStat()
    failures_by_type: Dict[str, int] = {}
    failures_by_tag: Dict[str, int] = {}
    cost: Dict[str, Any] = {}
    guardrails: Dict[str, Any] = {}
    eval: Dict[str, Any] = {}
    operations: Dict[str, Any] = {}
    window_seconds: Optional[float] = None
    since: Optional[float] = None
    until: Optional[float] = None
    filters: Dict[str, Any] = {}
    tenant: Optional[str] = None
    request_id: Optional[str] = None


class ModelSeriesPoint(BaseModel):
    bucket_start: float = 0.0
    requests: int = 0
    failures: int = 0
    cost_usd: float = 0.0
    mean_latency_ms: Optional[float] = None


class ModelSeriesEntry(BaseModel):
    model: str = "unknown"
    requests: int = 0
    successes: int = 0
    failures: int = 0
    cost_usd: float = 0.0
    latency_ms: LatencyStat = LatencyStat()
    series: List[ModelSeriesPoint] = []


class ModelSeriesResponse(BaseModel):
    models: List[ModelSeriesEntry] = []
    window_seconds: Optional[float] = None
    since: Optional[float] = None
    until: Optional[float] = None
    bucket_seconds: float = 0.0
    max_points: int = 0
    filters: Dict[str, Any] = {}
    tenant: Optional[str] = None
    request_id: Optional[str] = None


class EvalTrendsResponse(BaseModel):
    num_points: int = 0
    series: Dict[str, Any] = {}
    summaries: Dict[str, Any] = {}
    tenant: Optional[str] = None
    request_id: Optional[str] = None


class EvalAlertsResponse(BaseModel):
    num_alerts: int = 0
    thresholds: Dict[str, Any] = {}
    alerts: List[Dict[str, Any]] = []
    regression_enabled: bool = False
    tenant: Optional[str] = None
    request_id: Optional[str] = None

class AuditEventsResponse(BaseModel):
    enabled: bool = False
    count: int = 0
    total: int = 0
    events: List[Dict[str, Any]] = []
    request_id: Optional[str] = None


class AuditChainSegment(BaseModel):
    sequence: Optional[int] = None
    prev_hash: Optional[str] = None
    hash: Optional[str] = None


class AuditEvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    request_id: str
    event_count: int = 0
    first_sequence: Optional[int] = None
    last_sequence: Optional[int] = None
    chain_segment: List[AuditChainSegment] = Field(default_factory=list)
    verification: Dict[str, Any] = Field(default_factory=dict)
    config_revision: Optional[Any] = None
    trace: Dict[str, Any] = Field(default_factory=dict)
    summary: Dict[str, Any] = Field(default_factory=dict)


class AuditEvidenceResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: int = 1
    request: Optional[AuditEvidenceRequest] = None
    chain: Dict[str, Any] = Field(default_factory=dict)
    request_id: Optional[str] = None


class TraceStage(BaseModel):
    """One executed pipeline stage in the trace timeline (issue #311)."""

    name: str
    start_ms: float = 0.0
    duration_ms: float = 0.0
    share_pct: float = 0.0
    status: str = "success"
    span_id: Optional[str] = None


class TraceResponse(BaseModel):
    """Redacted trace payload; extra historical fields are preserved."""

    model_config = ConfigDict(extra="allow")

    request_id: Optional[str] = None
    status: Optional[str] = None
    stages: List[TraceStage] = Field(default_factory=list)


class AuditPurgeRequest(BaseModel):
    """Retention purge trigger (issue #55); ``now`` is epoch or ISO-8601."""

    model_config = ConfigDict(extra="forbid")

    now: Optional[Union[float, str]] = None


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    decided_by: Optional[str] = None
    note: Optional[str] = None


class ApprovalSLA(BaseModel):
    due_at: Optional[float] = None
    breached: bool = False
    remaining_seconds: Optional[float] = None


class ApprovalEvidence(BaseModel):
    kind: Literal["trace_id", "audit_request", "run_id"]
    ref: str
    label: str


class ApprovalRequestResponse(BaseModel):
    request_id: str
    action: str
    status: str
    reason: str = ""
    context: Dict[str, Any] = {}
    policy: Dict[str, Any] = {}
    tenant: Optional[str] = None
    requester: Optional[str] = None
    workspace: Optional[str] = None
    app: Optional[str] = None
    created_at: float
    updated_at: Optional[float] = None
    decided_at: Optional[float] = None
    decided_by: Optional[str] = None
    decision_note: Optional[str] = None
    sla: ApprovalSLA = ApprovalSLA()
    evidence: List[ApprovalEvidence] = []


class ApprovalDecisionRecord(BaseModel):
    request_id: str
    decision: str
    decided_by: Optional[str] = None
    note: Optional[str] = None
    decided_at: Optional[float] = None


class ApprovalHistoryResponse(BaseModel):
    request_id: str
    count: int = 0
    decisions: List[ApprovalDecisionRecord] = []


class ApprovalBulkDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_ids: List[str] = Field(min_length=1)
    decision: Literal["approved", "rejected"]
    decided_by: Optional[str] = None
    reason: Optional[str] = None


class ApprovalBulkDecisionResult(BaseModel):
    request_id: str
    status: str
    applied: bool = False
    failure_type: Optional[str] = None
    message: Optional[str] = None


class ApprovalBulkDecisionResponse(BaseModel):
    decision: str
    total: int = 0
    applied: int = 0
    skipped: int = 0
    failed: int = 0
    results: List[ApprovalBulkDecisionResult] = []
    request_id: Optional[str] = None


class ApprovalListResponse(BaseModel):
    enabled: bool = False
    count: int = 0
    total: int = 0
    page: int = 1
    page_size: int = 50
    pages: int = 0
    sort_by: str = "created_at"
    order: str = "desc"
    requests: List[ApprovalRequestResponse] = []
    request_id: Optional[str] = None


class AttributionStats(BaseModel):
    """Spend/request counters for one attribution dimension value (#50)."""

    requests: int = 0
    failures: int = 0
    cost_usd: float = 0.0


class AttributionReportResponse(BaseModel):
    window_seconds: Optional[float] = None
    since: Optional[float] = None
    until: Optional[float] = None
    app: Optional[str] = None
    user: Optional[str] = None
    model: Optional[str] = None
    total_requests: int = 0
    total_cost_usd: float = 0.0
    by_tenant: Dict[str, AttributionStats] = {}
    by_workspace: Dict[str, AttributionStats] = {}
    by_app: Dict[str, AttributionStats] = {}
    by_user: Dict[str, AttributionStats] = {}
    by_cost_center: Dict[str, AttributionStats] = {}
    tenant: Optional[str] = None
    request_id: Optional[str] = None


class TenantInfo(BaseModel):
    """Tenant identity plus per-tenant policy (issue #48)."""

    id: str
    workspace: str = "default"
    app: str = "default"
    cost_center: Optional[str] = None
    budget_cap_usd: Optional[float] = None
    top_k_max: Optional[int] = None
    allowed_models: Optional[List[str]] = None
    overrides: Dict[str, Any] = {}


class TenantsResponse(BaseModel):
    enabled: bool = False
    default_tenant: str = "default"
    current: TenantInfo
    tenants: List[TenantInfo] = []
    header_override: Dict[str, Any] = {}
    request_id: Optional[str] = None


class AccessResponse(BaseModel):
    enabled: bool = False
    role: str = "admin"
    capabilities: List[str] = []
    top_k_max: Optional[int] = None
    allowed_models: Optional[List[str]] = None
    tenant: Optional[TenantInfo] = None
    identity_enabled: bool = False
    auth_method: str = "anonymous"
    subject: Optional[str] = None
    groups: List[str] = []
    workspace: Optional[str] = None
    app: Optional[str] = None
    request_id: Optional[str] = None


class TenantUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    budget_cap_usd: Optional[float] = None
    top_k_max: Optional[int] = None
    allowed_models: Optional[List[str]] = None
    overrides: Optional[Dict[str, Any]] = None
    workspace: Optional[str] = None
    app: Optional[str] = None
    cost_center: Optional[str] = None
    organization_id: Optional[str] = None


class AdminTenantListResponse(BaseModel):
    enabled: bool = False
    tenants: List[Dict[str, Any]] = []
    request_id: Optional[str] = None


class AdminUserListResponse(BaseModel):
    enabled: bool = False
    users: List[Dict[str, Any]] = []
    request_id: Optional[str] = None


class AdminAuthProviderInfo(BaseModel):
    id: str
    type: str = "oidc"
    preset: Optional[str] = None
    enabled: bool = True
    priority: int = 0
    tenant_scope: List[str] = []
    description: Optional[str] = None
    issuer: Optional[str] = None
    audience: Optional[str] = None
    jwks_uri: Optional[str] = None
    algorithms: List[str] = []
    claims: Dict[str, str] = {}
    group_role_map: Dict[str, str] = {}
    default_role: Optional[str] = None
    allow_anonymous: bool = False
    allow_api_keys: bool = True
    scim_enabled: bool = False


class AdminAuthProvidersResponse(BaseModel):
    enabled: bool = False
    default_provider: Optional[str] = None
    providers: List[AdminAuthProviderInfo] = []
    request_id: Optional[str] = None


class AuthProviderCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    config: Dict[str, Any] = Field(default_factory=dict)


class AuthProviderUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: Dict[str, Any] = Field(default_factory=dict)


class AuthProviderTestResponse(BaseModel):
    ok: bool
    provider_id: Optional[str] = None
    type: Optional[str] = None
    errors: List[str] = []
    tags: List[str] = []
    request_id: Optional[str] = None


class ApiKeyInfo(BaseModel):
    key_id: Optional[str] = None
    tenant: Optional[str] = None
    org: Optional[str] = None
    name: Optional[str] = None
    visible_prefix: Optional[str] = None
    roles: List[str] = []
    capabilities: List[str] = []
    status: Optional[str] = None
    created_at: Optional[float] = None
    created_by: Optional[str] = None
    created_by_role: Optional[str] = None
    expires_at: Optional[float] = None
    last_used_at: Optional[float] = None
    rotated_at: Optional[float] = None
    rotation_count: Optional[int] = None
    revoked_at: Optional[float] = None
    revoked_by: Optional[str] = None


class ApiKeyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    roles: List[str] = []
    capabilities: List[str] = []
    org: Optional[str] = None
    workspace: Optional[str] = None
    app: Optional[str] = None
    expires_at: Optional[float] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ApiKeyRotateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: Optional[List[str]] = None
    capabilities: Optional[List[str]] = None
    expires_at: Optional[float] = None


class TenantApiKeysResponse(BaseModel):
    enabled: bool = False
    tenant_id: str
    keys: List[ApiKeyInfo] = []
    request_id: Optional[str] = None


class ApiKeyMutationResponse(BaseModel):
    key: ApiKeyInfo
    api_key: Optional[str] = None
    request_id: Optional[str] = None


class RoleInfo(BaseModel):
    role: str
    capabilities: List[str] = []
    top_k_max: Optional[int] = None
    allowed_models: Optional[List[str]] = None
    builtin: bool = False


class RolesResponse(BaseModel):
    enabled: bool = False
    roles: List[RoleInfo] = []
    request_id: Optional[str] = None


class RoleResponse(BaseModel):
    role: RoleInfo
    request_id: Optional[str] = None


class RoleUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    capabilities: List[str] = []
    top_k_max: Optional[int] = None
    allowed_models: Optional[List[str]] = None


class AdminUserRecord(BaseModel):
    tenant: str = "default"
    user_id: str
    user_name: str
    display_name: Optional[str] = None
    active: bool = True
    roles: List[str] = []
    groups: List[str] = []
    organization_id: Optional[str] = None
    cost_center: Optional[str] = None


class AdminUsersResponse(BaseModel):
    enabled: bool = False
    tenant: str = "default"
    users: List[AdminUserRecord] = []
    request_id: Optional[str] = None


class AdminUserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    user_name: Optional[str] = None
    display_name: Optional[str] = None
    active: bool = True
    roles: List[str] = []
    groups: List[str] = []
    cost_center: Optional[str] = None


class AdminUserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: Optional[bool] = None
    roles: Optional[List[str]] = None
    groups: Optional[List[str]] = None
    cost_center: Optional[str] = None
    display_name: Optional[str] = None
    user_name: Optional[str] = None


class UserRolesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: List[str]
    groups: Optional[List[str]] = None


class SuperuserInfo(BaseModel):
    subject: str
    seeded: bool = False


class SuperusersResponse(BaseModel):
    enabled: bool = False
    superusers: List[SuperuserInfo] = []
    request_id: Optional[str] = None


class SuperuserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str


class OrganizationInfo(BaseModel):
    id: str
    name: str = ""
    description: Optional[str] = None
    tenant_ids: List[str] = []


class OrganizationsResponse(BaseModel):
    enabled: bool = False
    organizations: List[OrganizationInfo] = []
    request_id: Optional[str] = None


class AdminMutationResponse(BaseModel):
    ok: bool = True
    request_id: Optional[str] = None


class EvalDatasetInfo(BaseModel):
    id: str
    name: str
    kind: Optional[str] = None
    format: Optional[str] = None
    domain: Optional[str] = None
    description: Optional[str] = None
    task: Optional[str] = None
    top_k: Optional[int] = None
    num_cases: int = 0
    num_docs: int = 0
    available: bool = True
    error: Optional[str] = None


class EvalDatasetsResponse(BaseModel):
    enabled: bool = False
    runs_enabled: bool = False
    default_dataset: Optional[str] = None
    datasets: List[EvalDatasetInfo] = []
    count: int = 0
    request_id: Optional[str] = None


class DatasetRunSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    top_k: Optional[int] = Field(default=None, ge=1, le=50)
    evaluator: Optional[str] = None
    max_cases: Optional[int] = Field(default=None, ge=1)
    include_case_results: bool = True


class DatasetRunSubmitResponse(BaseModel):
    job_id: str
    dataset_id: str
    status: str
    total_cases: int = 0
    tenant: Optional[str] = None
    created_at: Optional[float] = None
    retry_of: Optional[str] = None
    resume_of: Optional[str] = None
    request_id: Optional[str] = None


class DatasetRunProgress(BaseModel):
    stage: Optional[str] = None
    percent: int = 0
    message: Optional[str] = None


class DatasetRunCaseResult(BaseModel):
    case_index: int
    status: str = "completed"
    metrics: Dict[str, Any] = {}
    num_retrieved_docs: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    failure_type: Optional[str] = None
    error: Optional[str] = None


class DatasetRunEvent(BaseModel):
    timestamp: Optional[float] = None
    status: Optional[str] = None
    stage: Optional[str] = None
    message: Optional[str] = None
    percent: Optional[int] = None


class DatasetRunStatusResponse(BaseModel):
    job_id: str
    dataset_id: str
    status: str
    stage: Optional[str] = None
    progress: DatasetRunProgress = DatasetRunProgress()
    total_cases: int = 0
    completed_cases: int = 0
    failed_cases: int = 0
    aggregates: Dict[str, Any] = {}
    case_results: List[DatasetRunCaseResult] = []
    events: List[DatasetRunEvent] = []
    error: Optional[str] = None
    failure_type: Optional[str] = None
    tenant: Optional[str] = None
    created_at: Optional[float] = None
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    updated_at: Optional[float] = None
    retry_of: Optional[str] = None
    resume_of: Optional[str] = None
    cancel_requested: bool = False
    request_id: Optional[str] = None


class FeedbackSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    rating: Optional[int] = Field(default=None, ge=1, le=5)
    screen: Optional[str] = None
    comment: Optional[str] = None
    request_id: Optional[str] = None


class FeedbackRecord(BaseModel):
    id: str
    category: str
    rating: Optional[int] = None
    screen: Optional[str] = None
    comment: Optional[str] = None
    request_id: Optional[str] = None
    tenant: Optional[str] = None
    owner: Optional[str] = None
    created_at: Optional[str] = None


class FeedbackSubmitResponse(BaseModel):
    item: FeedbackRecord
    request_id: Optional[str] = None


class FeedbackListResponse(BaseModel):
    items: List[FeedbackRecord] = []
    total: int = 0
    page: int = 1
    page_size: int = 25
    has_more: bool = False
    request_id: Optional[str] = None


class FeedbackSummaryResponse(BaseModel):
    total: int = 0
    ratings_count: int = 0
    average_rating: Optional[float] = None
    by_category: Dict[str, int] = {}
    by_screen: Dict[str, int] = {}
    latest_at: Optional[str] = None
    tenant: Optional[str] = None
    owner: Optional[str] = None
    request_id: Optional[str] = None
