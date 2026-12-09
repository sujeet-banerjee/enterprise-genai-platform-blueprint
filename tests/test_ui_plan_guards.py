"""Cross-cutting guards for the UI look/feel rollout (#240-#257, #265).

Streamlit is not installed in CI, so the console contract is checked
structurally. These guards keep the plan-to-tracker map, HTTP-only rule,
public API paths, typed schemas and redaction/tenant-scope contracts aligned
while bot-win lands the UI slices.
"""

import ast
import re
from pathlib import Path
from typing import Dict, List, Set

REPO_BASE = Path(__file__).resolve().parents[1]
UI_DIR = REPO_BASE / "ui"
PLAN_PATH = REPO_BASE / "docs" / "ui-enterprise-look-and-feel-plan.md"
SPLIT_PATH = REPO_BASE / "docs" / "bot-work-split.md"
CLIENT_PATH = UI_DIR / "client.py"
APP_PATH = UI_DIR / "app.py"
SCHEMA_PATH = REPO_BASE / "app" / "schemas.py"
CONTRACT_TEST_PATH = REPO_BASE / "tests" / "test_api_contract.py"
MAIN_PATH = REPO_BASE / "app" / "main.py"
CAPABILITY_PATH = REPO_BASE / "docs" / "capability-status.md"
PRODUCTION_PATH = REPO_BASE / "docs" / "production-readiness.md"
UX_DOC_PATH = REPO_BASE / "docs" / "ux-and-api.md"
SECURITY_DIR = REPO_BASE / "docs" / "security"
MULTI_REPLICA_PATH = REPO_BASE / "core" / "evaluation" / "multi_replica.py"
MULTI_REPLICA_JSON = REPO_BASE / "docs" / "benchmarks" / "multi-replica.json"
TENANT_SCOPE_TEST_PATHS = (
    REPO_BASE / "tests" / "test_tenancy.py",
    REPO_BASE / "tests" / "test_tenant_header_binding.py",
    REPO_BASE / "tests" / "test_identity.py",
    REPO_BASE / "tests" / "test_approvals_queue.py",
)

PLAN_ISSUES = set(range(240, 258)) | {265, 279, 280}

REQUIRED_PLAN_AREAS = {
    "### P0 — App shell & branding",
    "### P0 — Component patterns (reusable, pure where possible)",
    "### P1 — Replace raw payloads with structured views",
    "### P1 — Visualization upgrades",
    "### P2 — Responsiveness & density parity",
    "### P3 — Trust, copy, and micro-polish",
}

REQUIRED_SCREEN_FUNCTIONS = {
    "Overview / Health": "screen_overview",
    "Query Studio": "screen_query_studio",
    "Compare (what-if)": "screen_compare",
    "Evaluation": "screen_evaluation",
    "Governance & Cost": "screen_governance",
    "Guardrails": "screen_guardrails",
    "Approvals": "screen_approvals",
    "Audit": "screen_audit",
    "Access / RBAC": "screen_access",
    "Admin": "screen_admin",
    "Traces": "screen_traces",
    "Settings (read-only)": "screen_settings",
    "Feedback": "screen_feedback",
}

REQUIRED_CLIENT_METHODS = {
    "health",
    "ready",
    "models",
    "embedding_models",
    "retrievers",
    "rerankers",
    "evaluators",
    "guardrails",
    "access",
    "effective_config",
    "query",
    "batch_query",
    "submit_query_operation",
    "operation",
    "operations",
    "operation_events",
    "cancel_operation",
    "evaluate",
    "eval_datasets",
    "run_eval_dataset",
    "eval_dataset_run",
    "cancel_eval_dataset_run",
    "retry_eval_dataset_run",
    "resume_eval_dataset_run",
    "launch_experiment",
    "get_experiment",
    "rebuild",
    "rebuild_and_run",
    "governance_status",
    "trace",
    "metrics",
    "audit",
    "approvals",
    "approval",
    "decide_approval",
    "admin_list_tenants",
    "admin_update_tenant",
    "admin_list_users",
    "admin_roles",
    "admin_upsert_role",
    "admin_delete_role",
    "admin_auth_providers",
    "admin_auth_provider",
    "admin_create_auth_provider",
    "admin_update_auth_provider",
    "admin_delete_auth_provider",
    "admin_test_auth_provider",
    "admin_tenant_users",
    "admin_create_tenant_user",
    "admin_update_user",
    "admin_delete_tenant_user",
    "admin_assign_user_roles",
    "admin_tenant_api_keys",
    "admin_create_api_key",
    "admin_rotate_api_key",
    "admin_revoke_api_key",
    "admin_superusers",
    "admin_add_superuser",
    "admin_remove_superuser",
    "admin_organizations",
    "prometheus_metrics",
}

REQUIRED_CLIENT_PATHS = {
    "/health",
    "/ready",
    "/v1/config",
    "/v1/guardrails",
    "/v1/access",
    "/v1/query",
    "/v1/query:batch",
    "/v1/operations/query",
    "/v1/operations:rebuild-and-run",
    "/v1/operations/{}",
    "/v1/operations",
    "/v1/operations/{}:events",
    "/v1/operations/{}:cancel",
    "/v1/eval/datasets",
    "/v1/eval/datasets/{}:run",
    "/v1/eval/datasets/runs/{}",
    "/v1/eval/datasets/runs/{}:cancel",
    "/v1/eval/datasets/runs/{}:retry",
    "/v1/eval/datasets/runs/{}:resume",
    "/v1/admin/tenants",
    "/v1/admin/users",
    "/v1/admin/roles",
    "/v1/admin/auth-providers",
    "/v1/admin/auth-providers/{}",
    "/v1/admin/auth-providers/{}:test",
    "/v1/admin/tenants/{}/users",
    "/v1/admin/tenants/{}/users/{}/roles",
    "/v1/admin/tenants/{}/api-keys",
    "/v1/admin/tenants/{}/api-keys/{}:rotate",
    "/v1/admin/superusers",
    "/v1/admin/organizations",
    "/v1/audit",
    "/v1/approvals",
    "/v1/traces/{}",
    "/v1/metrics",
    "/metrics",
}

REQUIRED_SCHEMAS = {
    "ModelsResponse",
    "EmbeddingModelsResponse",
    "RetrieversResponse",
    "RerankersResponse",
    "EvaluatorsResponse",
    "GuardrailsResponse",
    "EffectiveConfigResponse",
    "EvaluateResponse",
    "ExperimentLaunchResponse",
    "ExperimentStatusResponse",
    "RebuildResponse",
    "GovernanceStatusResponse",
    "MetricsResponse",
    "AuditEventsResponse",
    "ApprovalListResponse",
    "ApprovalRequestResponse",
    "TenantsResponse",
    "AccessResponse",
    "AdminTenantListResponse",
    "AdminUserListResponse",
    "AdminUsersResponse",
    "RolesResponse",
    "RoleResponse",
    "SuperusersResponse",
    "OrganizationsResponse",
    "AdminAuthProviderInfo",
    "AdminAuthProvidersResponse",
    "AuthProviderTestResponse",
    "ApiKeyInfo",
    "TenantApiKeysResponse",
    "ApiKeyMutationResponse",
    "OperationSubmitRequest",
    "OperationSubmitResponse",
    "OperationStatusResponse",
    "OperationEventsResponse",
    "OperationListResponse",
    "EvalDatasetsResponse",
    "DatasetRunStatusResponse",
    "FeedbackListResponse",
    "FeedbackSummaryResponse",
    "GuardrailDecisionsResponse",
    "ModelSeriesResponse",
    "AttributionReportResponse",
    "AuditEvidenceResponse",
    "TraceResponse",
}


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _path_pattern(node: ast.expr) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: List[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                parts.append("{}")
        return "".join(parts)
    raise AssertionError("unsupported API path expression in ui/client.py")


def _normalize(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def _api_client_methods() -> Dict[str, List[str]]:
    methods: Dict[str, List[str]] = {}
    for node in _tree(CLIENT_PATH).body:
        if not isinstance(node, ast.ClassDef) or node.name != "ApiClient":
            continue
        for item in node.body:
            if not isinstance(item, ast.FunctionDef):
                continue
            endpoints: List[str] = []
            for call in ast.walk(item):
                if not isinstance(call, ast.Call):
                    continue
                if not isinstance(call.func, ast.Attribute):
                    continue
                if call.func.attr not in {"get", "post"}:
                    continue
                if not isinstance(call.func.value, ast.Name) or call.func.value.id != "self":
                    continue
                if call.args:
                    endpoints.append(_path_pattern(call.args[0]))
            methods[item.name] = endpoints
    assert methods, "ApiClient class or methods not found"
    return methods


def _expected_paths() -> Set[str]:
    for node in _tree(CONTRACT_TEST_PATH).body:
        if not isinstance(node, ast.Assign):
            continue
        names = [target.id for target in node.targets if isinstance(target, ast.Name)]
        if "EXPECTED_PATHS" not in names:
            continue
        assert isinstance(node.value, ast.Set)
        return {
            element.value
            for element in node.value.elts
            if isinstance(element, ast.Constant) and isinstance(element.value, str)
        }
    raise AssertionError("EXPECTED_PATHS not found in test_api_contract.py")


def _registered_screens() -> Set[str]:
    for node in _tree(APP_PATH).body:
        if not isinstance(node, ast.Assign):
            continue
        names = [target.id for target in node.targets if isinstance(target, ast.Name)]
        if "SCREENS" not in names:
            continue
        assert isinstance(node.value, ast.Dict)
        return {
            key.value
            for key in node.value.keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
    raise AssertionError("SCREENS dict literal not found in ui/app.py")


def _defined_screen_functions() -> Set[str]:
    return {
        node.name
        for node in _tree(APP_PATH).body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("screen_")
    }


def _schema_classes() -> Set[str]:
    return {
        node.name
        for node in _tree(SCHEMA_PATH).body
        if isinstance(node, ast.ClassDef)
    }


def _plan_redistribution_issues() -> Set[str]:
    text = SPLIT_PATH.read_text(encoding="utf-8")
    section = text.split("## UI look/feel redistribution", 1)[1].split("\n## ", 1)[0]
    issues: Set[int] = set()
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 3:
            continue
        for start, end in re.findall(r"(?<!PR )#(\d+)(?:-#(\d+))?", cells[1]):
            first = int(start)
            last = int(end) if end else first
            issues.update(range(first, last + 1))
    return issues


def test_plan_tracker_map_covers_every_ui_look_feel_issue():
    documented = _plan_redistribution_issues()
    assert documented - {268} == PLAN_ISSUES
    assert 268 in documented


def test_redistribution_doc_states_the_ownership_boundary():
    section = SPLIT_PATH.read_text(encoding="utf-8").split(
        "## UI look/feel redistribution", 1
    )[1]
    assert "#265" in section and "bot-uni" in section
    assert "never `ui/`" in section
    split_text = SPLIT_PATH.read_text(encoding="utf-8")
    assert "bot-win implements #240-#257; bot-uni handles #265 and the" in split_text
    assert "maintainer-reassigned #268 README/docs cleanup only" in split_text
    assert "Bot-uni must not edit `ui/*.py`" in split_text


def test_plan_doc_retains_all_global_and_screen_areas():
    text = PLAN_PATH.read_text(encoding="utf-8")
    for area in REQUIRED_PLAN_AREAS:
        assert area in text, f"plan doc no longer defines {area!r}"
    for screen, function in REQUIRED_SCREEN_FUNCTIONS.items():
        assert screen in text, f"plan doc no longer covers screen {screen!r}"
        assert function in text, f"plan doc no longer names {function!r}"


def test_plan_screen_functions_are_registered():
    screens = _registered_screens()
    functions = _defined_screen_functions()
    for screen, function in REQUIRED_SCREEN_FUNCTIONS.items():
        assert screen in screens, f"missing registered screen {screen!r}"
        assert function in functions, f"missing screen function {function!r}"


def test_ui_files_stay_http_only_during_look_feel_rollout():
    for path in sorted(UI_DIR.glob("*.py")):
        for node in ast.walk(_tree(path)):
            modules: List[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            offenders = [module for module in modules if module.split(".")[0] in {"app", "core"}]
            assert not offenders, f"{path.name} imports backend modules {offenders}"


def test_api_client_exposes_all_plan_endpoints():
    methods = set(_api_client_methods())
    missing = REQUIRED_CLIENT_METHODS - methods
    assert not missing, f"ApiClient is missing methods {sorted(missing)}"


def test_api_client_paths_match_the_public_contract():
    paths = {_normalize(path) for endpoints in _api_client_methods().values() for path in endpoints}
    expected = {_normalize(path) for path in _expected_paths()}
    extra = paths - expected
    assert not extra, f"ApiClient paths not in API contract: {sorted(extra)}"
    missing = REQUIRED_CLIENT_PATHS - paths
    assert not missing, f"ApiClient is missing plan paths {sorted(missing)}"


def test_screens_only_call_declared_client_methods():
    methods = set(_api_client_methods())
    used = {
        node.func.attr
        for node in ast.walk(_tree(APP_PATH))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "api"
    }
    unknown = used - methods
    assert not unknown, f"screens call undeclared ApiClient methods {sorted(unknown)}"


def test_typed_schemas_exist_for_plan_endpoints():
    missing = REQUIRED_SCHEMAS - _schema_classes()
    assert not missing, f"response schemas missing from app/schemas.py: {sorted(missing)}"


def test_redaction_and_tenant_scope_contract_guards_are_present():
    contract_text = CONTRACT_TEST_PATH.read_text(encoding="utf-8")
    assert "def test_config_and_trace_never_leak_secrets" in contract_text
    assert '"/v1/config"' in contract_text
    assert '"/v1/traces/{request_id}"' in contract_text
    scope_text = "\n".join(path.read_text(encoding="utf-8") for path in TENANT_SCOPE_TEST_PATHS)
    assert "forbidden_tenant_scope" in scope_text


def test_operations_and_admin_backend_routes_are_in_the_contract():
    expected = _expected_paths()
    for path in (
        "/v1/operations/query",
        "/v1/operations",
        "/v1/operations/{op_id}",
        "/v1/operations/{op_id}:cancel",
        "/v1/operations/{op_id}:events",
        "/v1/operations:rebuild-and-run",
        "/v1/admin/auth-providers",
        "/v1/admin/auth-providers/{provider_id}",
        "/v1/admin/auth-providers/{provider_id}:test",
        "/v1/admin/tenants/{tenant_id}/api-keys",
        "/v1/admin/tenants/{tenant_id}/api-keys/{key_id}:rotate",
        "/v1/admin/roles",
        "/v1/admin/superusers",
        "/v1/admin/organizations",
        "/v1/admin/users",
        "/v1/eval/datasets",
        "/v1/feedback",
        "/v1/feedback/summary",
    ):
        assert path in expected, f"API contract is missing backend route {path}"


def test_admin_and_operations_routes_require_mapped_capabilities():
    source = MAIN_PATH.read_text(encoding="utf-8")
    for snippet in (
        'if path == "/v1/operations:rebuild-and-run":\n            return "rebuild"',
        'if path == "/v1/operations" or path.startswith("/v1/operations/"):\n            return "query"',
        'if path.startswith("/v1/admin/auth-providers"):\n            return ("rebuild", "auth_provider_manage")',
        'if path.startswith("/v1/admin/tenants/") and "/api-keys" in path:\n            return ("rebuild", "api_key_manage")',
        'if path == "/v1/admin/roles":\n            return "role_read" if method in ("GET", "HEAD") else "role_write"',
        'if path == "/v1/admin/superusers":\n            return "role_read" if method in ("GET", "HEAD") else "global_superuser"',
        'if path == "/v1/admin/organizations":\n            return "identity_read"',
    ):
        assert snippet in source, f"app/main.py lost capability mapping: {snippet!r}"


def test_multi_replica_qualification_keeps_admin_identity_state_unqualified():
    from core.evaluation.multi_replica import (
        SHARED_STATE_CATEGORIES,
        UNSUPPORTED_STATE_CATEGORIES,
    )

    assert "admin_and_identity_repositories" in UNSUPPORTED_STATE_CATEGORIES
    assert "admin_and_identity_repositories" not in SHARED_STATE_CATEGORIES
    assert "approvals" in UNSUPPORTED_STATE_CATEGORIES
    deployment = (REPO_BASE / "deployment" / "multi-replica" / "README.md").read_text(
        encoding="utf-8"
    )
    assert "Admin roles, tenant users, superusers" in deployment
    assert "Not covered" in deployment


def test_capability_status_reflects_the_admin_identity_tranche():
    text = CAPABILITY_PATH.read_text(encoding="utf-8")
    assert "13 screens" in text, "capability matrix still claims the wrong console screen count"
    assert "11 screens" not in text
    assert "services are not yet rewired" not in text
    for capability in (
        "Third-party auth provider registry",
        "Per-tenant API keys",
        "Admin RBAC and user mutations",
        "Feedback API",
        "Evaluation capability map",
    ):
        assert capability in text, f"capability matrix omits {capability!r}"
    # Closed UX/HITL work must not be presented as still-open tracked gaps.
    for closed in ("#157", "#158", "#163", "#164"):
        assert closed not in text, f"capability matrix still lists closed issue {closed}"
    assert "#320" not in text, "capability matrix still lists completed #320 as a tracked gap"


def test_production_readiness_no_longer_claims_typed_repositories_are_unwired():
    text = PRODUCTION_PATH.read_text(encoding="utf-8")
    assert "services are not yet rewired" not in text
    assert "foundation only" not in text
    for surface in ("auth provider", "API key", "admin"):
        assert surface.lower() in text.lower(), f"production readiness omits {surface!r}"
    for closed in ("#157", "#158", "#163", "#164"):
        assert closed not in text, f"production readiness still cites closed issue {closed}"


def test_security_docs_cover_auth_provider_api_key_and_admin_rbac():
    threat = (SECURITY_DIR / "threat-model.md").read_text(encoding="utf-8")
    plan = (SECURITY_DIR / "test-plan.md").read_text(encoding="utf-8")
    for threat_id in ("T-AUTH-5", "T-AUTH-6", "T-RBAC-4"):
        assert threat_id in threat, f"threat model omits {threat_id}"
        assert threat_id in plan, f"test plan does not map {threat_id}"
    for test_ref in (
        "tests/test_auth_providers.py::test_literal_secret_in_admin_patch_is_rejected",
        "tests/test_api_keys.py::test_create_stores_digest_but_never_the_raw_key",
        "tests/test_admin_rbac.py::test_tenant_admin_cannot_escalate_to_superuser",
    ):
        assert test_ref in plan, f"security test plan omits {test_ref}"


def test_ux_doc_matches_the_shipped_console_and_feedback_contract():
    text = UX_DOC_PATH.read_text(encoding="utf-8")
    assert "13 screens" in text
    assert "12 screens" not in text
    assert "until #319 feedback API lands" not in text
    assert "/v1/feedback" in text
    assert "/v1/feedback/summary" in text
    readme = (REPO_BASE / "README.md").read_text(encoding="utf-8")
    for line in ("/v1/feedback", "/v1/eval/datasets", "/v1/eval/datasets/{dataset_id}:run"):
        assert line in readme, f"README endpoint list omits {line}"
