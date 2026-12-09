# UX & API Architecture — Fronting UI Plan

> **Status: DELIVERED (reconciled 2026-11-15).** The API surface, Streamlit console and
> UX polish workstream M (#130-#136, #145) described here have shipped; §7 is a delivery
> record rather than a proposal. The next UX tranche (#151-#158) is partly delivered
> (#151 workspace/deep links, #152 background evaluation jobs, #153 Dataset Studio,
> #163 HITL Approvals console, #164 queue operations/SLA/safe export, #155 command
> palette/WCAG 2.2 AA, #156 responsive layout/density/themes, #157 role journeys/demo mode);
> the remaining item (#158 collaboration/feedback) and the
> forward-looking roadmap (multi-region/DR operations,
> eval expansion, golden paths, product UI) live in
> [enterprise-roadmap.md](enterprise-roadmap.md). Approval pagination/filter/tenant-scoped
> queue APIs (#175/#314) are delivered and consumed by the console (#376).

## 1. Purpose

Define (a) the public API surface that makes this backend usable by **any enterprise
architect** integrating the blueprint, and (b) the UX architecture for a fronting UI
built on top of it — in that order. The API is the contract; the UI is its first
non-trivial consumer and living proof that the contract is sufficient.

## 2. Personas & jobs-to-be-done

| Persona | Job to be done | Primary surfaces |
|---|---|---|
| **Enterprise architect** | Evaluate: what is pluggable, what does a request cost/latency, how do I swap vendor/model? | Introspection endpoints, `/docs` (OpenAPI), config viewer, governance status |
| **RAG/ML engineer** | Experiment: prompt, `top_k`, chunking, metric, model — compare outcomes quickly | `POST /v1/query`, experiments, evaluation, Query Studio UI |
| **Platform/ops engineer** | Operate: health, budgets, traces, failure rates, deploys | `/health`, `/ready`, governance, traces, Prometheus metrics |
| **Evaluator/analyst** | Measure: run evaluations/benchmarks, track regressions | `POST /v1/evaluate`, experiments, comparison tables |
| **Security/compliance reviewer** | Audit: who did what, were guardrails enforced, what PII was scrubbed | `/v1/audit`, `/v1/guardrails`, `/v1/access`, redacted traces |

## 3. Principles & the hard rule

1. **API-first.** FastAPI + Pydantic request/response models are the contract;
   OpenAPI (`/docs`, `/openapi.json`) is generated, never hand-maintained.
2. **UI over HTTP only.** The fronting UI must call the REST API — it must **never
   import `app.pipeline`, `core.*`, or build a pipeline itself.** If the UI cannot
   be built purely on the public API, the API is incomplete and must be extended
   first. This is the acceptance test for "usable by any enterprise architect";
   `tests/test_ui_console.py` enforces it with an AST scan.
3. **Versioned surface** (`/v1/...`), with the legacy `POST /query` kept as an alias
   during transition (existing tests depend on it).
4. **One error envelope** reusing the existing `FailureType` taxonomy
   (`core/services/failure_classifier.py`; see architecture §8.1 for the current
    members, including the API-level `not_ready`, `unauthorized`, `batch_too_large` and
    `rate_limited` (429 with `Retry-After`), the query guard `query_too_long`, and the
    guardrail `guardrail_input_blocked` / `guardrail_output_blocked`) + `request_id` +
    `failure_tags`.

5. **Redaction at the edge**: any config/trace/audit text leaving the API passes
   through `SensitiveDataRedactor`; `${VAR}`/`env:` references are never resolved in
   responses.
6. **No import-time side effects**: the pipeline is built in the FastAPI lifespan, so
   a failed model load fails startup loudly instead of crashing every import.

## 4. Current state (shipped)

- **HTTP surface** — 72 application routes (see §5) plus the generated `/docs`,
  `/redoc` and `/openapi.json`, all with typed response models where the payload is
  structured (`app/schemas.py`). Cross-cutting: `/v1` prefix, error
  envelope, `X-Request-ID` echo, optional config-driven API-key stub
  (`config/api.yaml`), `503 not_ready` before the lifespan completes.
- **Readiness** — `GET /ready` reports `status`, `config_revision` and a
  `describe_pipeline(...)` component summary; it reflects a successful
  `POST /v1/pipeline:rebuild`.
- **Introspection** — redacted effective config (`/v1/config`), models,
  embedding models, retrievers (with the *effective* `similarity_metric`), rerankers,
  evaluators, guardrails (resolved input/output chains, previewable while disabled)
  and the RBAC summary (`/v1/access`).
- **Query** — `POST /v1/query` (+ legacy `/query`) and `POST /v1/query:batch`
  (sequential or bounded parallel; per-item envelopes with their own `request_id`,
  cost and latency; one query failing never aborts the batch; `api.max_batch_size`).
  Requests may set `rerank` (`true`/`false`/omitted auto honors `reranking.enabled`)
  and `flag_run` (`true` persists metadata-only evidence keyed by tenant/owner/request_id;
  no raw query/docs/tokens are stored). Responses include `rerank_applied` and `flagged`.
- **Async operations (issue #279)** — `POST /v1/operations/query` returns an
  immediate operation id/request_id and executes in a bounded background worker;
  `GET /v1/operations/{op_id}` polls coarse status/progress; `GET /v1/operations`
  lists in-progress and recent completed operations and includes experiments in
  a unified view. Server-side `kind`, `owner`, `tenant`, `created_after`,
  deterministic `sort_by`/`order`, `page`/`page_size` and `total`/`has_more`
  support bounded queues (#298). `POST /v1/operations/{op_id}:cancel` cancels
  only queued query operations; `GET /v1/operations/{op_id}:events` returns a
  bounded, metadata-only lifecycle timeline with no query text, results or raw
  errors. Operations are owner+tenant scoped (identity subject when
  present, else a tenant-qualified `X-Client-Session` possession token);
  `mine=false` requires the `governance` capability, and a full bounded queue
  returns `429 rate_limited/operation_queue_full`. `BaseStore` persistence is
  honored when configured, with `store_ttl_seconds`; raw query payloads are not
  persisted. Completion reuses run history/telemetry/audit/cost without
  double-counting. Sync query endpoints remain unchanged.
- **Rebuild-and-run (issue #317)** — `POST /v1/operations:rebuild-and-run` swaps
  to a rebuilt pipeline (same overrides and governance opt-in as
  `POST /v1/pipeline:rebuild`) and then runs one query, tracked as a single async
  operation (`kind=rebuild_and_run`). `api.allow_rebuild=false` returns an
  immediate `403 rebuild_disabled`, and governance overrides without
  `allow_governance_override=true` return `400
  governance_override_requires_opt_in`. The worker reports deterministic stage
  progress (`config_validate` 5% → `config_write` 10% → `component_build` 50% →
  `pipeline_swap` 60% → `query` 100%) via `progress` and `:events`; a failed
  candidate build happens before the swap, so the live pipeline keeps serving.
  The result carries `config_revision`, the component summary and the redacted
  query envelope; raw query text is never stored in operation state.
- **Evaluation & experiments** — `POST /v1/evaluate` (active or named evaluator;
  auto-retrieves through the live pipeline when docs are omitted; ground truth is
  used only when the evaluator advertises `supports_ground_truth`), `POST
  /v1/experiments` (202) and `GET /v1/experiments/{exp_id}` backed by a bounded store and
  a thread pool. Experiments reuse the same composition root as the API (#75).
- **What-if** — `POST /v1/pipeline:rebuild`: deep-applies approved overrides to the
  base YAML in a temp workspace, builds everything, then atomically swaps the live
  pipeline (in-flight requests keep the old instance). Gated by
  `api.allow_rebuild`; governance overrides require `allow_governance_override`.
- **Ops** — `GET /v1/governance/status` (limits + spend window), `GET
  /v1/traces/{request_id}` (redacted trace from a bounded LRU), `GET /v1/metrics`
  (totals, per-stage p50/p95, failures, cost, guardrail decisions, cache) and
  `GET /metrics` (Prometheus exposition; 503 envelope when the `[observability]`
  extra is absent).
- **Audit** — `GET /v1/audit` over a bounded in-memory trail plus an optional
  append-only JSONL file (`config/audit.yaml`, disabled by default). An optional
  immutable hash-chained store adds sequence + `prev_hash` per record,
  `GET /v1/audit/verify`, `GET /v1/audit/evidence`, `GET /v1/audit/export` and
  retention `POST /v1/audit/purge` (export-before-delete), with optional regional
  routing (#55).
- **Persistence** — `config/persistence.yaml` selects a `BaseStore` backend for run
  history, traces, experiments and audit: `memory` (default), `sqlite` or
  `postgres` (#56), plus an optional typed repository layer (#297) with versioned
  envelopes, tenant/owner predicates, TTL and bounded pagination. `/ready` reports
  repository health; the shipped settings preserve in-memory behaviour.
- **Tenancy & admin** — `config/tenants.yaml`, `config/identity.yaml` and the
  `config/auth_providers.yaml` registry (#299) resolve the tenant/workspace/app and
  IdP identity across multiple OIDC/SCIM/SAML-bridge providers; `GET
  /v1/admin/tenants`, `POST /v1/admin/tenants/{tenant_id}`, `GET /v1/admin/users` and
  `GET/PATCH /v1/admin/users/{user_id}` expose the capability-gated read/update surface used by the console **Admin** screen
  (#57). The #301 admin RBAC surface adds organization/tenant-scoped role CRUD,
  tenant user lifecycle, superuser management and organization listing, with
  reserved-role, capability-escalation and last-superuser guards; the shipped
  `admin` role carries `tenant_admin`, `role_read`, `role_write`, `identity_read`,
  `identity_write` and `global_superuser`. `/v1/admin/auth-providers*` manages
  provider config with env-only secrets.
  `api.api_keys` in `config/api.yaml` opts into per-tenant `X-API-Key` credentials (#300):
  only an HMAC digest and visible prefix are persisted, and the admin lifecycle endpoints
  never echo raw secrets after creation.
- **Guardrails** — input/output chains built from `config/guardrails.yaml`
  (`injection`, `pii`, `deny_list`, `schema_validator`, plus profiles); blocks return
  **403** with the failure taxonomy, decisions appear in results/traces/metrics/audit.
- **Config & secrets** — 23 YAML files with strict Pydantic schemas, `${VAR}` /
  `env:` secret resolution at load time, and fail-fast startup validation; the same
  checks run in CI via `python -m app.config_validate`.
- **Implementations behind the contract** — registries/factories for models,
  embedders, retrievers (vector, FAISS, hybrid, knowledge-graph), rerankers,
  evaluators, chunkers, query expanders and guardrails, all selected by config.
- **Console** — 12 screens (§6) in a role-aware grouped navigation, a dependency-free
  17-step tour, a capability-filtered Get started checklist, role journeys with a safe
  local demo mode (#157), a persistent URL-backed workspace with saved views/runs and
  redacted export/import (#151), and a client that wraps every documented endpoint
  (HTTP only).

## 5. API surface v1 — endpoint matrix

Legend: **[E]**xisting. Every row is asserted by `tests/test_api_contract.py`
(`EXPECTED_PATHS` equality) and covered by endpoint tests.

| # | Method & path | Group | Notes |
|---|---|---|---|
| 1 | `POST /v1/query` | Core | `RAGPipeline.run`; `top_k`, `include_trace`, optional `documents`; optional `rerank` (`true/false/null`) overrides `reranking.enabled`; optional `flag_run` persists metadata-only evidence keyed by tenant/owner/request_id; response includes `rerank_applied`/`flagged` (#310) |
| 2 | `POST /v1/query:batch` | Core | sequential or parallel loop over #1; per-item envelopes + aggregate `summary`; `api.max_batch_size`; batch-level `rerank`/`flag_run` propagate to each item (#310) |
| 2a | `POST /v1/operations/query` | Core | async query submit (issue #279); 202 + immediate `id/request_id`; bounded worker; owner+tenant scoped; completion recorded to history/telemetry/audit/cost |
| 2a-r | `POST /v1/operations:rebuild-and-run` | Core | async rebuild-then-query operation (issue #317); synchronous `403 rebuild_disabled` / `400 governance_override_requires_opt_in` gates; deterministic stage progress (`config_validate→config_write→component_build→pipeline_swap→query`); `kind=rebuild_and_run`; owner+tenant scoped |
| 2b | `GET /v1/operations/{op_id}` | Core | poll async operation status/result/error; coarse progress; no cross-owner/tenant enumeration |
| 2c | `GET /v1/operations` | Core | list in-progress + recent completed operations; unified with experiments; `status/kind/mine/owner/tenant/created_after/sort_by/order/page/page_size/recent_window_seconds/limit`; `total/page/page_size/has_more`; `mine=false` needs `governance` |
| 2d | `POST /v1/operations/{op_id}:cancel` | Core | cancel queued query operations only; running/terminal/experiment operations return `409 invalid_request/operation_cancel_conflict`; owner+tenant scoped |
| 2e | `GET /v1/operations/{op_id}:events` | Core | bounded redacted lifecycle events for query and experiment operations; metadata only, never query text, results or raw errors |
| 3 | `POST /query` | Core | legacy alias of #1 (same envelope) |
| 4 | `GET /health` | Ops | liveness: process up |
| 5 | `GET /ready` | Ops | readiness: pipeline built; returns `config_revision` + `components` |
| 6 | `GET /v1/config` | Introspection | redacted effective config across all config files |
| 7 | `GET /v1/models`, `/v1/embedding-models` | Introspection | registry listings + active flags + active generation config |
| 8 | `GET /v1/retrievers`, `/v1/rerankers`, `/v1/evaluators` | Introspection | providers, default retriever, effective similarity metric, enabled flags |
| 9 | `GET /v1/guardrails` | Introspection | enabled/profile/providers + resolved input/output chains (previewable while disabled); per-section build errors reported, not raised |
| 9a | `GET /v1/guardrails/decisions` | Observability | bounded, redacted per-decision history (`request_id`/`guardrail`/`decision`/`stage` plus `since`/`until`/`page`/`page_size` filters); labels/reason redacted; cache replays marked `replayed=true` and excluded from hit-rate totals (#313) |
| 10 | `GET /v1/access` | Introspection | RBAC roles/personas, capabilities, request caps (config-driven, disabled by default); includes the caller's resolved tenant and `auth_method` (`anonymous`, `api_key`, `tenant_api_key`, or the IdP method) |
| 10b | `GET /v1/tenants` | Introspection | tenant/workspace/app identity + per-tenant policy (budget cap, retrieval depth, model allow-list, overlays); caller's resolved tenant + all configured tenants (#48) |
| 10c | `GET/POST/DELETE /scim/v2/Users` (`/scim/v2/Users/{user_id}`), `/scim/v2/Groups` (`/scim/v2/Groups/{group_id}`) | Provisioning | SCIM 2.0 user/group lifecycle; dedicated SCIM bearer token; group membership feeds IdP-group -> RBAC role mapping (#49) |
| 10d | `GET /v1/attribution` | Governance | request/spend totals grouped by tenant/workspace/app/user/cost_center over a rolling window (`tenant`, `window_seconds`, `since`, `until`, `app`, `user`, `model` filters) (#50, #312) |
| 10e | `GET /v1/admin/tenants` | Admin | tenant list with policy/limits; requires `tenant_admin` (or `rebuild`) (#57) |
| 10f | `POST /v1/admin/tenants/{tenant_id}` | Admin | apply and persist a tenant policy update (budget cap, top-k, model allow-list, workspace/app/cost center, organization); returns the scoped tenant list (#57, #316) |
| 10g | `GET /v1/admin/users`, `GET/PATCH /v1/admin/users/{user_id}` | Admin | identity/SCIM directory users plus tenant-scoped user read and mutation (active, roles, groups, cost center); requires `identity_read` / `identity_write` (#57, #316) |
| 10n | `GET /v1/admin/roles`, `POST /v1/admin/roles`, `PATCH /v1/admin/roles`, `DELETE /v1/admin/roles` | Admin | list builtin/custom roles and manage custom role capabilities/caps; reserved roles and unknown capabilities are rejected (`admin_reserved_role`, `admin_unknown_capability`); requires `role_read` / `role_write` (#301) |
| 10o | `GET /v1/admin/tenants/{tenant_id}/users`, `POST /v1/admin/tenants/{tenant_id}/users`, `DELETE /v1/admin/tenants/{tenant_id}/users/{user_id}`, `POST /v1/admin/tenants/{tenant_id}/users/{user_id}/roles` | Admin | tenant-scoped user lifecycle and role/group assignment; tenant admins stay inside their tenant, org admins inside their organization, and capability escalation is blocked (#301) |
| 10p | `GET /v1/admin/superusers`, `POST /v1/admin/superusers`, `DELETE /v1/admin/superusers` | Admin | list/add/remove global superusers; deleting the last superuser is rejected (`admin_last_superuser`) (#301) |
| 10q | `GET /v1/admin/organizations` | Admin | organization summary with member tenants from `access_control.organizations` and tenant `organization_id` links (#301) |
| 10h | `GET /v1/approvals`, `GET /v1/approvals/{request_id}`, `POST /v1/approvals/{request_id}/decision`, `GET /v1/approvals/{request_id}/history`, `POST /v1/approvals:bulk-decision` | Governance / HITL | config-driven HITL approval workflow (off by default): paginated list (`page`/`page_size`, bounded by `api.approvals_page_size_max`) with server-side filters (`status`, `action`, `policy`, `requester`, `tenant`, created/updated ranges), deterministic `sort_by`/`order`, tenant scoping; SLA metadata from `hitl.sla_seconds`, typed evidence references, ordered redacted decision history, bounded bulk approve/reject with partial-failure results; emits `policy/approval_decision` audit events per applied decision (#123, #175, #314) |
| 10i | `GET /v1/admin/auth-providers`, `POST /v1/admin/auth-providers` | Admin | list or upsert OIDC/SCIM/SAML-bridge providers from `config/auth_providers.yaml`; capability-gated (`rebuild`/`admin`); env-only secrets, never echoed (#299) |
| 10j | `GET /v1/admin/auth-providers/{provider_id}`, `PATCH /v1/admin/auth-providers/{provider_id}`, `DELETE /v1/admin/auth-providers/{provider_id}` | Admin | inspect, patch or delete a provider definition; 404 for unknown ids, 400 for literal secrets or unsupported providers (#299) |
| 10k | `POST /v1/admin/auth-providers/{provider_id}:test` | Admin | validate issuer/audience/jwks/secret and claim requirements before adoption; direct SAML reports a bridge-required error instead of failing startup (#299) |
| 10l | `GET /v1/admin/tenants/{tenant_id}/api-keys`, `POST /v1/admin/tenants/{tenant_id}/api-keys` | Admin | list or create per-tenant API keys; raw key is returned only once at creation; persisted records contain a visible prefix and HMAC digest only; capability-gated (`rebuild`/`admin`) and tenant-scoped (#300) |
| 10m | `POST /v1/admin/tenants/{tenant_id}/api-keys/{key_id}:rotate`, `DELETE /v1/admin/tenants/{tenant_id}/api-keys/{key_id}` | Admin | rotate or revoke a tenant key; previous digests stop authenticating immediately; redacted `api_key` audit events record lifecycle changes (#300) |
| 11 | `POST /v1/evaluate` | Evaluation | active or named evaluator; auto-retrieval; ground truth only when supported |
| 11a | `GET /v1/eval/trends` | Evaluation | metric trend series/summaries over recent eval points (tenant-scoped); RBAC `evaluate` |
| 11b | `GET /v1/eval/alerts` | Evaluation | regression alerts derived from `eval_datasets.regression` thresholds (firing/warning/critical); RBAC `evaluate` |
| 11c | `GET /v1/eval/datasets` | Evaluation | dataset catalog from `eval_datasets.yaml` (kind/domain/case/doc counts, availability); served even while runs are disabled (#318) |
| 11d | `POST /v1/eval/datasets/{dataset_id}:run` | Evaluation | 202; bounded background run over a configured dataset (`top_k`, `evaluator`, `max_cases`); owner/tenant scoped (#318) |
| 11e | `GET /v1/eval/datasets/runs/{job_id}` | Evaluation | status, ordered progress events, aggregates and bounded redacted case results; cancelled runs keep completed cases (#318) |
| 11f | `POST /v1/eval/datasets/runs/{job_id}:cancel` | Evaluation | request cancellation, applied between cases (#318) |
| 11g | `POST /v1/eval/datasets/runs/{job_id}:retry` | Evaluation | 202; start a new job for a terminal run (#318) |
| 11h | `POST /v1/eval/datasets/runs/{job_id}:resume` | Evaluation | 202; resume a cancelled run while preserving completed case rows (#318) |
| 11i | `POST /v1/feedback`, `GET /v1/feedback` | Feedback | submit and list bounded, redacted console feedback (`category`, optional `rating` 1-5/`screen`/`comment`/`request_id`), scoped by tenant + owner; category/filter/page bounds from `api.feedback` (#319) |
| 11j | `GET /v1/feedback/summary` | Feedback | aggregate counts, ratings average, by-category/by-screen totals and latest timestamp; redacted and tenant/owner scoped (#319) |
| 12 | `POST /v1/experiments` | Evaluation | 202; single run or `compare_embedding_models` / `compare_chunking_strategies` |
| 13 | `GET /v1/experiments/{exp_id}` | Evaluation | status/result from the bounded experiment store |
| 14 | `POST /v1/pipeline:rebuild` | What-if | construct-then-swap overrides; gated by `api.allow_rebuild` |
| 15 | `GET /v1/governance/status` | Governance | limits from config + spend window + counters (reported even when disabled); `window_seconds`/`since`/`until`/`app`/`user`/`model` filters bounded by `api.metrics` (#312) |
| 16 | `GET /v1/traces/{request_id}` | Observability | last-trace store (bounded LRU) with redacted `stages[]` timeline (`name`/`start_ms`/`duration_ms`/`share_pct`/`status`/`span_id`); 404 `trace_not_found` |
| 17 | `GET /v1/metrics` | Observability | aggregate stage latencies (mean/p50/p95), failures by type/tag, cost, guardrails, cache, eval trend/alert summary; same time/app/user/model filters (#312) |
| 17a | `GET /v1/metrics/models` | Observability | bounded per-model cost/latency totals plus time-bucket series (`bucket_seconds`, `max_points`; caps from `api.metrics`) (#312) |
| 17b | `GET /v1/governance/export.csv` | Governance | redacted, formula-safe CSV of the filtered run window (bounded by `api.metrics.export_max_rows`) (#312) |
| 18 | `GET /metrics` | Ops | Prometheus exposition of the same run counters (optional extra) |
| 19 | `GET /v1/audit` | Governance | audit events with `limit`/`event_type`/`request_id`/`tenant`/`outcome`/`since`/`until` filters; tenant scoped and redacted (#315) | `AuditEventsResponse` | `audit` |
| 20 | `GET /v1/audit/evidence` | Governance | evidence pack for a time window (`start`/`end`/`tenant`); optional `request_id` adds chain segment, verification, config revision, curated request summary and redacted trace metadata (`evidence_not_found` 404) (#311/#315) | `AuditEvidenceResponse` | `audit` |
| 21 | `GET /v1/audit/export` | Governance | download filtered events as JSON or `format=csv` (redacted, formula-safe, bounded by `api.audit_export_max_rows`) (#315) | JSON/CSV attachment | `audit` |
| 22 | `GET /v1/audit/verify` | Governance | verify immutable hash chain (`region`) | `VerifyResult` | `audit` |
| 23 | `POST /v1/audit/purge` | Governance | retention purge exporting before deletion | `PurgeResult` | `governance` |
| 20 | `GET /docs`, `GET /redoc`, `GET /openapi.json` | Docs | generated from the Pydantic models |

Cross-cutting (all endpoints): `/v1` ordering, error envelope per §3.4,
`X-Request-ID` echo, API-key auth **stub** (config-driven middleware, disabled by
default), and Pydantic response models so `/docs` is self-describing. Public paths
(`/health`, `/ready`, `/metrics`, `/docs`, `/redoc`, `/openapi.json`) bypass the key.

## 6. UX architecture — Streamlit console (`ui/`)

**Choice: Streamlit for v1.** Pure Python (no JS toolchain), fast iteration, and its
widget strengths (sliders, tables, plots) match the experimentation persona. Gradio is
narrower (single-model demos), Dash/NiceGUI are not better here, and a
React/Next.js frontend is the *production product* path — deferred to a later phase
because it is only justified once the API is stable (roadmap workstream F). Constraint
from §3.2 applies to every UI: HTTP only, no `core.*` imports.

For the scannable README entry point use the
[Streamlit console section](../README.md#streamlit-console-ux); for the detailed
screen-by-screen feature reference use [`docs/console-walkthrough.md`](console-walkthrough.md).
The repeatable demo/capture script is [`docs/showcase/demo-walkthrough.md`](showcase/demo-walkthrough.md).

### Page map → endpoint mapping

| Screen | User interactions | Endpoints |
|---|---|---|
| **Overview / Health** | wireframe 242 status/KPI chips, readiness + config revision, active model/retriever/reranker/evaluator, key-value component cards, redacted health/readiness detail expander, Get started checklist, role journey (Back/Next/Skip + docs links), demo-mode banner and reset | `/health`, `/ready`, `/v1/models`, `/v1/embedding-models`, `/v1/retrievers`, `/v1/rerankers`, `/v1/evaluators` |
| **Query Studio** | wireframe 243 structured answer card (status/cache/guardrail badges, latency/cost/document summary, Open trace + Flag run actions); task templates; enter query (or batch lines) synchronously or submit asynchronously for an instant `request_id` with in-place polling; `top_k`, include-trace and safe rerank-default control chips; ranked document score bars; stage latency chart, stable trace summary and combined Resilience + cache card with raw payloads behind labeled expanders; compact latency/cost/outcome comparison with a full-delta expander; copy/share Markdown + download; bounded local history with restore and **Compare with last run**; sidebar Operations panel filters/sorts/paginates owner-scoped work, shows progress + lifecycle events, links request ids to trace/audit/governance evidence, and confirms queued-query or queued rebuild-and-run cancel with failure-taxonomy errors and redacted payloads; Compare can submit the chosen override + query as one tracked `rebuild-and-run` operation | `/v1/query`, `/v1/query:batch`, `/v1/operations/query`, `/v1/operations:rebuild-and-run`, `/v1/operations/{op_id}`, `/v1/operations/{op_id}:cancel`, `/v1/operations/{op_id}:events`, `/v1/operations`, `/v1/config` |
| **Compare (what-if)** | wireframe 247 KPI strip (`Config revision`, `Components changed`, `Overrides applied`, `Before snapshot`), `Illustrative mock-up` caption, before/after pipeline cards with `not configured` values and `changed` chip, component-delta and applied-override tables with change legend, safe before-snapshot empty state, wireframe footnote, and raw rebuild payload behind the redacted expander; rebuild then run A/B queries | `/v1/pipeline:rebuild`, `/v1/query` |
| **Evaluation** | wireframe 248 `Illustrative mock-up` caption and `Dataset / Run / Results cards`, compact `Docs N | Cases N`, evaluator/query/GT and retrieval/metric captions; dataset picker (server catalog, built-in benchmark, pasted JSON, or Dataset Studio authoring with case/document editors, inline validation, save/duplicate and round-trip import/export), `Background job progress and status` with server-backed dataset runs (owner-scoped progress/events, aggregates, redacted case metrics, cancel/retry/resume, bounded session history and JSON/CSV export) plus explicit console-local fallback jobs (up to 200 cases: live progress, cancel between cases, retry failed / resume unfinished, partial results, bounded history, JSON/CSV export), abbreviated highlighted comparison matrix (`CP`, `AR`, `Faith`, `GT sim`), best-metric legend, `Average metric chart`, full-metric detail expander, evaluator dropdown, ground-truth guidance, metric explanations, optional ground truth, auto-retrieved docs; `Experiment status before raw JSON`, compact id/state/metrics line and redacted raw payload for launch + poll | `/v1/evaluators`, `/v1/eval/datasets`, `/v1/eval/datasets/{dataset_id}:run`, `/v1/eval/datasets/runs/{job_id}`, `/v1/eval/datasets/runs/{job_id}:cancel`, `/v1/eval/datasets/runs/{job_id}:retry`, `/v1/eval/datasets/runs/{job_id}:resume`, `/v1/query`, `/v1/evaluate`, `/v1/experiments`, `/v1/experiments/{exp_id}` |
| **Governance & Cost** | wireframe 245 severity alerts with `critical` chip, cost/policy KPI strip, cost-dimension and failure bar charts, stacked guardrail decisions with `N decisions` totals and cache-hit-excluded legend, server time/tenant/app/user/model filters, server CSV export, per-model series and attribution tables, and raw spend/Prometheus payloads behind labeled expanders | `/v1/governance/status`, `/v1/metrics`, `/v1/metrics/models`, `/v1/attribution`, `/v1/governance/export.csv`, `/metrics` |
| **Guardrails** | wireframe 246 status KPIs with `Illustrative mock-up` caption, ordered input/output chain cards with redacted option summaries, hit-rate KPI strip and stacked chart with `N decision(s)` totals and cache-hit-excluded legend, server decision history from `GET /v1/guardrails/decisions` with request/guardrail/decision/stage/time filters, pagination and replay markers, probe query to populate per-row redacted raw disclosures, and wireframe footnote | `/v1/guardrails`, `/v1/guardrails/decisions`, `/v1/metrics`, `/metrics` |
| **Approvals** | wireframe 249 `Illustrative mock-up` caption with `Request summary header` chips and `Reason` line, `Structured context and policy panels (no JSON dump)` key-values, `Evidence and correlation chips` with deep-link/copy-only cues, structured server decision history and `Explicit approve / reject confirmation`; HITL queue (default `pending`) sends action/policy/requester/tenant/age filters, sorting and bounded pagination to the server, uses server SLA/evidence metadata, and submits bulk approve/reject to the non-atomic `/v1/approvals:bulk-decision` endpoint with per-request outcomes; safe metadata-only JSON/CSV export; raw payload stays behind the redacted expander; requires `approve` capability | `/v1/approvals`, `/v1/approvals/{request_id}`, `/v1/approvals/{request_id}/decision`, `/v1/approvals/{request_id}/history`, `/v1/approvals:bulk-decision`, `/v1/access` |
| **Audit** | filter by `limit`/`event_type`/request id; export metadata-only CSV/JSON; `Summary KPIs`; timeline with event badges and actor/tenant/request correlation columns; expanded redacted detail | `/v1/audit` |
| **Access / RBAC** | wireframe 251 identity/access KPIs (`Access control`, `Role`, `Sign-in`, `Retrieval depth`, `Capabilities`), `Illustrative mock-up - HTTP-only console` caption, compact `Current persona` lines, grouped granted/not-granted capability cards with plain-language notes, `What this means (plain language)` card, safe no-context empty state, and redacted raw expander | `/v1/access` |
| **Admin** | wireframe 252 `Admin - tenant policy, directory and audit evidence` with `Illustrative mock-up - HTTP-only console` caption, tenant isolation/tenants/directory/active-users/recent-events KPIs, tenant scope + change-control banners, compact tenant policy cards, role/user/organization management, identity directory table, `Recent audit (metadata only)` table, confirmation-gated tenant updates, safe empty states, audit CSV export, and redacted raw expander; requires the admin capabilities (`tenant_admin`/`role_*`/`identity_*`) or `rebuild` | `/v1/admin/tenants`, `/v1/admin/tenants/{tenant_id}`, `/v1/admin/users`, `/v1/admin/users/{user_id}`, `/v1/admin/roles`, `/v1/admin/tenants/{tenant_id}/users`, `/v1/admin/tenants/{tenant_id}/users/{user_id}`, `/v1/admin/tenants/{tenant_id}/users/{user_id}/roles`, `/v1/admin/superusers`, `/v1/admin/organizations`, `/v1/admin/auth-providers`, `/v1/admin/auth-providers/{provider_id}`, `/v1/admin/auth-providers/{provider_id}:test`, `/v1/access`, `/v1/audit` |
| **Feedback** | wireframe 254 `Illustrative mock-up - HTTP-only console` caption with privacy/redaction note, Total/Flagged/Promoted/Open-flags KPIs, compact `Reason breakdown`, status/reason-badged review table, JSON/CSV exports, selected-request card with Save/Promote/Open trace/Remove actions, redacted raw payload, and wireframe footnote; flag/save actions also submit redacted feedback to the #319 API and the screen shows server summary/recent records | `/v1/feedback`, `/v1/feedback/summary`, `/v1/traces/{request_id}`, `/v1/audit/evidence` |
| **Traces** | wireframe 244 request lookup with #311-safe empty state; structured request summary (identity/scope/KPIs/OTel/failure badges), timeline/waterfall from `stages[]` with span caption, compact A/B/Delta compare first with full diff behind expander (two-request diff is console-side; no server diff endpoint), curated guardrail/resilience cards, drill-down raw payload behind `Raw (redacted)`, cross-links to audit/metrics/governance/feedback for the same request, redacted JSON/Markdown evidence pack | `/v1/traces/{request_id}`, `/v1/audit/evidence`, `/v1/audit`, `/v1/metrics`, `/v1/governance/status` |
| **Settings (read-only)** | wireframe 253 read-only settings with `Illustrative mock-up - HTTP-only console` caption, redacted effective-config caption, active model/retriever/reranking/evaluator/cache KPIs, compact models/retrieval/reranking/evaluation/guardrails/observability/cache cards, safe no-config empty state, `Design system (component library)` preview, `Raw (redacted)` advanced expander with masked secrets/env references, and wireframe footnote | `/v1/config`, `/v1/models`, `/v1/embedding-models`, `/v1/retrievers`, `/v1/rerankers`, `/v1/evaluators`, `/v1/guardrails` |

The Operations panel is server-backed and owner-scoped: authenticated subjects remain
stable across refresh, while anonymous sessions use a UI-generated possession token that
survives navigation/reruns within the browser session.

No config-editing UI in v1 (write path = files in `config/`); `pipeline:rebuild` in the
UI is expressed as preset "what-if" selections, keeping humans as the owners of YAML.
The sidebar also exposes the API base URL, the optional API key and an **Appearance**
panel (theme, density, table layout, #156). Dense tables use a shared responsive
wrapper (#255): wide layouts show a contained table, while tablet/mobile widths show
cards with the same columns and actions. Approvals, Audit, Traces and Admin add compact
card density without hiding values or controls.

### Role-aware navigation and onboarding (#130)

The sidebar is grouped rather than a flat list: **Start here** (Overview),
**Experiment** (Query Studio, Compare, Evaluation), **Governance & security**
(Governance & Cost, Guardrails, Approvals, Feedback, Access), **Operate** (Traces,
Audit, Admin) and **Reference** (Settings).
The console resolves the caller via `GET /v1/access` and uses the reported role and
capabilities to:

- **land on the right screen** - admin -> Overview, analyst/evaluator -> Evaluation,
  security/compliance -> Guardrails, ops/finops -> Governance & Cost, query-only -> Query Studio;
- **hide screens the role cannot open** (with a count and a **Show all screens** override
  that previews the full surface);
- show a **Role / tenant** caption and capability-filtered **Quick actions**.

**Overview** carries the **Get started** checklist (connect -> query -> trace -> evaluate
-> governance, plus guardrails/audit/admin for roles that hold those capabilities) whose
progress is derived from completed actions in the session, not just from visiting a
screen. `ui/navigation.py` holds the pure navigation contract (groups, capabilities,
landing rules, checklist) so it is unit-tested without Streamlit.
`ui/tour.py` guides a first-run user through 17 steps (connect, overview, checklist, role
journeys/demo mode, persistent workspace, then one per screen).

### Role journeys and demo mode (#157)

`ui/journeys.py` defines five persona journeys (Architect, Analyst,
Security/Compliance, Ops, Admin) with 4-6 ordered steps each. Every step names a real
console screen, a goal, a try-it hint and a documentation link (rendered with
`doc_url()` against the repo on `main`), so a persona can walk the console in under ten
minutes. The sidebar shows the active step, **Start / restart**, **Skip** and a docs
link; the main area shows **Back / Next / Finish**, **Skip**, **Open screen** and a
progress bar driven by `journey_visited`. Progress and the copyable plan come from
pure helpers (`journey_progress`, `journey_markdown`).

**Demo mode** is a local simulation, not a sandbox: `ui/demo.py::DemoApi` subclasses
the HTTP client and serves fixtures from `ui/journeys.py` without calling
`requests`, so the console cannot read or write production tenant data. Starting a
demo seeds query history, the last trace id, a saved dataset, guardrail/audit/admin
flags, and a `demo` tenant/`showcase` workspace, then starts that persona journey.
**Exit demo and reset** calls `demo_reset_state()` (workspace reset + cleared seed)
and returns to Overview. `tests/test_ui_journeys_demo.py` asserts the seed/reset
contract, fixture shapes and that the demo client never performs HTTP requests.

### Keyboard access and accessibility (#155)

The **Command palette** (sidebar button, or `?palette=1` deep link) is a keyboard-first
launcher over screens, quick actions, recent request ids and tenants. Typing `Enter`
runs the search, `Tab`/`Shift+Tab` moves through results and `Enter`/`Space` opens one;
`/`, `>`, `#` and `@` filter by kind. Capability filtering reuses `ui/navigation.py`, so
the palette never offers a screen the caller cannot open. Streamlit cannot bind a global
`Ctrl/Cmd+K` without a custom component, so the shortcut is documented alongside the
reachable alternatives.

**Keyboard shortcuts** opens an in-app overlay with the keyboard map, the WCAG 2.2 AA
checklist and the documented exceptions (`ui/palette.py`, `ui/a11y.py`). The console also
injects a skip link (`Skip to main content`), a global `:focus-visible` ring, reduced-motion
resets and table reflow rules. The decision record, screen-reader test script and known
exceptions live in [accessibility.md](accessibility.md).

### Responsive layout, density and themes (#156)

`ui/theme.py` is the pure appearance contract: named breakpoints (`compact` 0-639 px,
`tablet` 640-1023 px, `desktop` 1024-1439 px, `wide` 1440 px+), three themes
(`Light`, `Dark`, `High contrast`), two densities (`Comfortable`, `Compact`) and a
table-to-card mapper. The sidebar **Appearance** panel switches theme, density and
table layout without leaving the current screen (the values live in session state, so
query text, workspace and saved views survive). Every text/muted/accent/status token
meets WCAG 2.2 AA (4.5:1) against its background and chart colours meet 3:1;
`theme.theme_contrast_rows()` produces the evidence. Tables that cannot fit degrade to
`.genai-card` cards that preserve **every** column and action, so no control disappears
on narrow viewports. Approved wireframe 255 (`Responsive density parity`) makes this
contract explicit: `Desktop 1280 px` keeps a contained scrolling table, `Mobile 375 px /
tablet 768 px` render one-column cards with no page-level horizontal scroll, and
`Compact operational density` tightens card padding/margins for `Approvals | Audit |
Traces | Admin` without hiding labels, values, filters or actions. Tokens, breakpoints
and the degradation contract are documented in [layout-and-theme.md](layout-and-theme.md);
`tests/test_ui_theme.py`, `tests/test_ui_responsive.py` and
`tests/test_ui_wireframe_255.py` cover the helpers and the app wiring.

### Trust banners, actions and progress (#256)

Approved wireframe 256 makes the cross-cutting trust contract explicit in the Appearance
panel: `DEMO` marks local fixtures with no backend requests, `REDACTED` masks sensitive
values, `READ-ONLY` points YAML at the source of truth, `SCOPED` limits results to the
resolved tenant, and `ADMIN / DESTRUCTIVE` confirms before continuing. The same contract
keeps one primary action per surface, quiet secondary actions, explicit
`Cancel job`/`Apply what-if & run`/`Submit decision` hierarchy, and consequence-naming
confirmation copy. Loading cues stay visible during refresh for query, batch, pipeline
rebuild and evaluation jobs, using a deterministic fill when a percentage is known and a
skeleton otherwise. `ui/trust_view.py` remains pure and HTTP-only; the app consumes it via
`trust_banner_markdown`, `action_markdown`, `progress_markdown` and the wireframe summary
from Appearance, while `tests/test_ui_trust_view.py` and `tests/test_ui_wireframe_256.py`
guard the contract.

### Persistent workspace and shareable deep links (#151)

`ui/workspace.py` is the pure, Streamlit-free state contract. A versioned workspace
captures the active screen, navigation/access scope, Query Studio, Compare, Evaluation,
Governance, Audit and Traces filters, recent and pinned runs, and saved views. It is
normalized, bounded (10 recent runs, 20 saved runs, 5 saved views per screen, 20k dataset
chars) and redacted before it can leave the process.

- **Reload and back/forward** — the active workspace is encoded into managed URL
  parameters: direct `screen`/`query`/`request_id` keys plus a compact, zlib-compressed
  base64 `ws` payload. State is applied only when its signature changes, so Streamlit
  reruns do not fight the URL. Streamlit `>=1.65` is required for query-param
  back/forward.
- **Deep links** — **Share this view** builds an absolute URL capped at 12,000 characters;
  when over budget it strips bulk fields first (dataset/response text, saved-view
  snapshots, history) and tells the user. A direct `request_id` link opens Traces.
- **Saved views and saved runs** — every screen can save/apply/remove a named view;
  Query Studio's **Recent runs** panel can pin a run into the workspace so it survives
  reload and appears in a saved link.
- **Export/import/reset** — the sidebar exports redacted workspace JSON limited to
  256 KiB, imports it back through the same normalizer, and resets the workspace plus
  managed widgets without touching backend state.
- **Scope safety** — when tenancy/identity narrows the caller, a workspace from another
  tenant/workspace/app is filtered to accessible screens and sections instead of applied
  wholesale.

The HTTP-only rule still applies: the workspace is client-side; there are no new backend
routes. Tests live in `tests/test_ui_workspace.py` (codec, bounds, redaction, scope,
share URL, export/import) with AST wiring coverage in the UI tests.

### Query Studio workflow polish (#131)

The query screen is now a complete workflow rather than a single form:

- **Templates** - six task-focused presets (RAG basics, grounding check, compare
  retrievers, guardrail probe, chunking trade-offs, multi-doc synthesis) fill `query` and
  `top_k` without locking either field.
- **Tabbed result view** - Answer (cost/latency and copy/share), Documents (ranked scores),
  Trace (per-stage latency + redacted payload), Guardrails (decisions + flags), Resilience
  (provider events) and Cache (hit/miss + expansion), so diagnostics no longer require
  scrolling one long page.
- **Copy/share** - a Markdown render (query, answer, run metadata, documents, guardrail
  decisions, resilience, OTel ids, redaction note) is shown for copying and offered as a
  download; no secrets are read by the console.
- **Local history** - the last 20 single-query runs are kept in Streamlit session state,
  newest first, with outcome, latency, cost, cache, guardrail blocks and `request_id`.
  Select a run to restore its query/result or clear the history.
- **Compare with last run** - the same-query previous run (or the latest other run) is
  compared on outcome, failure type, latency, cost, document count, cache, guardrail
  decisions/blocks and answer change.

The pure workflow contract lives in `ui/query_studio.py` and is covered by
`tests/test_query_studio.py`; the tour step and README scenario were updated to match.

### Evaluation, trace and operations polish (#132-#136)

- **Evaluation (#132):** a dataset picker summarizes the built-in `data/benchmark.json`
  corpus (docs/cases) or the ad-hoc query/response; the screen explains which evaluators use
  ground truth, shows metric explanations next to results, and accumulates runs in a
  **comparison matrix**.
- **Dataset execution (#145):** the Evaluation screen now runs the built-in benchmark or a
  pasted JSON dataset end-to-end. Each case calls `POST /v1/query` and then
  `POST /v1/evaluate` (reference answers become `ground_truth`); query/evaluation failures are
  isolated per case. Results render as a case-by-metric matrix, average-score bar chart and a
  delta table against the previous run.
- **Background jobs (#152):** dataset evaluation no longer blocks the console. Runs execute
  on a worker thread (up to 200 cases) while an auto-refreshing panel (`st.fragment`) shows
  live progress, per-case rows and partial results. **Cancel** takes effect between cases
  (the in-flight case completes and is kept); **Retry failed cases** submits a new job for
  only the failed cases and overlays its rows on the originals; **Resume unfinished cases**
  also re-runs never-started cases after a cancel. The bounded job history (20 jobs) survives
  a page refresh within the console process, the focused job is deep-linkable
  (`eval_job` workspace parameter) and results export as JSON/CSV.
- **Dataset Studio (#153):** authors datasets without raw JSON — a case table editor
  (add/remove/reorder rows; query, reference/ground-truth, comma-separated tags), a
  document editor for corpus entries, inline validation with case-numbered errors
  (invalid rows are kept, never dropped silently), a case preview, benchmark-shaped or
  bare-list JSON import, round-trip JSON export (queries, references, tags and documents
  preserved, secrets redacted) and save/load/duplicate/delete of up to 10 named datasets.
  Saved datasets persist through the UX8 workspace layer (export/import and reload);
  bulk dataset payloads are stripped from share URLs to stay within budget.
- **Traces (#133):** traces render a stage-ordered **timeline/waterfall** (milliseconds and
  percent of total), a span list for filtering, OTel `trace_id`/`span_id` context and a
  defensive redaction-safe view alongside the raw trace.
- **Governance & Cost (#134):** time-range and tenant/app/user filters, an alerts preview
  derived from failure/guardrail rates, and CSV/JSON export of the metrics payload.
- **Admin (#135):** scope indicators show whether tenancy is active, sensitive updates require
  an explicit confirmation prompt, and recent audit events can be exported as CSV.
- **Polish (#136):** shared tooltips, empty states, accessible labels and failure-specific
  remediation hints replace bare error output.

These helpers are pure and Streamlit-free (`ui/evaluation.py`, `ui/traces.py`,
`ui/governance.py`, `ui/admin.py`, `ui/polish.py`) and covered by
`tests/test_ui_evaluation_ux.py`, `tests/test_ui_dataset_evaluation.py`,
`tests/test_ui_traces_timeline.py`, `tests/test_ui_governance_filters.py`,
`tests/test_ui_admin_safety.py` and `tests/test_ui_polish.py`.

The background job engine lives in `ui/eval_jobs.py` (job state machine, bounded store,
merge/export helpers; Streamlit-free and HTTP-only) and is covered by
`tests/test_ui_eval_jobs.py`. The Dataset Studio contract lives in
`ui/dataset_studio.py` (editor operations, validation, import/export, saved-dataset store;
Streamlit-free) and is covered by `tests/test_ui_dataset_studio.py`.

## 7. Delivery record (was: proposed issues)

| Proposed | Delivered as | Where |
|---|---|---|
| **A** API foundation: lifespan (no import-time build), `/health`, `/ready`, `/v1`, error envelope + request IDs, auth stub | #30 | `431fa3b` |
| **B** Introspection: redacted `/v1/config`, model/retriever/reranker/evaluator listings | #35 (+ `/v1/guardrails` #86, `/v1/access` #54) | `941712c`, `4986daa` |
| **C** Evaluation & experiment endpoints + id store | #36 | `6dbba58` |
| **D** What-if `POST /v1/pipeline:rebuild` | #37 | `aa6b957` |
| **E** Governance/observability endpoints, Prometheus `/metrics` | #38, #44 | `389dbe9`, `14995db` |
| **F** Batch query endpoint | #39 (+ parallel inference #27) | `ca9ecc8`, `dcafc3a` |
| **G** Streamlit console (`ui/`), HTTP-only rule, README quickstart | #40, plus guardrails/audit/access coverage #82 | `fb4f214`, `85c70b0` |
| **H** Contract tests: OpenAPI snapshot + error envelope/taxonomy | #41 | `41caeaf` |
| (added during delivery) | audit trail `GET /v1/audit` | #28 `6b3cb1c` |
| (added during delivery) | guardrail introspection, profiles, hit-rate metrics | #86 `4986daa`, #88 `2b762ae`, #87 `5ab41ee` |
| (added during delivery) | docs reconciliation (this document) | #81 |
| (added during delivery) | permission-aware retrieval (ACL metadata filtered before reranking/prompting) | #51 |
| (added during delivery) | immutable hash-chained audit, retention + evidence/export/verify/purge | #55 `12ab4ec` |
| (added during delivery) | pluggable persistence (`BaseStore`: memory/SQLite/Postgres) | #56 `94de739` |
| (added during delivery) | multi-tenant admin API + console **Admin** screen | #57 `8234b06`, `325d025` |
| (added during delivery) | UX polish: role-aware navigation + checklist; Query Studio templates/history/compare/tabs/share | #130, #131 |
| (added during delivery) | UX polish: evaluation dataset/GT/comparison; traces timeline; governance filters/export; admin safety; a11y/error remediation | #132-#136 |
| (added during delivery) | evaluation dataset execution: per-case query + evaluate, failure isolation, matrix, averages, run delta | #145 |
| (added during delivery) | persistent workspace, URL/deep links, saved views/runs, redacted export/import | #151 |
| (added during delivery) | HITL Approvals console: queue/detail, redacted context, evidence ids, approve/reject decisions | #163 |
| (added during delivery) | HITL queue operations: filters/search/sort/pagination, SLA/aging, safe metadata export, sequential bulk decisions with partial-failure reporting (UI-only; backend contract #175) | #164 |
| (added during delivery) | background evaluation jobs: worker-thread dataset runs (<=200 cases) with live progress, cancel between cases, retry failed / resume unfinished, partial results, bounded history, JSON/CSV export | #152 |
| (added during delivery) | Dataset Studio: case/document editors, inline validation, preview, save/load/duplicate/delete, benchmark-shaped or bare-list import, round-trip export with redaction, saved datasets persisted via UX8 | #153 |
| (added during delivery) | cross-object evidence: request-id copy/validation, trace/audit/metrics/governance cross-links, two-request diff (stage latency/failure/docs/guardrails/resilience/cost), client-side audit request filter, redacted JSON/Markdown evidence pack, workspace deep links | #154 |
| (added during delivery) | command palette (`/`, `>`, `#`, `@` prefixes), keyboard-shortcuts overlay, skip link, focus rings, reduced motion, WCAG 2.2 AA checklist + decision record, screen-reader script | #155 |
| (added during delivery) | responsive breakpoints (375/768/1280 px), compact density, table-to-card degradation, light/dark/high-contrast themes, semantic status/chart colours, sticky sidebar actions, documented layout/theme tokens | #156 |
| (added during delivery) | role journeys (five personas, docs-linked steps, Back/Next/Skip, progress) and safe local demo mode (fixtures only, no HTTP, banner + reset), plus guardrails/audit/admin checklist steps | #157 |
| (added during delivery) | async operations UX: instant request id, owner-scoped polling in Query Studio, server-backed operations panel including experiments, client-session header, HTTP-only demo fixtures | #280 (backend #279) |
| (added during delivery) | Settings parity: grouped effective-config cards, redacted KPI/provider summaries, responsive key-value tables and raw payload behind `Raw (redacted)` | #253 |
| (added during delivery) | Feedback parity: privacy banners, KPI/reason breakdown, semantic badges, structured review table/card, consistent redacted exports and share-link cues | #254 |
| (added during delivery) | Responsiveness/density parity: shared table→card wrapper for dense tables, tablet/mobile degradation without losing columns or actions, contained table scrolling, compact density for Approvals/Audit/Traces/Admin | #255 |
| (added during delivery) | Trust/copy polish: reusable demo/redacted/read-only/tenant-scoped/admin/destructive banners, primary/secondary/destructive action hierarchy, loading/skeleton/progress cues for query, batch, rebuild and evaluation jobs | #256 |
| (added during delivery) | QA/capture pass: viewport/theme/mode matrix, area checklist, target capture manifest, structural HTTP/theme/docs guards, and documented maintainer-link exception in `docs/showcase/qa-and-captures.md` | #257 |
| (wireframe implementation) | approved wireframe 242 Overview / Health parity: KPI chips, raw key-value component cards, redacted health/readiness detail note, guided checklist, section captions and footnote | #326 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 243 Query Studio parity: structured answer card/actions, control chips with safe rerank default, ranked documents, stage/total latency caption, stable trace and combined resilience/cache cards, compact comparison with full-delta expander | #327 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 244 Traces parity: request lookup with #311-safe empty state, structured summary card, timeline/waterfall with span caption, compact A/B/Delta compare with full diff expander, curated guardrail/resilience cards, drill-down raw payload and evidence pack | #328 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 245 Governance & Cost parity: severity alert chip, cost/policy KPI strip, cost-dimension and failure charts, stacked guardrail decisions with `N decisions` totals, cache-hit-excluded legend, filter/export caption, #312-safe empty state, and redacted raw expanders | #329 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 246 Guardrails parity: status KPIs, ordered input/output chain cards with redacted options, hit-rate chart with `N decision(s)` totals and cache-hit-excluded legend, #313-safe decision-history empty state, probe-driven rows with redacted raw disclosures, and wireframe footnote | #330 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 247 Compare parity: KPI strip, before/after pipeline cards with `not configured` and `changed` labels, component-delta and override tables with change legend, safe before-snapshot empty state, wireframe footnote, and redacted raw payload expander | #331 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 248 Evaluation parity: `Dataset / Run / Results cards` captions, compact dataset/run/results summaries, `Background job progress and status` with safe #318 empty state, abbreviated best-metric comparison matrix and chart, full-metric detail, and experiment status before redacted raw payload | #332 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 249 Approvals parity: `Request summary header` chips, redacted context/policy key-value panels, evidence chips with deep-link/copy-only cues, structured decision history, explicit confirmation copy, and redacted raw payload expander | #333 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 250 Audit parity: `Illustrative mock-up` caption, filter chips with #315-safe request-id note, `Summary KPIs`, prominent metadata-only CSV/JSON export, timeline with event badges and correlation columns, expanded redacted detail, and safe empty state | #334 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 251 Access parity: `Illustrative mock-up - HTTP-only console` caption, identity/access KPIs, compact persona lines, grouped granted/not-granted capability cards, `What this means (plain language)` notes, safe no-context empty state, and redacted raw expander | #335 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 252 Admin parity: `Illustrative mock-up - HTTP-only console` caption, tenant isolation/directory KPIs, scope + change-control banners, compact tenant policy cards, identity directory table, `Recent audit (metadata only)` table, confirmation-gated tenant updates, safe empty states, audit CSV export, and redacted raw expander | #336 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 253 Settings parity: `Illustrative mock-up - HTTP-only console` caption, redacted effective-config caption, compact models/retrieval/reranking/evaluation/guardrails/observability/cache cards, KPI summary, safe no-config empty state, `Raw (redacted)` advanced expander with masked secrets/env references, and `Illustrative wireframe - not a screenshot` footnote | #337 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 254 Feedback parity: `Illustrative mock-up - HTTP-only console` caption, privacy/redaction banner, Total/Flagged/Promoted/Open-flags KPIs, compact reason breakdown, status/reason-badged review table, JSON/CSV exports, selected-request card with Save/Promote/Open trace/Remove actions, redacted raw payload, safe empty state, and wireframe footnote | #338 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 255 Responsive density parity: global table-to-card degradation caption in Appearance, desktop contained-table/mobile one-column-card contract, no page-level horizontal scroll, compact operational density for Approvals/Audit/Traces/Admin, and `Illustrative wireframe - not a screenshot` footnote | #339 (`ui/wireframes-240-256`) |
| (wireframe implementation) | approved wireframe 256 Trust banners, actions and progress parity: Appearance summary for demo/redacted/read-only/scoped/admin/destructive banners, primary/secondary/destructive action hierarchy with consequence-naming copy, and deterministic query/batch/rebuild/evaluation loading cues that stay visible during refresh, plus `Illustrative wireframe - not a screenshot` footnote | #340 (`ui/wireframes-240-256`) |
| (admin console implementation) | Admin operations console `#304`: capability-gated tabs for auth providers (list/test/upsert, redacted metadata only), roles and capabilities (create/update/delete custom roles), tenant users/RBAC (list + role assignment), tenant API keys (create/rotate/revoke, visible prefix/metadata only — raw secret never displayed), global superusers (add/remove) and organizations; status badges, empty/error states, explicit confirmations for destructive actions, and request-id evidence links; `ApiClient` gains PATCH/DELETE plus the full `/v1/admin/*` surface | #304 (`ui/wireframes-240-256`) |
| (audit server evidence implementation) | Audit screen `#371`: consumes the shipped #315 endpoints - server-side `request_id` filter on `GET /v1/audit`, server `/v1/audit/export` CSV/JSON downloads (no browser fabrication), and a redacted `/v1/audit/evidence` pack in an expander; stale "client-side filter" / "#315 unshipped" captions removed | #371 (`ui/wireframes-240-256`) |
| (query-studio rerank/flag implementation) | Query Studio `#372`: per-request rerank override control (`Auto`/`Force on`/`Force off`) and a `Flag this run for review` checkbox send `rerank`/`flag_run` on `POST /v1/query`, `/v1/query:batch` and `/v1/operations/query`; result cards and badges render `rerank_override`/`rerank_applied`/`flagged`; the Flag run action re-runs with `flag_run=true` | #372 (`ui/wireframes-240-256`) |
| (traces stage/evidence implementation) | Traces `#373`: renders the shipped #311 server `stages[]` timeline/waterfall (start, duration, share, status, span id) with legacy `latency.stages` fallback, and fetches `GET /v1/audit/evidence` for a redacted server evidence summary embedded in the pack (local bundle kept as fallback for 404/403); stale "backend #311" empty-state copy removed | #373 (`ui/wireframes-240-256`) |
| (governance server implementation) | Governance & Cost `#374`: sends bounded `window_seconds`/`tenant`/`app`/`user`/`model` filters to `GET /v1/governance/status`, `/v1/metrics`, `/v1/attribution` and `/v1/metrics/models`; renders per-model series and attribution tables; downloads `GET /v1/governance/export.csv` with a local CSV fallback; stale "#312 pending" copy and display-only filter removed | #374 (`ui/wireframes-240-256`) |
| (guardrail server implementation) | Guardrails `#375`: sends request id/guardrail/decision/stage/since filters and bounded pagination to `GET /v1/guardrails/decisions`; renders redacted request/time/outcome/replay rows with raw per-row disclosure, marks cache replays and excludes them from hit-rate stats, removes the stale "backend #313" empty state, and keeps the per-query decision probe | #375 (`ui/wireframes-240-256`) |
| (approval server implementation) | Approvals `#376`: sends status/action/policy/requester/tenant/age filters, deterministic sort and bounded pagination to `GET /v1/approvals`; renders server SLA/evidence metadata and `GET /v1/approvals/{request_id}/history`; submits selected pending requests to non-atomic `POST /v1/approvals:bulk-decision` and shows per-request applied/skipped/failed outcomes; tenant widening remains a backend 403 and display-only filter copy is removed | #376 (`ui/wireframes-240-256`) |
| (operations rebuild-and-run implementation) | Operations `#398`: Compare submits the selected override + query to `POST /v1/operations:rebuild-and-run`; the Operations panel polls the owner-scoped operation, renders deterministic stage/percent progress, the redacted config revision/components/applied overrides/query status result, lifecycle events and queued cancel, with failure-taxonomy rendering for disabled rebuild and governance opt-in | #398 (`ui/wireframes-240-256`) |
| (server dataset run implementation) | Evaluation `#399`: lists `GET /v1/eval/datasets`, submits `POST /v1/eval/datasets/{dataset_id}:run`, polls `GET /v1/eval/datasets/runs/{job_id}` for progress/events/aggregates and renders redacted case metrics only; wires cancel/retry/resume endpoints and keeps console-local jobs as an explicit fallback when server runs are disabled or unavailable | #399 (`ui/wireframes-240-256`) |

The forward roadmap (horizons H0-H4, workstreams A-M) is tracked in
[enterprise-roadmap.md](enterprise-roadmap.md) and the GitHub Project board. Async
long-running operations landed as **#279 (bot-uni backend/contracts)** and are consumed
by **#280 (bot-win console UX)**; API/UX items beyond that (token streaming, React
console, pipeline composer, graph visualizations) remain roadmap work.

## 8. Delivery plan

- **P0 (this document)** — retrospective artifact; review gate. Done.
- **P1 — Phase-2 completion:** #16, #17, #18, #1, #34. Done.
- **P2 — API expansion:** A-F above, plus #42 ground-truth scoring, #21 evaluation
  engine, #22 benchmarks and #23-#29 retrieval/eval/ops features. Done.
- **P3 — UX console:** G above, kept strictly over the API (§3.2), plus README
  quickstart, a guided tour and the capability-gated **Admin** screen (#57). Done.
- **P3.1 — UX polish (workstream M):** grouped/role-aware navigation and onboarding
  (#130), Query Studio templates/history/compare/tabs/share (#131), evaluation
  dataset/GT/comparison UX (#132), dataset execution + averages (#145), trace timeline
  (#133), governance filters/export (#134), admin safety (#135) and
  a11y/empty-state/error remediation (#136). Done.
- **P3.2 — Next UX tranche (workstream M):** persistence/deep links (#151) **done**;
  HITL Approvals review/decision console (#163) **done**; approvals queue
  operations/SLA/safe export (#164) **done** (server-side queue landed as #175);
  background evaluation jobs (#152) **done**; Dataset Studio (#153) **done**;
  cross-object evidence (#154) **done**; command
  palette/WCAG 2.2 AA (#155) **done**; responsive layout/density/themes (#156) **done**;
  role journeys/demo mode (#157) **done**; collaboration/feedback (#158) **done**.
- **P4 (#279/#280, done)** — Async long-running operations for query jobs:
  `/v1/query` and `/v1/query:batch` stay synchronous; async operation submit/poll/list
  endpoints provide an instant `request_id`, owner+tenant scoped visibility, coarse
  status/progress and a bounded recent-completed window; the UI consumes them HTTP-only
  with Query Studio polling and an always-available operations panel. Token
  streaming/SSE/WebSocket remains separate D3 follow-up.
- **P5 (optional, later)** — React/Next.js product frontend reusing the same OpenAPI
  contract; tracked as workstream F in the enterprise roadmap (not committed).
