"""HTTP client for the public RAG API (issue #40).

Every call goes through :class:`ApiClient`, which talks to the FastAPI backend
over HTTP only. The UI package never imports ``app.*`` or ``core.*``; a test
enforces that, the same way ``docs/ux-and-api.md`` §3.2 requires it.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import quote

import requests


@dataclass
class ApiResult:
    """Result of an API call: status, JSON body and echoed request id."""

    ok: bool
    status_code: int
    data: Dict[str, Any] = field(default_factory=dict)
    request_id: Optional[str] = None
    error: Optional[str] = None

    @property
    def failure_type(self) -> Optional[str]:
        return self.data.get("failure_type")

    @property
    def failure_tags(self) -> List[str]:
        return list(self.data.get("failure_tags") or [])


class ApiClient:
    """Thin ``requests``-based client for the documented /v1 endpoints."""

    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        api_key: str = "",
        timeout: float = 120.0,
        client_session: str = "",
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.client_session = client_session

    # -- plumbing ---------------------------------------------------------

    def _headers(self, request_id: Optional[str] = None) -> Dict[str, str]:
        headers = {}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        if request_id:
            headers["X-Request-ID"] = request_id
        if self.client_session:
            headers["X-Client-Session"] = self.client_session
        return headers

    def _request(self, method: str, path: str, **kwargs) -> ApiResult:
        url = f"{self.base_url}{path}"
        try:
            response = requests.request(
                method, url, headers=self._headers(kwargs.pop("request_id", None)),
                timeout=self.timeout, **kwargs
            )
        except requests.RequestException as exc:
            return ApiResult(
                ok=False,
                status_code=0,
                error=f"Could not reach the API at {url}: {exc}",
            )
        request_id = response.headers.get("X-Request-ID")
        try:
            body = response.json()
        except ValueError:
            body = {"raw": response.text}
        if not isinstance(body, dict):
            body = {"data": body}
        return ApiResult(
            ok=response.status_code < 400,
            status_code=response.status_code,
            data=body,
            request_id=request_id,
        )

    def get(self, path: str, **kwargs) -> ApiResult:
        return self._request("GET", path, **kwargs)

    def post(self, path: str, json: Optional[Dict[str, Any]] = None, **kwargs) -> ApiResult:
        return self._request("POST", path, json=json or {}, **kwargs)

    def patch(self, path: str, json: Optional[Dict[str, Any]] = None, **kwargs) -> ApiResult:
        return self._request("PATCH", path, json=json or {}, **kwargs)

    def delete(self, path: str, **kwargs) -> ApiResult:
        return self._request("DELETE", path, **kwargs)

    # -- status / introspection ------------------------------------------

    def health(self) -> ApiResult:
        return self.get("/health")

    def ready(self) -> ApiResult:
        return self.get("/ready")

    def models(self) -> ApiResult:
        return self.get("/v1/models")

    def embedding_models(self) -> ApiResult:
        return self.get("/v1/embedding-models")

    def retrievers(self) -> ApiResult:
        return self.get("/v1/retrievers")

    def rerankers(self) -> ApiResult:
        return self.get("/v1/rerankers")

    def evaluators(self) -> ApiResult:
        return self.get("/v1/evaluators")

    def guardrails(self) -> ApiResult:
        """Resolved guardrail chains, selected profile and enabled flag (#86/#88)."""
        return self.get("/v1/guardrails")

    def access(self) -> ApiResult:
        """Calling persona's role and effective capabilities (#29)."""
        return self.get("/v1/access")

    def effective_config(self) -> ApiResult:
        return self.get("/v1/config")

    # -- query ------------------------------------------------------------

    def query(
        self,
        query: str,
        top_k: Optional[int] = None,
        include_trace: bool = True,
        rerank: Optional[bool] = None,
        flag_run: bool = False,
    ) -> ApiResult:
        payload: Dict[str, Any] = {"query": query, "include_trace": include_trace}
        if top_k is not None:
            payload["top_k"] = top_k
        if rerank is not None:
            payload["rerank"] = rerank
        if flag_run:
            payload["flag_run"] = True
        return self.post("/v1/query", payload)

    def batch_query(
        self,
        queries: List[str],
        top_k: Optional[int] = None,
        include_trace: bool = True,
        rerank: Optional[bool] = None,
        flag_run: bool = False,
    ) -> ApiResult:
        payload: Dict[str, Any] = {"queries": queries, "include_trace": include_trace}
        if top_k is not None:
            payload["top_k"] = top_k
        if rerank is not None:
            payload["rerank"] = rerank
        if flag_run:
            payload["flag_run"] = True
        return self.post("/v1/query:batch", payload)

    def submit_query_operation(
        self,
        query: str,
        top_k: Optional[int] = None,
        include_trace: bool = True,
        rerank: Optional[bool] = None,
        flag_run: bool = False,
    ) -> ApiResult:
        """Submit a long-running query and receive an immediate operation id (#279)."""
        payload: Dict[str, Any] = {"query": query, "include_trace": include_trace}
        if top_k is not None:
            payload["top_k"] = top_k
        if rerank is not None:
            payload["rerank"] = rerank
        if flag_run:
            payload["flag_run"] = True
        return self.post("/v1/operations/query", payload)

    def rebuild_and_run(
        self,
        query: str,
        top_k: Optional[int] = None,
        include_trace: bool = True,
        rerank: Optional[bool] = None,
        flag_run: bool = False,
        overrides: Optional[Dict[str, Any]] = None,
        governance: Optional[Dict[str, Any]] = None,
        allow_governance_override: bool = False,
    ) -> ApiResult:
        """Swap to a rebuilt pipeline and run one query as an async operation (#317)."""
        payload: Dict[str, Any] = {"query": query, "include_trace": include_trace}
        if top_k is not None:
            payload["top_k"] = top_k
        if rerank is not None:
            payload["rerank"] = rerank
        if flag_run:
            payload["flag_run"] = True
        if overrides:
            payload["overrides"] = overrides
        if governance is not None:
            payload["governance"] = governance
            payload["allow_governance_override"] = allow_governance_override
        return self.post("/v1/operations:rebuild-and-run", payload)

    def operation(self, op_id: str) -> ApiResult:
        """Poll one owner-scoped async operation."""
        return self.get(f"/v1/operations/{op_id}")

    def operations(
        self,
        status: Optional[str] = None,
        kind: Optional[str] = None,
        sort_by: Optional[str] = None,
        order: Optional[str] = None,
        page: Optional[int] = None,
        page_size: Optional[int] = None,
        created_after: Optional[float] = None,
        recent_window_seconds: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> ApiResult:
        """List owner-scoped in-progress and recent operations, including experiments."""
        params: Dict[str, Any] = {"mine": True}
        if status:
            params["status"] = status
        if kind:
            params["kind"] = kind
        if sort_by:
            params["sort_by"] = sort_by
        if order:
            params["order"] = order
        if page is not None:
            params["page"] = page
        if page_size is not None:
            params["page_size"] = page_size
        if created_after is not None:
            params["created_after"] = created_after
        if recent_window_seconds is not None:
            params["recent_window_seconds"] = recent_window_seconds
        if limit is not None:
            params["limit"] = limit
        return self.get("/v1/operations", params=params)

    def operation_events(self, op_id: str) -> ApiResult:
        """Read bounded lifecycle events for one owner-scoped operation."""
        return self.get(f"/v1/operations/{op_id}:events")

    def cancel_operation(self, op_id: str) -> ApiResult:
        """Cancel a queued query/rebuild operation; running/terminal operations return 409."""
        return self.post(f"/v1/operations/{op_id}:cancel")

    # -- evaluation / experiments ----------------------------------------

    def evaluate(
        self,
        query: str,
        response: str,
        retrieved_docs: Optional[List[Any]] = None,
        ground_truth: Optional[Any] = None,
        evaluator: Optional[str] = None,
        top_k: Optional[int] = None,
    ) -> ApiResult:
        payload: Dict[str, Any] = {"query": query, "response": response}
        if retrieved_docs is not None:
            payload["retrieved_docs"] = retrieved_docs
        if ground_truth is not None:
            payload["ground_truth"] = ground_truth
        if evaluator:
            payload["evaluator"] = evaluator
        if top_k is not None:
            payload["top_k"] = top_k
        return self.post("/v1/evaluate", payload)

    def eval_datasets(self) -> ApiResult:
        """List configured evaluation datasets and whether runs are enabled (#318)."""
        return self.get("/v1/eval/datasets")

    def run_eval_dataset(
        self,
        dataset_id: str,
        top_k: Optional[int] = None,
        evaluator: Optional[str] = None,
        max_cases: Optional[int] = None,
        include_case_results: bool = True,
    ) -> ApiResult:
        """Submit a server-backed dataset evaluation run (#318)."""
        payload: Dict[str, Any] = {"include_case_results": include_case_results}
        if top_k is not None:
            payload["top_k"] = top_k
        if evaluator:
            payload["evaluator"] = evaluator
        if max_cases is not None:
            payload["max_cases"] = max_cases
        return self.post(
            f"/v1/eval/datasets/{quote(str(dataset_id), safe='')}:run", payload
        )

    def eval_dataset_run(self, job_id: str) -> ApiResult:
        """Poll one owner-scoped server dataset run."""
        return self.get(f"/v1/eval/datasets/runs/{quote(str(job_id), safe='')}")

    def cancel_eval_dataset_run(self, job_id: str) -> ApiResult:
        """Request cancellation of a server dataset run between cases."""
        return self.post(
            f"/v1/eval/datasets/runs/{quote(str(job_id), safe='')}:cancel"
        )

    def retry_eval_dataset_run(self, job_id: str) -> ApiResult:
        """Start a new server dataset run for a terminal run."""
        return self.post(
            f"/v1/eval/datasets/runs/{quote(str(job_id), safe='')}:retry"
        )

    def resume_eval_dataset_run(self, job_id: str) -> ApiResult:
        """Resume a cancelled/failed server dataset run from completed cases."""
        return self.post(
            f"/v1/eval/datasets/runs/{quote(str(job_id), safe='')}:resume"
        )

    def launch_experiment(self, **payload: Any) -> ApiResult:
        return self.post("/v1/experiments", payload)

    def get_experiment(self, exp_id: str) -> ApiResult:
        return self.get(f"/v1/experiments/{exp_id}")

    # -- what-if rebuild --------------------------------------------------

    def rebuild(self, overrides: Dict[str, Any], governance: Optional[Dict[str, Any]] = None,
                allow_governance_override: bool = False) -> ApiResult:
        payload: Dict[str, Any] = {"overrides": overrides}
        if governance is not None:
            payload["governance"] = governance
            payload["allow_governance_override"] = allow_governance_override
        return self.post("/v1/pipeline:rebuild", payload)

    # -- ops --------------------------------------------------------------

    @staticmethod
    def _ops_filter_params(
        window_seconds: Optional[float] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        tenant: Optional[str] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {}
        if window_seconds is not None:
            params["window_seconds"] = window_seconds
        if since is not None:
            params["since"] = since
        if until is not None:
            params["until"] = until
        if tenant:
            params["tenant"] = tenant
        if app:
            params["app"] = app
        if user:
            params["user"] = user
        if model:
            params["model"] = model
        return params

    def governance_status(
        self,
        *,
        window_seconds: Optional[float] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        tenant: Optional[str] = None,
    ) -> ApiResult:
        """Governance status + spend window with server-side filters (#312)."""
        params = self._ops_filter_params(
            window_seconds, since, until, app, user, model, tenant
        )
        return self.get("/v1/governance/status", params=params or None)

    def trace(self, request_id: str) -> ApiResult:
        return self.get(f"/v1/traces/{request_id}")

    def metrics(
        self,
        *,
        window_seconds: Optional[float] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        tenant: Optional[str] = None,
    ) -> ApiResult:
        """Aggregate metrics with server-side filters (#312)."""
        params = self._ops_filter_params(
            window_seconds, since, until, app, user, model, tenant
        )
        return self.get("/v1/metrics", params=params or None)

    def attribution(
        self,
        *,
        window_seconds: Optional[float] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        tenant: Optional[str] = None,
    ) -> ApiResult:
        """Spend + request counts grouped by attribution dimension (#50/#312)."""
        params = self._ops_filter_params(
            window_seconds, since, until, app, user, model, tenant
        )
        return self.get("/v1/attribution", params=params or None)

    def metrics_models(
        self,
        *,
        window_seconds: Optional[float] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        tenant: Optional[str] = None,
        bucket_seconds: Optional[int] = None,
        max_points: Optional[int] = None,
    ) -> ApiResult:
        """Bounded per-model cost/latency series (#312)."""
        params = self._ops_filter_params(
            window_seconds, since, until, app, user, model, tenant
        )
        if bucket_seconds is not None:
            params["bucket_seconds"] = bucket_seconds
        if max_points is not None:
            params["max_points"] = max_points
        return self.get("/v1/metrics/models", params=params or None)

    def governance_export(
        self,
        *,
        window_seconds: Optional[float] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        app: Optional[str] = None,
        user: Optional[str] = None,
        model: Optional[str] = None,
        tenant: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> ApiResult:
        """Redacted, formula-safe server CSV export (#312)."""
        params = self._ops_filter_params(
            window_seconds, since, until, app, user, model, tenant
        )
        if limit is not None:
            params["limit"] = limit
        return self.get("/v1/governance/export.csv", params=params or None)

    def audit(
        self,
        limit: Optional[int] = None,
        event_type: Optional[str] = None,
        request_id: Optional[str] = None,
        tenant: Optional[str] = None,
        outcome: Optional[str] = None,
    ) -> ApiResult:
        """Read the (redacted) audit trail, optionally filtered (#28/#315)."""
        params: Dict[str, Any] = {}
        if limit is not None:
            params["limit"] = limit
        if event_type:
            params["event_type"] = event_type
        if request_id:
            params["request_id"] = request_id
        if tenant:
            params["tenant"] = tenant
        if outcome:
            params["outcome"] = outcome
        return self.get("/v1/audit", params=params or None)

    def guardrail_decisions(
        self,
        *,
        request_id: Optional[str] = None,
        guardrail: Optional[str] = None,
        decision: Optional[str] = None,
        stage: Optional[str] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        page: int = 1,
        page_size: int = 25,
        tenant: Optional[str] = None,
    ) -> ApiResult:
        """Read redacted guardrail decision history (#313)."""
        params: Dict[str, Any] = {"page": page, "page_size": page_size}
        for key, value in (
            ("request_id", request_id),
            ("guardrail", guardrail),
            ("decision", decision),
            ("stage", stage),
            ("tenant", tenant),
        ):
            if value:
                params[key] = value
        if since is not None:
            params["since"] = since
        if until is not None:
            params["until"] = until
        return self.get("/v1/guardrails/decisions", params=params)

    def audit_export(
        self,
        request_id: Optional[str] = None,
        event_type: Optional[str] = None,
        tenant: Optional[str] = None,
        outcome: Optional[str] = None,
        format: str = "csv",
    ) -> ApiResult:
        """Download server-side audit export (#315)."""
        params: Dict[str, Any] = {"format": format}
        if request_id:
            params["request_id"] = request_id
        if event_type:
            params["event_type"] = event_type
        if tenant:
            params["tenant"] = tenant
        if outcome:
            params["outcome"] = outcome
        return self.get("/v1/audit/export", params=params)

    def audit_evidence(
        self,
        request_id: Optional[str] = None,
        tenant: Optional[str] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> ApiResult:
        """Fetch a compliance evidence pack for a request/window (#315)."""
        params: Dict[str, Any] = {}
        if request_id:
            params["request_id"] = request_id
        if tenant:
            params["tenant"] = tenant
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        return self.get("/v1/audit/evidence", params=params or None)

    def submit_feedback(
        self,
        category: str,
        rating: Optional[int] = None,
        screen: Optional[str] = None,
        comment: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> ApiResult:
        """Submit bounded, redacted console feedback (#319)."""
        payload: Dict[str, Any] = {"category": category}
        if rating is not None:
            payload["rating"] = rating
        if screen:
            payload["screen"] = screen
        if comment:
            payload["comment"] = comment
        if request_id:
            payload["request_id"] = request_id
        return self.post("/v1/feedback", payload)

    def list_feedback(
        self,
        *,
        category: Optional[str] = None,
        screen: Optional[str] = None,
        request_id: Optional[str] = None,
        page: int = 1,
        page_size: Optional[int] = None,
    ) -> ApiResult:
        """List tenant/owner-scoped console feedback (#319)."""
        params: Dict[str, Any] = {"page": page}
        if category:
            params["category"] = category
        if screen:
            params["screen"] = screen
        if request_id:
            params["request_id"] = request_id
        if page_size is not None:
            params["page_size"] = page_size
        return self.get("/v1/feedback", params=params)

    def feedback_summary(self) -> ApiResult:
        """Fetch tenant/owner-scoped feedback summary (#319)."""
        return self.get("/v1/feedback/summary")

    def approvals(
        self,
        status: Optional[str] = None,
        *,
        action: Optional[str] = None,
        policy: Optional[str] = None,
        requester: Optional[str] = None,
        tenant: Optional[str] = None,
        created_after: Optional[float] = None,
        created_before: Optional[float] = None,
        updated_after: Optional[float] = None,
        updated_before: Optional[float] = None,
        sort_by: str = "created_at",
        order: str = "desc",
        page: int = 1,
        page_size: int = 50,
    ) -> ApiResult:
        """List the tenant-scoped HITL queue with server filters (#175, #314)."""
        params: Dict[str, Any] = {
            "sort_by": sort_by,
            "order": order,
            "page": page,
            "page_size": page_size,
        }
        if status and status != "all":
            params["status"] = status
        for key, value in (
            ("action", action),
            ("policy", policy),
            ("requester", requester),
            ("tenant", tenant),
            ("created_after", created_after),
            ("created_before", created_before),
            ("updated_after", updated_after),
            ("updated_before", updated_before),
        ):
            if value is not None and value != "":
                params[key] = value
        return self.get("/v1/approvals", params=params)

    def approval(self, request_id: str) -> ApiResult:
        """Fetch one HITL approval request by id (#123)."""
        return self.get(f"/v1/approvals/{request_id}")

    def approval_history(self, request_id: str) -> ApiResult:
        """Fetch redacted decision history for one approval (#314)."""
        return self.get(f"/v1/approvals/{request_id}/history")

    def bulk_decide_approvals(
        self,
        request_ids: Sequence[str],
        decision: str,
        decided_by: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> ApiResult:
        """Submit a non-atomic bulk decision for up to the server limit (#314)."""
        payload: Dict[str, Any] = {
            "request_ids": list(dict.fromkeys(request_ids)),
            "decision": decision,
        }
        if decided_by:
            payload["decided_by"] = decided_by
        if reason:
            payload["reason"] = reason
        return self.post("/v1/approvals:bulk-decision", payload)

    def decide_approval(
        self,
        request_id: str,
        decision: str,
        decided_by: Optional[str] = None,
        note: Optional[str] = None,
    ) -> ApiResult:
        """Submit an approve/reject decision for a HITL request (#123)."""
        payload: Dict[str, Any] = {"decision": decision}
        if decided_by:
            payload["decided_by"] = decided_by
        if note:
            payload["note"] = note
        return self.post(f"/v1/approvals/{request_id}/decision", payload)

    def admin_list_tenants(self) -> ApiResult:
        return self.get("/v1/admin/tenants")

    def admin_update_tenant(self, tenant_id: str, payload: Dict[str, Any]) -> ApiResult:
        return self.post(f"/v1/admin/tenants/{tenant_id}", payload)

    def admin_list_users(self) -> ApiResult:
        return self.get("/v1/admin/users")

    # -- admin operations (#304) -----------------------------------------

    def admin_roles(self) -> ApiResult:
        """List builtin and custom roles with their capabilities (#301)."""
        return self.get("/v1/admin/roles")

    def admin_upsert_role(
        self,
        name: str,
        capabilities: List[str],
        top_k_max: Optional[int] = None,
        allowed_models: Optional[List[str]] = None,
        *,
        update: bool = False,
    ) -> ApiResult:
        """Create or update a custom role and its capability set (#301)."""
        payload: Dict[str, Any] = {"name": name, "capabilities": list(capabilities)}
        if top_k_max is not None:
            payload["top_k_max"] = top_k_max
        if allowed_models is not None:
            payload["allowed_models"] = list(allowed_models)
        if update:
            return self.patch("/v1/admin/roles", payload)
        return self.post("/v1/admin/roles", payload)

    def admin_delete_role(self, name: str) -> ApiResult:
        """Delete a custom role; builtin/reserved roles are rejected (#301)."""
        return self.delete("/v1/admin/roles", params={"name": name})

    def admin_auth_providers(self) -> ApiResult:
        """List configured OIDC/SCIM/SAML-bridge providers, secrets redacted (#299)."""
        return self.get("/v1/admin/auth-providers")

    def admin_auth_provider(self, provider_id: str) -> ApiResult:
        """Fetch one provider definition by id (#299)."""
        return self.get(f"/v1/admin/auth-providers/{provider_id}")

    def admin_create_auth_provider(
        self, provider_id: str, config: Dict[str, Any]
    ) -> ApiResult:
        """Upsert an auth provider definition; env-only secrets only (#299)."""
        return self.post(
            "/v1/admin/auth-providers",
            {"provider_id": provider_id, "config": config},
        )

    def admin_update_auth_provider(
        self, provider_id: str, config: Dict[str, Any]
    ) -> ApiResult:
        """Patch an existing provider definition (#299)."""
        return self.patch(
            f"/v1/admin/auth-providers/{provider_id}", {"config": config}
        )

    def admin_delete_auth_provider(self, provider_id: str) -> ApiResult:
        """Delete an auth provider definition (#299)."""
        return self.delete(f"/v1/admin/auth-providers/{provider_id}")

    def admin_test_auth_provider(self, provider_id: str) -> ApiResult:
        """Validate issuer/audience/jwks/claims before adoption (#299)."""
        return self.post(f"/v1/admin/auth-providers/{provider_id}:test")

    def admin_tenant_users(self, tenant_id: str) -> ApiResult:
        """List tenant-scoped users and RBAC roles (#301)."""
        return self.get(f"/v1/admin/tenants/{tenant_id}/users")

    def admin_create_tenant_user(
        self, tenant_id: str, payload: Dict[str, Any]
    ) -> ApiResult:
        """Create a tenant-scoped user (#301)."""
        return self.post(f"/v1/admin/tenants/{tenant_id}/users", payload)

    def admin_update_user(
        self, user_id: str, payload: Dict[str, Any], tenant: Optional[str] = None
    ) -> ApiResult:
        """Patch a tenant user's active flag/roles/groups/cost center (#316)."""
        params = {"tenant": tenant} if tenant else None
        return self.patch(f"/v1/admin/users/{user_id}", payload, params=params)

    def admin_delete_tenant_user(self, tenant_id: str, user_id: str) -> ApiResult:
        """Delete a tenant-scoped user (#301)."""
        return self.delete(
            f"/v1/admin/tenants/{tenant_id}/users/{user_id}"
        )

    def admin_assign_user_roles(
        self,
        tenant_id: str,
        user_id: str,
        roles: List[str],
        groups: Optional[List[str]] = None,
    ) -> ApiResult:
        """Assign roles/groups to a tenant user (#301)."""
        payload: Dict[str, Any] = {"roles": list(roles)}
        if groups is not None:
            payload["groups"] = list(groups)
        return self.post(
            f"/v1/admin/tenants/{tenant_id}/users/{user_id}/roles", payload
        )

    def admin_tenant_api_keys(self, tenant_id: str) -> ApiResult:
        """List a tenant's API keys (prefix/metadata only) (#300)."""
        return self.get(f"/v1/admin/tenants/{tenant_id}/api-keys")

    def admin_create_api_key(
        self,
        tenant_id: str,
        name: str,
        roles: Optional[List[str]] = None,
        capabilities: Optional[List[str]] = None,
        expires_at: Optional[float] = None,
    ) -> ApiResult:
        """Create a tenant API key; the raw secret is returned once (#300)."""
        payload: Dict[str, Any] = {"name": name}
        if roles:
            payload["roles"] = list(roles)
        if capabilities:
            payload["capabilities"] = list(capabilities)
        if expires_at is not None:
            payload["expires_at"] = expires_at
        return self.post(f"/v1/admin/tenants/{tenant_id}/api-keys", payload)

    def admin_rotate_api_key(
        self,
        tenant_id: str,
        key_id: str,
        roles: Optional[List[str]] = None,
        capabilities: Optional[List[str]] = None,
    ) -> ApiResult:
        """Rotate a tenant API key; the previous digest stops authenticating (#300)."""
        payload: Dict[str, Any] = {}
        if roles:
            payload["roles"] = list(roles)
        if capabilities:
            payload["capabilities"] = list(capabilities)
        return self.post(
            f"/v1/admin/tenants/{tenant_id}/api-keys/{key_id}:rotate", payload
        )

    def admin_revoke_api_key(self, tenant_id: str, key_id: str) -> ApiResult:
        """Revoke a tenant API key (#300)."""
        return self.delete(
            f"/v1/admin/tenants/{tenant_id}/api-keys/{key_id}"
        )

    def admin_superusers(self) -> ApiResult:
        """List global superusers (#301)."""
        return self.get("/v1/admin/superusers")

    def admin_add_superuser(self, subject: str) -> ApiResult:
        """Add a global superuser (#301)."""
        return self.post("/v1/admin/superusers", {"subject": subject})

    def admin_remove_superuser(self, subject: str) -> ApiResult:
        """Remove a global superuser; the last one cannot be removed (#301)."""
        return self.delete("/v1/admin/superusers", params={"subject": subject})

    def admin_organizations(self) -> ApiResult:
        """List organizations and their member tenants (#301)."""
        return self.get("/v1/admin/organizations")

    def prometheus_metrics(self) -> ApiResult:
        """Scrape ``/metrics``; the text exposition lands in ``data["raw"]``."""
        return self.get("/metrics")
