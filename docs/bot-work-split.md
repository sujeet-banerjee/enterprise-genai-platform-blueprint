# Bot work split (current open items)

Reconciled 2026-12-08 after PR #394 merged into `ui/wireframes-240-256` as `51f71ff` (`origin/main` remains `5010d6d`). Bot-win has merged the UI look/feel plan (#240-#257), #280 async console, #303 operations console, daily-review fixes #290, all 17 wireframe implementations (#324-#340), admin UI #304, and post-API parity #371-#376. Bot-uni cross-cutting guard/support #265, maintainer-assigned docs exception #268, backend #279, #297 typed repositories, #298 operations APIs, #299 third-party auth provider registry, #300 per-tenant API keys, #301 org/tenant RBAC + superusers, #310 rerank override/flagged runs, #311 trace stage timeline/evidence pack, #312 governance filters/CSV/per-model series, #313 guardrail decision history, #314 approval SLA/evidence/history/bulk, #315 audit request-id/export/evidence, #316 admin persistence + user mutations, and #319 feedback API are done.

Open items: umbrella **#43**; **#193** (LinkedIn package, MANUAL, maintainer approves/publishes); **#232** (external demo capture links, MANUAL, bot-win); **#302** contract/docs/guards (bot-uni); wireframe backend follow-up **#320** eval capability mapping (bot-uni); umbrella **#308** (open) for visible verification and the maintainer's explicit final-merge approval. #304 and parity #371-#376 are closed, so no known stale "requires backend #31x" placeholders remain from the earlier review. No merge to `main` until #308 is closed (visible verification) and the maintainer explicitly approves. Re-check open issues and PRs before each item.

## Live reconciliation (2026-12-05)

| Issue | Owner | Project #8 Status | Workstream | Milestone |
|---|---|---|---|---|
| **#43** | unassigned (umbrella) | Todo | Cross-cutting | — |
| **#193** | bot-uni | In Progress | Cross-cutting | H5 - Proof & showcase |
| **#232** | bot-win | Todo | Cross-cutting | — |
| **#297** | bot-uni | Done | E Platform engineering | H4 - Post-G6 hardening & UX |
| **#298** | bot-uni | Done | D Serving & scale | H4 - Post-G6 hardening & UX |
| **#299** | bot-uni | Done | A Multi-tenancy & identity | H4 - Post-G6 hardening & UX |
| **#300** | bot-uni | Done | A Multi-tenancy & identity | H4 - Post-G6 hardening & UX |
| **#301** | bot-uni | Done | A Multi-tenancy & identity | H4 - Post-G6 hardening & UX |
| **#302** | bot-uni | Todo | Cross-cutting | H4 - Post-G6 hardening & UX |
| **#303** | bot-win | Done | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#304** | bot-win | Done (backend #301 + #316) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#308** | bot-win | In Progress (implementations + parity closed; visible verification pending) | M UX polish & adoption | — |
| **#324** | bot-win | Done (wireframe 240) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#325** | bot-win | Done (wireframe 241) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#326** | bot-win | Done (wireframe 242) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#327** | bot-win | Done (wireframe 243) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#328** | bot-win | Done (wireframe 244) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#329** | bot-win | Done (wireframe 245) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#330** | bot-win | Done (wireframe 246) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#331** | bot-win | Done (wireframe 247) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#332** | bot-win | Done (wireframe 248) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#333** | bot-win | Done (wireframe 249) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#334** | bot-win | Done (wireframe 250) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#335** | bot-win | Done (wireframe 251) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#336** | bot-win | Done (wireframe 252) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#337** | bot-win | Done (wireframe 253) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#338** | bot-win | Done (wireframe 254) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#339** | bot-win | Done (wireframe 255) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#340** | bot-win | Done (wireframe 256) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#310** | bot-uni | Done | D Serving & scale | H4 - Post-G6 hardening & UX |
| **#311** | bot-uni | Done | C Observability & eval | H4 - Post-G6 hardening & UX |
| **#312** | bot-uni | Done | C Observability & eval | H4 - Post-G6 hardening & UX |
| **#313** | bot-uni | Done | B Guardrails & governance | H4 - Post-G6 hardening & UX |
| **#314** | bot-uni | Done | B Guardrails & governance | H4 - Post-G6 hardening & UX |
| **#315** | bot-uni | Done | B Guardrails & governance | H4 - Post-G6 hardening & UX |
| **#316** | bot-uni | Done | A Multi-tenancy & identity | H4 - Post-G6 hardening & UX |
| **#317** | bot-uni | Done (PR #383, `c5f09a7`) | D Serving & scale | H4 - Post-G6 hardening & UX |
| **#318** | bot-uni | Done (PR #392, `d043a61`) | K Eval expansion & CI gates | H4 - Post-G6 hardening & UX |
| **#319** | bot-uni | Done (PR #394, `51f71ff`) | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#320** | bot-uni | Todo | A Multi-tenancy & identity | H4 - Post-G6 hardening & UX |
| **#371** | bot-win | Done | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#372** | bot-win | Done | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#373** | bot-win | Done | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#374** | bot-win | Done | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#375** | bot-win | Done | M UX polish & adoption | H4 - Post-G6 hardening & UX |
| **#376** | bot-win | Done | M UX polish & adoption | H4 - Post-G6 hardening & UX |

New H4 tranche: durable ongoing tasks and admin identity state. Bot-uni owns backend/repositories/APIs/config/contracts/docs (#297-#302); bot-win owns HTTP-only UI consumers (#303-#304). The 2026-11-27 wireframe review follows the same boundary: every API/backend extension or new backend workflow (#310-#320) is bot-uni; every Streamlit implementation of the 17 wireframes is bot-win. The maintainer approved the wireframe designs in #308; the 17 implementation trackers #324-#340, post-API parity #371-#376, and admin UI #304 are now closed on `ui/wireframes-240-256`; visible verification and the maintainer final-merge approval remain. Screens must consume the shipped APIs rather than keep stale placeholders or client-side fallbacks. New issues carry `owner:bot-uni` or `owner:bot-win` labels and are Project #8 Todo items.

### API delivery into the UI integration branch

`ui/wireframes-240-256` is the shared integration branch: bot-win commits `ui/` work there, and bot-uni API work must be available there before UI implementation depends on it. Bot-uni does **not** commit directly to that branch; bot-uni cuts short-lived `api/wireframes-<issue>-<slug>` branches from the latest `ui/wireframes-240-256` head and opens PRs whose base is `ui/wireframes-240-256`, never `main`. API PRs touch only `core/`, `app/`, `config/`, `tests/`, and backend/contract docs; they carry typed schemas and `tests/test_api_contract.py` updates. Once an API PR is green and merged, bot-win pulls/rebases `ui/wireframes-240-256` and consumes the updated routes/contracts.

Delivery order for the UI-facing API work: **#298**, **#310-#319** are done. Remaining: **#320**; the #301 admin RBAC and #316 admin persistence/user mutation dependencies for **#304** are merged, and #304 plus parity **#371-#376** are closed. No API PR targets `main`; the final `ui/wireframes-240-256` → `main` PR happens only after #308 (visible verification) is closed and the maintainer explicitly approves.

## Bot identities

- **enterprise-gen-ai-bot-uni[bot]** — GitHub user id `353626911`, App
  `enterprise-gen-ai-bot-uni` (App ID `5652767`, Client ID `Iv23liwXdRBYiE8NXU8d`,
  installation `179480668`). Git author/committer:
  `enterprise-gen-ai-bot-uni[bot] <353626911+enterprise-gen-ai-bot-uni[bot]@users.noreply.github.com>`.
  Auth via installation token; keep keys outside the repo.
- **enterprise-gen-ai-bot-win[bot]** — GitHub user id `353281915`, App
  `enterprise-gen-ai-bot-win` (App ID `5640658`, Client ID `Iv23ctVFNlANdHYlLOMG`,
  installation `179214525`). Git author/committer:
  `enterprise-gen-ai-bot-win[bot] <353281915+enterprise-gen-ai-bot-win[bot]@users.noreply.github.com>`.
  Auth via the GitHub App helper, not a shared `GH_TOKEN`.

## Work items for enterprise-gen-ai-bot-uni — platform, backend, CI and docs

| Order | Item | Notes |
|---|---|---|
| 1 | **#279 Async operations API/contracts** (H4, D3/M, `owner:bot-uni`) | Done via PR #289 (`216a3c5`): bounded async query service, `POST /v1/operations/query` / `GET /v1/operations/{id}` / `GET /v1/operations`, owner+tenant scoping, unified experiment listing, `BaseStore` TTL, and no raw payload persistence. Sync `/v1/query` and `/v1/query:batch` remain unchanged. |
| 2 | **#297 Typed persistence repositories** (H4, E, `owner:bot-uni`) | Done via PR #344 into `ui/wireframes-240-256` (`9411e89`): typed repository layer above `BaseStore`, versioned records, tenant/owner predicates, TTL/retention, pagination, shared SQLite/Postgres store, separate in-memory namespaces, redaction, config schema and `/ready` health. Full suite on merged head: 1972 passed / 11 skipped. |
| 3 | **#298 Ongoing-task APIs** (H4, D, `owner:bot-uni`) | Done via PR #341 into `ui/wireframes-240-256` (`b9f16be`): operations list filters/sort/pagination/total, queued-only cancel, redacted progress events. Enables bot-win #303. |
| 4 | **#299 Third-party auth provider registry** (H4, A, `owner:bot-uni`) | Done via PR #351 into `ui/wireframes-240-256` (`52aae5f`): `config/auth_providers.yaml`, generic OIDC/Keycloak/Okta/Azure AD/Google presets, deterministic tenant-scoped selection, SCIM persistence, SAML bridge, env-only secrets, dynamic resolver caching, workspace/app attribution, and redacted admin APIs. |
| 5 | **#300 Per-tenant API keys + API auth** (H4, A, `owner:bot-uni`) | Done via PR #355 into `ui/wireframes-240-256` (`e878078`): HMAC-SHA-256 digest-only per-tenant keys, unified auth precedence, admin create/list/rotate/revoke APIs, capability enforcement, tenant binding, redacted audit events, schemas/config/docs/contract updates, and 14 new tests. |
| 6 | **#301 Org/tenant RBAC and superusers** (H4, A, `owner:bot-uni`) | Done via PR #378 into `ui/wireframes-240-256` (`1f903b5`): org/tenant scope, role hierarchy, admin user/role/superuser APIs, capability-aware escalation and last-superuser guards, typed persistence, SCIM role resolution, redacted audit and docs/contract updates. |
| 7 | **#302 Contract/docs/qualification guards** (H4, Cross-cutting, `owner:bot-uni`) | Todo. After backend contracts and with bot-win #303/#304: route allowlist, typed schemas, redaction/tenant guards, docs reconciliation, multi-replica qualification boundary. |
| 8 | **#310-#320 Wireframe backend/API gaps** (H4, mixed workstreams, `owner:bot-uni`) | **#310 Done** via PR #359 into `ui/wireframes-240-256` (`e9046ce`): per-request `rerank` override (auto/on/off), `flag_run` metadata-only evidence, `rerank_applied`/`flagged` response fields, redacted trace/audit metadata, typed repository persistence, docs and 8 new tests. **#311 Done** via PR #363 into `ui/wireframes-240-256` (`a49e6e6`): ordered redacted `stages[]` trace timeline (`name`/`start_ms`/`duration_ms`/`share_pct`/`status`/optional `span_id`), request-scoped `GET /v1/audit/evidence?request_id=...` with chain segment/verification/config revision/redacted trace, typed `TraceStage`/`TraceResponse`, tenant scoping, `flag_run`-before-audit fix, docs and 14 new tests. **#312 Done** via PR #365 into `ui/wireframes-240-256` (`a35084f`): time/app/user/model filters on governance status/metrics/attribution, bounded windows, redacted formula-safe `/v1/governance/export.csv`, bounded `/v1/metrics/models` series, typed schemas/contract/docs and 12 new tests. **#313 Done** via PR #367 (`a8ae061`, docs PR #366 `6db5ed7`): bounded `GET /v1/guardrails/decisions` with redacted labels/reason, tenant scoping, cache-replay exclusion from hit-rate, typed schemas and 10 new tests. **#314 Done** via PR #368 (`a2950ce`): config-driven approval SLA metadata, typed redacted evidence, ordered decision history, bounded bulk decisions with partial failures and per-applied audit events, tenant pre-flight isolation, RBAC coverage and 14 new tests. **#315 Done** via PR #370 (`3c9f8ed`): `request_id` filter on `/v1/audit`, tenant-scoped redacted `/v1/audit/export` (JSON/CSV, formula-safe, bounded), request-scoped `/v1/audit/evidence`, typed evidence/chain schemas, stricter cross-tenant 403 scoping, docs and 14 tests. **#316 Done** via PR #380 (`a442aa2`): persisted tenant policy overrides via typed repositories, user mutations (create/patch/delete + role assignment) with capability-aware escalation and last-superuser guards, typed schemas, docs and `tests/test_admin_mutations.py`. **#318 Done** via PR #392 (`d043a61`): `GET /v1/eval/datasets` catalog plus bounded server-backed dataset run jobs (run/status/cancel/retry/resume), owner/tenant scoping, progress events, retained completed cases, real IR metrics from retrieved doc ids, typed schemas, docs/contract and 19 tests. **#319 Done** via PR #394 (`51f71ff`): bounded, redacted, tenant/owner-scoped feedback service (`POST /v1/feedback`, `GET /v1/feedback`, `GET /v1/feedback/summary`), config-driven categories/bounds, typed repository persistence, typed schemas, contract/docs (72 routes) and 12 tests. Remaining: eval capability mapping (#320). #317 rebuild-and-run done (PR #383). |
| 9 | **Docs reconciliation after bot-win UI merges** | After each remaining #240-#257, #280, #303 and #304 merge, update this split, `docs/ux-and-api.md`, `docs/capability-status.md`, `docs/enterprise-roadmap.md`, and README links when behaviour changes. Avoid concurrent edits to files bot-win is editing. |
| 10 | **Manual #193 / umbrella #43 monitoring** | #193 draft is merged; only maintainer approval/publish remains. Update #43 checklist/status in small dedicated PRs. |
| 11 | **Standing daily review of bot-win work** | Check new bot-win PRs/check-ins (especially #303-#304 and parity #371-#376) for API coherence and contract regressions. Add one PR comment per review of yours. For merged check-ins that are not coherent with shipped APIs, open an `owner:bot-win` issue with file:line evidence and expected-vs-actual behaviour. Bot-uni stays read-only on `ui/*.py`. |

Completed by this workstream since the last split: **#179** cost/latency experiment
telemetry, **#180** budget-aware regression gates, **#181** config-driven parameter
sweep + Pareto report, **#195-#199** showcase harness/results/comparison, **#187/#188/
#190-#192** showcase docs, **#204** adoption kit, **#205** security qualification,
**#206** durable multi-replica profile (PR #263), **#223** identity-bound tenant
selection (PR #237), **#224** API rate limits (PR #261), **#225** supply-chain gates
(PR #239), **#265** UI look/feel cross-cutting guards (PR #266), **#279** async
operations API (PR #289), #300 per-tenant API keys (PR #355), #301 admin RBAC (PR #378), #310 rerank override/flagged runs (PR #359), #311 trace timeline/evidence pack (PR #363), #312 governance views (PR #365), #313 guardrail decisions (PR #367), #314 approval SLA/bulk/evidence (PR #368), #315 audit request-id/export/evidence (PR #370), docs follow-ups #260/#262/#264, and Dependabot PRs #258/#259.

## Work items for enterprise-gen-ai-bot-win — UX/console

| Order | Item | Notes |
|---|---|---|
| 1 | **#303 Ongoing tasks UI** (H4, M, `owner:bot-win`) | Done (operations console on `ui/wireframes-240-256`). Consumes the #298 operations list/get/cancel/events APIs. |
| 2 | **#304 Admin auth/RBAC UI** (H4, M, `owner:bot-win`) | Done. Consumes #297/#299/#300/#301/#316: auth provider, tenant users/roles, API key lifecycle, superuser/admin screens; no raw keys/tokens/claims; capability-gated controls. |
| 3 | **Wireframe implementation umbrella (#308) + #324-#340** (H4/H5, M, `owner:bot-win`) | The 17 maintainer-approved wireframes (`240`-`256`) are implemented, the #324-#340 trackers and parity #371-#376 are closed on `ui/wireframes-240-256`. #308 stays open until visible verification and the maintainer's explicit final-merge approval. Commit only to `ui/wireframes-240-256`; no PR to `main` yet. Do not edit `core/`, `app/`, `config/`, or backend docs. |
| 4 | **#371-#376 Post-API parity** (H4, M, `owner:bot-win`) | Done. Console wired to already-merged APIs: #371 audit filter/export/evidence (#315), #372 rerank override/flag run (#310), #373 trace stage timeline/evidence (#311), #374 governance filters/CSV/model series (#312), #375 guardrail decision history (#313), #376 approval SLA/evidence/history/bulk (#314). Stale "requires backend #31x" placeholders and client-side fallbacks removed. |
| 5 | **#232 showcase external capture links** (H5, MANUAL) | Maintainer runs the demo walkthrough in demo mode and publishes a 3-5 min recording plus screenshots externally, or approves committing image files; then replace `_Pending - add external link_` placeholders in `docs/showcase/demo-walkthrough.md` and close. |
| 6 | **UI plan document upkeep** | Keep `docs/ui-enterprise-look-and-feel-plan.md` consistent with implemented screen changes; do not edit backend/CI files without agreement. |

Completed by this workstream since the last split: #130-#136, #145, #151 (workspace/deep
links), #152 (background evaluation jobs), #153 (Dataset Studio authoring), #154
(cross-object evidence), #155 (command palette + WCAG 2.2 AA), #156 (responsive
layout/density/themes), #157 (role journeys + safe demo mode), #158 (collaboration/feedback,
PR #230), #163 (HITL review console), #164 (queue operations/SLA/safe export), #189
(showcase demo walkthrough, PR #231), the enterprise look-and-feel plan (PR #234), #235
(merge-artifact repairs), structured Approval/Audit/Access/Admin/Settings/Feedback/
responsive presentations (#249-#255), trust/copy/loading polish (#256, PR #306), #257 QA/capture manifest (`0925796`), #290 contract-alignment fixes (`51f7e5b`), and the #280 async operations console (PR #292).

## UI look/feel redistribution (2026-11-18)

| Plan area | Issues | Owner | Boundary |
|---|---|---|---|
| P0 branded shell, metadata, typography | #240 | bot-win | `ui/` app shell/theme only |
| P0 design-system primitives | #241 | bot-win | `ui/` components/theme only |
| P1 structured screens and visualizations | #242-#248 | bot-win | `ui/` screens; bot-uni verifies API contracts in #265 |
| P2 screen parity and responsiveness | #249-#255 (done) | bot-win | `ui/` screens/components; bot-uni verified contracts/docs in #265 |
| P3 trust/copy/loading polish, QA, captures | #256-#257 (done, PR #306 and `0925796`) | bot-win | `ui/` polish and visual QA; capture links/images need maintainer input; bot-uni verifies CI/API guards in #265 |
| Async operations backend/contracts | #279 (done, PR #289) | bot-uni | `core/`, `app/`, `config/`, schemas/tests/docs; no `ui/` edits; keep sync query endpoints |
| Async operations console UX | #280 (done, PR #292) | bot-win | `ui/` HTTP-only; no `app.*`/`core.*` imports; consume public operation APIs only |
| Cross-cutting contract, AST and docs guards | #265 (done, PR #266) | bot-uni | `tests/`, docs and backend contracts only; never `ui/` |
| README console walkthrough cleanup | #268 (maintainer-assigned exception) | bot-uni | README + `docs/` only; no `ui/` edits; external capture links stay with #232/bot-win |

#240-#257, #265, #279, #280, #290, #303-#304, #308, #324-#340 and #371-#376 are Project #8 items in Workstream **M UX polish & adoption** (or D3/M for async ops). #240-#257, #265, #279, #280, #290, #303-#304, #324-#340 and #371-#376 are Done; #308 is In Progress pending visible verification and the maintainer final-merge approval. ALL OK approved the designs; implementations and parity are closed, so the remaining gate is visible verification plus explicit approval.

## Operations/auth/admin tranche (2026-11-26)

| Area | Issues | Owner | Boundary |
|---|---|---|---|
| Typed persistence repositories | #297 | bot-uni | `core/`, `app/`, `config/`, `tests/`, backend docs; no `ui/` edits |
| Ongoing-task APIs/contracts | #298 | bot-uni | operations list/filter/sort/paginate, queued-only cancel, redacted progress events; no `ui/` edits |
| Third-party auth/identity providers | #299 | bot-uni | OIDC presets, SCIM persistence, SAML bridge, provider registry/config/admin APIs; no `ui/` edits |
| Per-tenant API keys and API auth | #300 | bot-uni | digest-only key storage, auth precedence, key lifecycle APIs; no `ui/` edits |
| Org/tenant RBAC and superusers | #301 | bot-uni | Done in `1f903b5`; admin roles/users/superuser APIs, capability checks, audit redaction; no `ui/` edits |
| Contract/docs/qualification guards | #302 | bot-uni | `tests/` and docs only; coordinates with #303/#304, never edits `ui/` |
| Ongoing tasks console | #303 | bot-win | `ui/` HTTP-only; consumes public operation APIs only; no backend/config edits |
| Admin auth/RBAC console | #304 | bot-win | `ui/` HTTP-only; consumes public admin APIs only; no backend/config edits |

#297-#301, #303-#304 and #316 are Done; #302 remains Todo in milestone **H4 - Post-G6 hardening & UX**. Workstreams: #297 E, #298 D, #299-#301 A, #302 Cross-cutting, #303-#304 M. Bot-uni must not edit `ui/*.py`; bot-win must not edit `core/`, `app/`, `config/`, or backend docs for this tranche.

## Wireframe-driven ownership map (2026-11-27)

The 17 rendered wireframes approved in #308 are UI implementation targets owned by bot-win. The
table records the backend dependencies from the PR #307 feasibility review; every backend/API item
is owned by bot-uni, and no backend item is reassigned to bot-win. The earlier UI slices
#240-#257 are merged, but design approval does not prove implementation; each wireframe now has an
open implementation issue and must be verified in the running Streamlit console.

| Wireframe | UI owner | Implementation tracker | Backend dependency | Boundary |
|---|---|---|---|---|
| `240-app-shell.svg` | bot-win | #324 | none | UI shell/theme; existing API contract suffices |
| `241-design-system-primitives.svg` | bot-win | #325 | none | Pure UI components; existing API contract suffices |
| `242-overview-health.svg` | bot-win | #326 | none | Overview screen; existing health/ready/metrics contracts suffice |
| `243-query-studio.svg` | bot-win | #327 | #310 (merged) | bot-win consumes rerank override/flagged-run responses; parity #372 |
| `244-traces-waterfall.svg` | bot-win | #328 | #311 (merged) | bot-win renders stage timeline/evidence; parity #373 |
| `245-governance-cost.svg` | bot-win | #329 | #312 (merged) | bot-win renders filters/CSV/series; parity #374 |
| `246-guardrails-view.svg` | bot-win | #330 | #313 (merged) | bot-win renders decision history; parity #375 |
| `247-compare-diff.svg` | bot-win | #331 | none | Compare screen; existing rebuild/evaluation contracts suffice |
| `248-evaluation-view.svg` | bot-win | #332 | #318 | bot-win consumes dataset catalog/job APIs; bot-uni owns jobs and datasets |
| `249-approvals-view.svg` | bot-win | #333 | #314 (merged) | bot-win renders SLA/evidence/bulk decisions; parity #376 |
| `250-audit-view.svg` | bot-win | #334 | #315 (merged) | bot-win renders request-id filter/CSV/evidence; parity #371 |
| `251-access-view.svg` | bot-win | #335 | none | Access/RBAC screen; existing `/v1/access` contract suffices |
| `252-admin-view.svg` | bot-win | #336 | #316 (#301 merged) | bot-win consumes admin APIs; backend ready (persistence/user mutations + RBAC merged) |
| `253-settings-view.svg` | bot-win | #337 | none | Read-only settings; existing config introspection suffices |
| `254-feedback-view.svg` | bot-win | #338 | #319 | bot-win consumes feedback API; bot-uni owns storage/summary/redaction |
| `255-responsive-density-parity.svg` | bot-win | #339 | none | Responsive/density parity; existing API contract suffices |
| `256-trust-actions-progress.svg` | bot-win | #340 | #298/#317 | bot-win renders progress/rebuild-and-run; bot-uni owns operations API |

The 17 wireframe implementations (#324-#340) are closed on `ui/wireframes-240-256`, but #308 stays
open for visible verification, the parity issues #371-#376, #304, and the maintainer's explicit
final-merge approval. All UI work must be committed to `ui/wireframes-240-256`; bot-uni API work
arrives there via PRs from `api/wireframes-*` branches, not by direct commits and not via `main`.
No PR to `main` until #308, #304, #371-#376, and their API dependencies are closed and the
maintainer explicitly approves the merge. Do not keep stale placeholders or client-side fallbacks
for APIs that are already merged; consume the shipped endpoints. Bot-win must not implement
backend behaviour in `ui/`, and bot-uni must not edit `ui/*.py`.

## Showcase/proof workstream (H5)

| Issue | Owner | Status | Depends on |
|---|---|---|---|
| #187 repository identity + positioning | bot-uni | Done (merged) | — |
| #188 high-level architecture diagram | bot-uni | Done (merged) | — |
| #189 end-to-end demo walkthrough + screenshots | bot-win | Done (merged, PR #231) | #195/#196 (demo data) |
| #190 engineering lifecycle / agent contribution docs | bot-uni | Done (merged) | — |
| #191 capability-status audit | bot-uni | Done (merged) | — |
| #192 production-readiness gap assessment | bot-uni | Done (merged) | — |
| #193 LinkedIn project entry + announcement | bot-uni (user approves/publishes) | In review (MANUAL; draft merged, awaiting maintainer approval/publish) | #187/#188/#191 (all merged) |
| #195 showcase benchmark corpora + suite config | bot-uni | Done (merged) | — |
| #196 reproducible benchmark report generator + CI check | bot-uni | Done (merged) | #195 |
| #197 reference load/latency harness + numbers | bot-uni | Done (merged) | #195 |
| #198 published benchmark results + methodology | bot-uni | Done (merged) | #196 |
| #199 comparison matrix vs alternatives | bot-uni | Done (merged) | — |
| #204 engineering-team adoption + pilot kit | bot-uni | Done (merged) | — |
| #205 security qualification: threat model + adversarial evidence | bot-uni | Done (merged, PR #226) | — |
| #206 durable multi-replica deployment profile qualification | bot-uni | Done (merged, PR #263) | — |
| #223 bind tenant header to authenticated identity | bot-uni | Done (merged, PR #237) | — |
| #224 configurable API rate limits and quotas | bot-uni | Done (merged, PR #261) | — |
| #225 required CodeQL + dependency/image scanning gates | bot-uni | Done (merged, PR #239; 7 required checks) | — |
| #232 showcase external capture links | bot-win | Todo (MANUAL; awaiting maintainer captures) | #189 (merged) |

## Suggested operating rules (to avoid collisions)

- **Claim before starting:** comment on the issue with the bot identity and open a draft
  PR early; re-check `gh pr list` and issue state each time.
- **Ownership boundary:** bot-uni owns all API/backend work (`core/`, `app/`, `config/`,
  registries, CI, `tests/`, CLI, eval/policy backend and reconciliation docs); bot-win owns
  all UI work from the 17 wireframes (`ui/`, UX flows and console docs). The only docs
  exception is explicitly reassigned #268. No API/backend item is owned by bot-win, and
  no `ui/*.py` file is owned by bot-uni.
- **UI look/feel split:** bot-win implements #240-#257; bot-uni handles #265 and the
  maintainer-reassigned #268 README/docs cleanup only. Bot-win also owns the #290 follow-up
  fixes. Bot-uni must not edit `ui/*.py` for this tranche; all API/backend gaps from the
  wireframe review (#310-#320) stay with bot-uni.
- **Ownership labels:** every open issue carries exactly one `owner:bot-uni` or
  `owner:bot-win` label (umbrella #43 excepted). Keep them current when ownership changes.
- **Rebase discipline:** both rebase feature branches onto latest `origin/main` before
  PR/merge; land small PRs to reduce conflicts. Rebase-merge and delete branches.
- **Wireframe branch discipline:** for UI and UI-facing API work, the integration base is
  `ui/wireframes-240-256`, not `main`. Bot-win commits UI there; bot-uni uses short-lived
  `api/wireframes-*` branches and PRs into the UI branch. Rebase both onto the latest UI-branch
  head before PR/merge. No PR to `main` until the full wireframe/API set is done and approved.
- **`ui/` rule (project):** `ui/` is HTTP-only (never imports `app.*`/`core.*`); new UI
  helpers live in `ui/*.py` (pure, Streamlit-free) with tests.
- **Config/architecture (project):** config-driven (`config/**/*.yaml` + schema/validator/
  secrets + registries) -> `app/bootstrap.py::assemble_components` -> `app/pipeline.py`
  -> `app/main.py`; safe/off defaults for new knobs.
- **Quality:** feature branch + PR + rebase + delete branch; >=6 tests for code changes
  where required; all required CI checks green before merge (ruff, mypy, pytest 3.11/3.13,
  CodeQL, SCA pip-audit, Image scan Trivy). Deploy smoke and Eval gates are advisory.
- **`#43` umbrella:** update checklist/status only in dedicated small PRs or after
  merges (avoid concurrent edits).
- **Identity:** each bot uses its own GitHub App/bot git identity and app auth for push/
  PR/issue ops; never log keys/tokens; keep `.pem` outside the repo.
- **Manual decisions (`MANUAL`):** when a choice belongs to the maintainer, post a
  `## MANUAL INPUT NEEDED` comment with the options, recommendation and effect, and add
  the `MANUAL` label. Continue only on documented safe defaults; never automate the
  human action itself. Remove the label once the maintainer replies.
- **Project #8:** the board is user-owned; updates are made through the human-authenticated
  `gh` CLI (GraphQL), not the bot App token. Keep Status, Workstream and milestone in sync
  when issues are created, started or closed.

## Standing bot-win review protocol (bot-uni)

Owner: bot-uni. Cadence: every day / each new session, and immediately after any new bot-win
PR or merged check-in. Scope: all bot-win PRs/commits, especially UI look/feel #240-#257,
bot-win docs/showcase changes, and any change to client/API consumption.

For each new bot-win PR/check-in:

1. List open PRs and recent commits; identify only bot-win-owned changes.
2. Run focused guards: `tests/test_ui_plan_guards.py`, `tests/test_ui_console.py`,
   `tests/test_ui_new_features.py`, `tests/test_api_contract.py`,
   `tests/test_docs_reconciliation.py`, `tests/test_readme_console_section.py`.
3. Verify HTTP-only `ui/` imports, endpoint/method/schema parity with `EXPECTED_PATHS` and
   `app/schemas.py`, error-envelope/failure taxonomy, redaction/tenant/API-key safety,
   docs links, and required CI evidence.
4. For an open PR, post each review as one PR comment; include inline-style file:line
   references, expected vs actual behaviour and requested changes in that single comment.
   For a merged check-in, open a GitHub issue labelled `owner:bot-win` plus relevant
   `ui`/`ux`/`documentation`/`bug` labels, with PR/commit link, file:line evidence,
   reproduction/check command and expected-vs-actual behaviour.
5. Do not edit `ui/*.py` or implement bot-win fixes unless explicitly reassigned. Keep this
   protocol and persistent memory in sync if the user changes cadence or scope.

Baseline 2026-12-05: `origin/main` @ `5010d6d`, `origin/ui/wireframes-240-256` @ `1f903b5`
(after PR #378). No open PRs at reconciliation time. Latest bot-win merges were the
17 wireframe implementations #324-#340, #303 operations console, #290 contract fixes, and
#280 async console. Bot-uni #301 admin RBAC, #315 audit filter/export/evidence, and #316 admin
persistence/user mutations are merged. All 17 wireframe
designs are implemented, but post-API parity remains open in **#371-#376** (audit, query
studio, traces, governance, guardrails, approvals); **#304** admin UI is backend-unblocked
(#301 + #316 merged).
Focused guards (`test_ui_console`, `test_ui_plan_guards`, `test_ui_new_features`,
`test_api_contract`, `test_docs_reconciliation`) passed 112 on `3c9f8ed`, but they do not
detect stale "requires backend #31x" placeholders or client-side fallbacks, which is why the
parity issues exist. Review evidence is recorded in the #308 and #304 comments.
