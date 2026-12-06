# Enterprise Roadmap — From Reference Blueprint to Production AI Platform

> **Status: tracked and partially delivered (reconciled 2026-11-13).** This north star is
> tracked by umbrella issue **#43** and the GitHub Project board. H0/H1, Workstream G,
> Workstream H (ingestion #115-#117), operational DR (#118-#120), workstream M UX
> polish (#130-#136, #145), UX8 persistence/deep links (#151), UX9 background jobs (#152),
> UX10 Dataset Studio (#153), UX11 cross-object evidence (#154), UX12 command
> palette/WCAG 2.2 AA (#155), UX13 responsive layout/density/themes (#156), policy-as-code
> (#121-#123), eval expansion/CI gates (#124-#126), golden path templates
> (#127), the `genai init` scaffolding CLI (#128) and the onboarding guide
> (#129) are landed — Workstream L is complete. The remaining work is the UX tranche (#157-#158), the H5 showcase
> closeout (#189 demo on bot-win; #193 LinkedIn package merged, awaiting approval/publish)
> and qualification (#206 durable profile); the H5 harness (#195-#199), the adoption kit
> (#204) and the security qualification package (#205) are landed, and the
> repository identity/diagram/lifecycle/capability/readiness docs (#187-#192) have landed.
> Capability-by-capability status with code/test evidence:
> [capability-status.md](capability-status.md). It maps the current reference blueprint to what
> an enterprise actually needs to run GenAI in production.

---

## 1. Where we are today (honest self-assessment)

This branch grew in three deliberate phases (`git log`):

| Phase | What landed | Commits |
|---|---|---|
| **Foundations** | Pluggable vendor registry, `ScoredDocument`, reranking, FAISS, token budgets, observability, CI (ruff/mypy/pytest + coverage gate) | `e32e433` → `b0e091b` |
| **Phase 2 — config-driven completion** | Every component resolved from config via registries; every declared flag honored (reranking/governance/evaluation/token-budget/similarity-metric/chunking); OpenAI + real cost from tokens; fail-fast embedder; split governance/observability configs | `1158333` → `908b432` (issues #1, #5–#19, #34) |
| **Phase 3 — API, UX, extensions** | App factory + lifespan + error envelope; introspection/evaluate/experiments/rebuild/governance/traces/metrics/batch endpoints; Streamlit console (HTTP-only); query expansion, KG + hybrid retrieval, cache, batching, audit log, RBAC, ground-truth scoring, benchmark runner, examples | `431fa3b` → `c5724e2` (issues #21–#42) |

**What we have now (genuinely strong):**

- A **config-driven composition root**: swapping model/embedder/retriever/reranker/evaluator/
  expander is a YAML change; `app/main.py` imports only interfaces/registries.
- **Vendor neutrality** behind stable contracts (`core/interfaces/*`) with registries
  (`core/registry/*`) and 15+ concrete providers.
- **Evaluation-first** design: semantic, LLM-judge, ground-truth scoring, benchmark runner,
  true IR metrics (`context_precision_at_ids`, `context_recall_at_ids`).
- **Governance/economics**: token budget modes, per-model pricing, cost governor, spend
  windows, retrieval policy.
- **Observability**: structured per-request traces, failure taxonomy (20 classes), redaction,
  audit log, `/v1/metrics`.
- **Safety**: input/doc redaction (#72), query-length bound (#73), and a pluggable
  input/output guardrail framework (#52).
- **API + a proof-of-contract UI**: 40 endpoints, OpenAPI, error envelope, RBAC, and a
  Streamlit console that talks *only* HTTP.
- **Engineering hygiene**: 1,400+ tests, coverage gate ≥78%, green CI on 3.11/3.13,
  runnable examples and reproducible benchmarks.

**What we do *not* yet have (the enterprise gap):** everything below is about the distance
between "credible reference blueprint" and "a platform an enterprise can run, govern, and
trust at scale." The reference intentionally stopped short of these (see architecture §1.1);
this roadmap is the bridge.

---

## 2. The pain points we are solving (grounded in the field)

Across AWS's Generative AI Lifecycle Operational Excellence (GLOE) framework, the InfoQ
*Platform Engineering Playbook for Production LLMs*, Futurum's 2026 platform-engineering
study, and the pilot-to-production failure analyses, the same failure pattern recurs. It is
**never the model** — it is the operational scaffolding:

1. **Demo-to-production gap.** PoCs run on clean data and manual steps; production hits
   scaling, security, and real-world data variability.
2. **No behavioral observability.** Latency/error dashboards look healthy while output quality
   silently drifts. Traditional APM cannot see hallucination rate, prompt drift, grounding
   failures, or tool-call patterns.
3. **Unbounded / unattributable cost.** Without per-team, per-app, per-use-case token
   attribution, the monthly bill is one opaque line item.
4. **Missing evaluation & regression gates.** Subjective demo judgment; no automated,
   objective, continuous evaluation; no golden sets; no prompt-version regression detection.
5. **Absent governance & guardrails.** No prompt-injection/jailbreak defense, no PII/DLP at the
   edge, no policy-as-code, weak audit trails.
6. **Permission-unaware retrieval.** Vector search leaks documents a user should not see.
7. **Fragmented, duplicated stacks ("Shadow AI").** Every team rebuilds the same scaffolding;
   model APIs are procured outside IT controls.
8. **No clear ROI story** connecting AI quality to business and operational metrics.
9. **New threat landscape**: prompt injection, jailbreaking, data poisoning.
10. **Deterministic vs stochastic engineering mismatch**: existing CI/CD, rollback, and
    change-management disciplines don't cover prompts, models, and retrieval configs.

**The differentiator we already own:** most "enterprise GenAI platforms" (Bedrock, Vertex AI,
Azure AI Foundry, Databricks, LangSmith/LangFuse, W&B Weave, Galileo, Arize, TruLens, RAGAS
Cloud, Vectara, Glean) are **opinionated, cloud-bound, or single-concern** (either tracing-only,
eval-only, or gateway-only). They tend to fail enterprises on **vendor lock-in**, **bring-your-
own-model/vector-store neutrality**, **policy portability**, and **the ability to run entirely
inside the enterprise boundary**. Our blueprint's config-driven vendor neutrality is exactly the
counter-position — but it needs the surrounding platform maturity to be taken seriously.

---

## 3. North star

> **A vendor-neutral, self-hostable AI control plane**: any team can onboard a RAG/agent
> workload, get evaluation + guardrails + cost attribution + full traces by default, swap any
> vendor by config, and prove to risk/compliance that every answer is governed — without
> leaving the enterprise boundary and without rebuilding scaffolding.

Guiding principles (extend the existing ones):

- **Neutral by construction** — no single cloud/model/vector store is privileged.
- **GitOps + policy-as-code** — prompts, models, retrieval, and guardrails are versioned
  artifacts; governance is declarative, not a separate function.
- **Observability is a product, not a log** — traces/metrics/evals feed the UI and the gates.
- **Config-driven, still** — every new capability lands behind an interface + registry + flag.
- **Attribution from request one** — team/app/use-case/cost must exist on the *first* call.

---

## 4. Capability roadmap (broad level)

Organized as **workstreams**. Each is independent enough to parallelize; sequencing is in §7.
Issues are tracked in GitHub; see [capability-status.md](capability-status.md) for what is landed versus planned.

### Workstream A — Multi-tenancy, identity & attribution

*Pain: Shadow AI, unattributed cost, fragmented governance, permission-unaware retrieval.*

- **A1. Tenant/workspace model** — first-class `tenant`/`workspace`/`app` on every request;
  namespace config, cache, audit, spend, and vector indexes per tenant.
  *Landed (#48):* `config/tenants.yaml` + `TenantResolver`, tenant-scoped cache/audit/
  trace/spend/experiment attribution, budget caps and top_k/overlay policy; default-off.
- **A2. Real identity** — replace the API-key stub with **OIDC/OAuth2 (JWT)**, SAML for SSO,
  SCIM for provisioning; map IdP groups → RBAC roles; service accounts + scoped API keys.
  *Landed (#49):* `config/identity.yaml` + `JwtVerifier`/`IdentityResolver`, group→role
  mapping, SCIM 2.0 users/groups feeding roles, service-account keys; SAML via OIDC bridge.
  *Landed (#299/#300):* multi-provider `config/auth_providers.yaml` registry plus
  opt-in per-tenant API keys with HMAC digests, rotation/revocation and tenant binding.
- **A3. Attribution pipeline** — propagate `tenant/app/user/cost-center` via request context
  into every trace, audit event, and metric from call one (the InfoQ "team dimension" rule).
  *Landed (#50):* `config/attribution.yaml` + `AttributionContext` (sanitised, bounded
  dimensions), request-scoped context variable, attribution on traces/cost records/resilience
  blocks/audit events, `genai_attributed_*` Prometheus counters and `GET /v1/attribution`
  reports; per-user/cost-center dimensions opt-in (privacy-preserving default).
- **A4. Permission-aware retrieval (document-level ACL)** — carry caller identity into
  retrieval; filter chunks by ACL at query time; per-tenant index isolation; leak tests.
  *Landed (#51):* `config/acl.yaml` + `core/services/acl.py` (`AccessContext`,
  `AclSettings`, `AclRecord`, `filter_documents`); tenant/group/user/role metadata
  normalized across vector, hybrid and KG loaders; over-fetch then filter before
  reranking/prompting (including query- and KG-expansion paths), open-ACL default,
  opt-in `deny` policy and role bypass, identity-scoped response cache and
  `access_control` trace/result fields; leak tests across backends and the HTTP wiring.

### Workstream B — Safety, security & governance guardrails

*Pain: prompt injection, jailbreak, PII/DLP, compliance, red teaming.*

> **Audit note (2026-10-21):** tracing the end-to-end `RAGPipeline.run` path showed that today
> **only observability output is redacted** — the query and retrieved docs reach the model
> provider and the client **raw**. This is a real egress gap. It is tracked as **#72 (input-side
> redaction, H0)** and the surrounding gaps as umbrella **#73** (injection, PII/DLP, framework,
> query-length bounds). #72 is implemented first as the lowest-risk slice; the rest plug into B1-B3.
>
> **Progress (2026-10-22):** the guardrail stack is complete and shipped **disabled by default**:
> #72 input/doc redaction, the **#52** framework + registry (B1), **#53** injection/jailbreak
> defense (B2), **#54** PII/DLP (B3), **#86** `GET /v1/guardrails` introspection, **#87** hit-rate
> metrics (Prometheus + `/v1/metrics` + Grafana) and **#88** adoptable `standard`/`strict` profiles.
> Adopting a policy is now a single edit: `enabled: true` in `config/guardrails.yaml`.

- **B1. Guardrail framework** — pluggable pre/post stages behind a new `BaseGuardrail`
  interface + registry: input classifier, output classifier, schema/format validation.
  **Landed (#52, PR #79):** `core/interfaces/guardrail.py` + `core/registry/guardrail_registry.py`
  + `config/guardrails.yaml` (default off); ordered input/output chains; block → governed failure,
  redact rewrites text. **Profiles (#88):** `profile: standard|strict` presets declared in config;
  a non-empty explicit `input`/`output` replaces that edge's preset chain.
- **B2. Prompt-injection & jailbreak defense** — input sanitization + injection heuristics +
  optional classifier model; adversarial test suite (red teaming in CI).
  **Landed (#53, PR #84):** `core/implementations/injection_guardrail.py` (`injection` provider);
  blocks direct injection, neutralizes indirect injection in untrusted retrieved docs; red-team
  corpus in `tests/test_injection_defense.py`.
- **B3. Data privacy / DLP** — PII detection & redaction at ingress/egress (extend the existing
  `SensitiveDataRedactor` from regex to NER-based detection); configurable per-tenant policy.
  **#72 (input/doc redaction before prompt construction) was the first slice.**
  **Landed (#54):** `pii` guardrail provider (`core/implementations/pii_guardrail.py`) with regex
  detection (email/phone/Luhn-validated card/national id/IP), optional NER, redact-vs-block and
  class/count-only reporting; the `pii:` block of `config/observability.yaml` scrubs traces, logs
  and the model-facing query; audit records classes/counts, never values.
  **#86** (`GET /v1/guardrails`), **#87** (hit-rate metrics) and **#88** (standard/strict
  profiles) are landed. Per-tenant PII policy and optional NER model provisioning remain
  partial (see [capability-status.md](capability-status.md)).
- **B4. Policy-as-code engine** — declarative policies that gate ingress, retrieval,
  generation, and egress; versioned and testable.
  **Landed (#121-#123):** CEL policy bundles (`config/policies/`), policy registry/engine and
  the approvals contract. Automatic in-pipeline blocking of a `require_approval` decision
  remains **partial** (tracked under #43).
- **B5. Audit & compliance exports** — immutable (append-only/WORM) audit trail, retention
  policies, SOC2/EU-AI-Act/GDPR evidence packs, data-residency controls.
  **Landed (#55, PR #102):** hash-chained `ImmutableAuditStore` (`sequence`/`prev_hash`),
  retention with export-before-purge, evidence packs, optional regional routing, and
  `/v1/audit/{verify,evidence,export,purge}`.
- **B6. Human-in-the-loop (HITL) review** — queue + UI for flagging/escalating low-confidence
  or high-risk answers; approval workflow before release.
  **Landed (#123 backend, #163/#164 console):** approval queue API with filtering/sort/
  tenant scoping and the review console; runtime auto-gating of policy decisions remains
  **partial** (see B4).

### Workstream C — Observability & evaluation as a product

*Pain: no behavioral observability, silent drift, no regression gates, no ROI link.*

- **C1. OpenTelemetry-native tracing** — emit spans/metrics/logs via OTLP so traces land in
  Jaeger/Tempo/Grafana/Datadog; keep the in-process trace as the source record.
  *Landed (#47).*
- **C2. Prometheus + Grafana stack** — `/metrics` Prometheus exposition, a **Grafana
  dashboard pack** (latency p50/p95/p99, cost, failure taxonomy, cache hit rate, guardrail
  blocks) and **alert rules**; optional `docker-compose` profile for the stack.
  *Landed (#44).*
- **C3. Behavioral quality metrics** — hallucination rate (schema + grounding failures),
  **prompt/model drift** across versions, groundedness, answer-relevance distributions,
  tool-call patterns; sampled offline evaluation of production traffic vs a golden set.
  *Partial:* eval trends/alerts exist; production-traffic sampling and drift/hallucination
  scoring do not (candidate follow-up under #43).
- **C4. Continuous evaluation & regression gates** — scheduled eval runs against golden
  sets/benchmarks; **CI gate**: a prompt/model/config change that regresses a metric beyond a
  threshold fails the pipeline; leaderboards per use case.
  *Landed (#124-#126)* (advisory CI job).
- **C5. Prompt/model lifecycle & experiment registry (MLflow-style)** — version, diff, and
  roll back prompts, generation configs, and model routing; tie every eval/trace to a version;
  **GitOps** for AI assets.
  *Partial:* GitOps for config/policies and benchmark provenance exist; prompt/model
  versioning and rollback are not implemented (candidate follow-up under #43).
- **C6. FinOps & ROI** — token/cost showback & chargeback per tenant/app/use-case; budget
  alerts; unit economics per accepted answer; a business-impact view in the UI.
  *Partial:* per-request cost, spend windows and attributed counters exist; chargeback/ROI
  reporting does not (candidate follow-up under #43).

### Workstream D — Serving, scale & reliability

*Pain: latency blow-ups, throttling, throughput, resilience.*

- **D1. Provider resilience** — retries with backoff + jitter, circuit breakers, **multi-provider
  failover/routing** (cost/latency/capability-aware), rate-limit handling.
  *Landed (#45), default off.* Cost/latency-aware routing beyond an ordered fallback chain
  remains **partial**.
- **D2. Semantic + exact caching tiers** — extend the exact-match `ResponseCache` with
  embedding/prefix-semantic caching and per-tenant cache namespaces; KV/prompt-cache affinity.
  *Partial:* exact-match cache with per-tenant namespace is landed (#26) and process-local;
  semantic/prefix caching is planned (candidate follow-up under #43).
- **D3. Async & streaming** — async pipeline path, token **streaming** (SSE/WebSocket) end to
  end including the UI; backpressure and queueing.
  *Tracked (#279/#280, accepted defaults):* keep `POST /v1/query` and `/v1/query:batch`
  synchronous; add async operation submit/poll/list endpoints with instant `request_id`,
  owner=`principal.subject` else tenant-scoped `X-Client-Session` fallback, coarse
  `queued|running|completed|failed|cancelled` + timestamps (+ stage), bounded in-memory
  + honor `BaseStore` when configured, in-progress + recent-completed window, and
  unified listing including experiments. Backend #279 landed in PR #289 via
  `core/services/operation_jobs.py`, `app/operations_api.py` and `app/main.py`;
  `POST /v1/operations/query`, `GET /v1/operations/{id}` and `GET /v1/operations`
  are contract-tested. Console #280 remains bot-win. Token streaming/SSE/WebSocket
  remains planned.
- **D4. Real vector scale** — production vector backends (pgvector, Qdrant, Milvus, Weaviate,
  Pinecone) behind the existing `BaseRetriever`; index lifecycle (build/refresh/reindex),
  hybrid at scale, metadata filtering.
  *Partial:* FAISS/in-process retrieval is tested; production vector backends are planned
  (candidate follow-up under #43).
- **D5. Ingestion pipeline** — real document ingestion → parsing → chunking → embedding →
  indexing, with incremental/CDC sync, connectors (S3/SharePoint/Confluence/DB), and lineage.
  *Landed (#115-#117):* ingestion service + S3/GCS/Azure Blob/Confluence/SharePoint connectors;
  incremental/CDC sync remains **partial**.
- **D6. Deployment & ops maturity** — hardened container (non-root, `pip install .`), Helm
  chart, Kubernetes deployment + HPA/KEDA autoscaling, health/readiness/liveness, graceful
  shutdown, blue-green/canary rollouts, rollback incl. model/prompt versions.
  *Landed (#65-#71):* hardened image + Compose, Helm/Kustomize/GitOps, HA/autoscale,
  progressive delivery; model/prompt version rollback is **partial** (see C5).

### Workstream E — Platform engineering

*Pain: fragmented stacks, reproducibility, change management.*

- **E1. Plugin/extension SDK** — a stable, documented way for teams to add providers,
  guardrails, evaluators, and connectors without forking core (formalize the registry `register`).
  *Partial:* registries expose `register` and are documented; a versioned SDK contract with
  compatibility guarantees is not yet published.
- **E2. Config schema & validation** — JSON Schema/Pydantic for every `config/*.yaml`; typed
  settings, `config validate` command, migration/versioning, env/secret interpolation.
- **E3. Secrets management** — Vault / cloud secret managers / K8s secrets; no secrets in YAML;
  rotation.
  *Partial:* `${VAR}`/`env:VAR` interpolation, startup validation and Kubernetes secret wiring
  are landed (#46, G2); Vault/cloud secret-manager integration and rotation are not.
- **E4. State & persistence** — move run/trace/experiment/audit stores from in-memory to a
  pluggable persistence layer (Postgres) so they survive restarts and scale horizontally.
  **Landed (#56, PR #104):** `BaseStore` with `memory` (default), `sqlite` and `postgres`
  backends selected by `config/persistence.yaml`; in-memory remains the default.
- **E5. GitOps delivery** — IaC (Terraform/Helm) + ArgoCD/Flux reconciliation for config,
  prompts, and policies; environment promotion (dev→staging→prod).
- **E6. Multi-region/residency & DR** — data-residency routing, backup/restore, disaster
  recovery, HA topology.

### Workstream F — UI/UX: the enterprise console

*Pain: operators/analysts are forced into YAML and CLI; no visual way to reason about quality,
cost, and behavior; no drag-and-drop composition; no topology visibility.*

The current Streamlit console proves the API contract but is deliberately read-mostly and
single-user. The enterprise console is a **product surface** with distinct jobs for distinct
personas. Two-track plan: **evolve Streamlit first** (fast, Python-only) then **graduate to a
React/Next.js product frontend** (reusing the same OpenAPI), justified once multi-user RBAC and
real-time visualization become must-haves.

**F0. Personas → screens (target information architecture)**

| Persona | Job | Screens |
|---|---|---|
| Platform admin | Onboard teams, set budgets/policies, manage models/retrievers | Admin, Tenancy, Policy, Model Registry, Providers |
| AI/RAG engineer | Build & tune pipelines, compare variants, debug | **Pipeline Composer (drag-and-drop)**, Query Studio, Playground, Experiments, Traces |
| Evaluator/analyst | Measure, benchmark, detect regressions, prove ROI | Evaluation, Benchmarks, Leaderboards, Quality, ROI/FinOps |
| Risk/compliance | Prove governance, review incidents, export evidence | Governance, Guardrails, Audit, HITL Review, Compliance Reports |
| Ops/SRE | Health, latency, cost, incidents | Overview, Dashboards (embedded), Incidents, Alerts |

**F1. Drag-and-drop pipeline composer** — visual canvas where a user assembles a pipeline from
palette nodes (Embedder → Retriever → Reranker → Guardrails → Prompt Builder → LLM → Evaluators
→ Governance) and **exports the equivalent per-tenant YAML** (`pipeline:rebuild`/`config`
endpoints already exist). Node settings surface the real config schema (E2). Validation runs
live (dimension/context mismatches fail fast). Versioned, diffable, promotable via GitOps (E5).

**F2. Dynamic graph visualizations**
- **Retrieval provenance graph** — a D3/Cytoscape query→reranked-docs→answer graph with edge
  weights = scores; click a node to inspect the chunk and its source.
- **Knowledge-graph explorer** — visualize entity/triple neighborhoods (builds on #24).
- **Pipeline topology graph** — live node graph annotated with per-stage latency, cost, failure
  tags, and health; the *operational* twin of the composer.
- **Eval/drift time series** — quality metrics per prompt/model version with regression markers.
- **Cost/attribution sunburst** — tenant → app → use-case → model cost breakdown.
- **Trace waterfall** — span timeline (OTel) with drill-down (C1).

**F3. Experiment & comparison UX** — side-by-side A/B of models/chunking/top_k/rerankers with
metric deltas, statistical notes, and "promote winner" → config change; leaderboards.

**F4. Governance & guardrail console** — policy editor (policy-as-code with validation), 
guardrail hit-rate dashboards, **HITL review queue**, audit search, and one-click compliance
evidence export.

**F5. Multi-tenant admin & RBAC UI** — tenant/team/user management (fed by OIDC, A2), budget
assignment, quota views, per-tenant config editing (write path — the current UI is read-only by
design; this is the deliberate upgrade, gated by approval/GitOps).
**Landed (#57, PR #106):** `GET /v1/admin/tenants`, `POST /v1/admin/tenants/{tenant_id}` and
`GET /v1/admin/users`, `GET/PATCH /v1/admin/users/{user_id}` plus the capability-gated console **Admin** screen (tenant policy view/
update and identity directory).

**F6. Real-time & collaboration** — live streaming answers, shared saved queries/dashboards,
comments on traces, notifications/alerts.

**F7. Design & accessibility** — enterprise design system, WCAG 2.2 AA, keyboard-first
composer, light/dark, i18n; embeddable widgets (dashboards in the customer's own portal).

**Shipped-console review:** the current Streamlit console's look & feel and an incremental
enterprise-polish plan (P0 shell/design-system → P1 key workflows → P2 parity → P3 polish) are
captured in [`ui-enterprise-look-and-feel-plan.md`](ui-enterprise-look-and-feel-plan.md).

### Workstream G — Deployment & delivery

*Pain: an enterprise cannot answer "how do we run this next to production RAG/agentic workloads?" — the container is naive, and deployment modes/processes/tools are undocumented.*

A blueprint is only adoptable if it is **deployable**. This workstream makes the platform genuinely
runnable beside production, **cloud-agnostic first** (Kubernetes/Helm primary, Docker Compose
supported), with cloud-specific IaC as a long-term goal. Agentic workflows are **bring-your-own**:
we ship the *seams* (worker/queue topology, checkpointing, per-tool egress) rather than an agent
framework (§8 non-goal).

- **G0. Hardened container + single-node reference** *Landed (#65).* — multi-stage, non-root,
  healthchecked image built from the real dependency files; `.dockerignore`; a backward-compatible
  **config-path env seam**; a genuine Docker Compose single-node reference (config mounts, volumes,
  limits, probes). **Artifacts:** [`deployment/Dockerfile`](../deployment/Dockerfile),
  [`deployment/docker-compose.yml`](../deployment/docker-compose.yml), [`.env.example`](../.env.example).
- **G1. Deployment playbook (`docs/deployment.md`)** — deployment **modes** (local, Compose,
  Kubernetes, air-gapped/on-prem, managed-cloud/BYO-model, embedded/sidecar), **processes**
  (config/prompt/model promotion, versioning, migration, rollback, blue-green/canary, backup/restore),
  **tools** (Helm/Kustomize, ArgoCD/Flux, KEDA/HPA, Secrets/External Secrets), and agentic/RAG
  topology seams. **Landed (#66):** [`docs/deployment.md`](deployment.md), linked from the README and
  the architecture doc.
- **G2. Reference delivery artifacts** *Landed (#67).* — a lean **Helm chart** + Kustomize overlays, a GitOps
  example, and a CI build+`/health` smoke test so "deployable" is verified, not asserted.
  **Landed (#67):** [`deployment/helm/genai-platform/`](../deployment/helm/genai-platform/),
  [`deployment/kustomize/`](../deployment/kustomize/), the Argo CD example in
  [`deployment/gitops/`](../deployment/gitops/), and the **Deploy smoke** CI job (chart render +
  image build + `/health`/`/ready`).
- **G3. Multi-replica / HA + autoscaling** *Landed (#68).* — replication with shared state (E4
  persistence, #56), HPA and KEDA templates. **Artifacts:**
  [`hpa.yaml`](../deployment/helm/genai-platform/templates/hpa.yaml),
  [`keda-scaledobject.yaml`](../deployment/helm/genai-platform/templates/keda-scaledobject.yaml),
  [`tests/test_deployment_ha.py`](../tests/test_deployment_ha.py).
- **G4. Progressive delivery** *Landed (#69).* — Argo Rollouts canary/blue-green, versioned
  config/prompt/model rollback, upgrade migrations, runbooks. **Artifacts:**
  [`rollout.yaml`](../deployment/helm/genai-platform/templates/rollout.yaml),
  [`canary-service.yaml`](../deployment/helm/genai-platform/templates/canary-service.yaml),
  [`tests/test_deployment_progressive_delivery.py`](../tests/test_deployment_progressive_delivery.py).
- **G5. GitOps at scale** *Landed (#70).* — ArgoCD app-of-apps, Flux reconciliation, environment
  promotion pipeline, Terraform IaC, and policy bundles. **Artifacts:**
  [`deployment/gitops/`](../deployment/gitops/), [`deployment/terraform/`](../deployment/terraform/),
  [`config/policies/`](../config/policies/), [`tests/test_gitops_scale.py`](../tests/test_gitops_scale.py).
- **G6. Multi-region / residency / DR + cloud-specific IaC** *Landed (#71).* — residency routing and
  DR config/runbook, AWS/Azure/GCP Terraform modules, and a multi-region environment. **Artifacts:**
  [`config/residency.yaml`](../config/residency.yaml), [`config/dr.yaml`](../config/dr.yaml),
  [`docs/dr-runbook.md`](dr-runbook.md), [`tests/test_multi_region_dr.py`](../tests/test_multi_region_dr.py).
  *Operational DR execution (cross-region persistence, automated backup/restore verification, chaos
  drills) is tracked separately as Workstream I (#118-#120).*



## 5. How this maps onto the existing architecture (minimal blast radius)

The good news: **the blueprint's separation of concerns is exactly right for this.** Each new
capability slots in behind an existing pattern:

- Guardrails → `core/interfaces/guardrail.py` + `core/registry/guardrail_registry.py`
  (mirrors reranker/evaluator). **Implemented (#52).**
- Identity/tenancy → middleware + `AccessController` extension (already request-scoped).
- OTel/Prometheus → a new `core/services/telemetry.py` alongside
  `PipelineObservabilityTracker`; nothing in the pipeline changes.
- Persistence → swap the in-memory stores (`RunHistory`, experiment store, `AuditLogger`) behind
  a `BaseStore` interface.
- Vector scale → new `BaseRetriever` providers (already the extension recipe, architecture §15).
- UI composer → consumes existing `/v1/config`, `/v1/pipeline:rebuild`, `/v1/*introspection`;
  exports YAML, never imports `core.*` (the standing HTTP-only rule).
- Deployment → packaging/docs/chart are **additive** under `deployment/` + `docs/`; the only code
  change is a small, backward-compatible config-path env seam in the composition root.

This is the payoff of the config-driven investment: **the roadmap is additive, not a rewrite.**

---

## 6. What "enterprise-grade" means as acceptance criteria

A capability is only "done" when it is:

1. **Pluggable** — behind an interface + registry + config flag (default-safe).
2. **Attributable** — carries tenant/app/user/cost context.
3. **Observable** — emits traces + metrics; surfaces in the UI.
4. **Governed** — enforceable, auditable, policy-controllable.
5. **Tested** — unit + integration/e2e with real components; contract tests; ≥ coverage gate.
6. **Documented** — architecture + config mapping + README + example.
7. **Deployable** — produces a hardened container + Helm chart (or Compose) with health/readiness
   probes and a rollback path; `docs/deployment.md` covers the deployment mode; CI builds the image
   and verifies `/health`. (Not just "it runs on my machine.")

---

## 7. Suggested sequencing (broad level)

| Horizon | Theme | Workstreams | Outcome |
|---|---|---|---|
| **H0 — Now (0–1 mo)** | Finish the foundation & make it operable | C2 (Prometheus/Grafana + dashboard pack), D1 (resilience/failover), E2 (config schema/validation), E3 (secrets), C1 (OTel), **G0 (hardened container + Compose), G1 (deployment playbook — landed #66), B3-slice #72 (input/doc redaction before prompt)** | The platform is observable, hardened, **deployable**, and no longer leaks raw secrets in the query/doc path; ops can adopt it. |
| **H1 (1–3 mo)** | Multi-tenant & governed | **A1 (tenant model — landed #48)**, **A2 (OIDC + SCIM — landed #49)**, **A3 (attribution - landed #50)**, **A4 (permission-aware retrieval - landed #51)**, B1–B3, **B5 (landed #55)**, E1, **E4 (landed #56)**, **F5 (landed #57)**, **G2 (Helm + Kustomize + GitOps example + CI deploy smoke, landed #67)** — *B1-B3 (#52/#53/#54) landed* | Teams can onboard safely; access and cost are attributable; guardrails + audit are real; it installs on Kubernetes. |
| **H2 (3–6 mo)** | The product surface | C3–C6, D2–D5, F1–F4 (composer, graphs, experiments, governance console), **G3 (HA/autoscale - landed #68), G4 (progressive delivery - landed #69)** | This becomes a *platform teams want to use*: visual, measurable, ROI-provable, safely rollout-able. |
| **H3 (6–12 mo)** | Enterprise scale & compliance | B4, B6, D6, E5, E6, F6, F7, **G5 (GitOps at scale - landed #70), G6 (multi-region/DR + cloud IaC - landed #71), #224 (API rate limits/quota control landed)** | Runs at scale, in-region, GitOps-managed, compliance-evidenced, multi-team. |
| **H4 (hardening & UX)** | Post-G6 hardening + console UX | H (#115-#117), I (#118-#120), J (#121-#123), K (#124-#126), L (#127-#129), M (#130-#136, #145, #151-#158) — landed | Connectors, DR operations, policy-as-code, eval CI gates, golden paths and Workstream M UX tranche landed. |
| **H5 (proof & qualification)** | Make the shipped work legible and qualified | #187-#192 landed (identity, diagram, lifecycle, capability status, readiness assessment); #193 LinkedIn draft merged, awaiting maintainer approval/publish; #189 demo (bot-win); #195-#199 harness landed; **#204 adoption/pilot kit landed**; **#205 security qualification landed** (threat model, abuse-case matrix, findings, scanning posture); **#225 required CodeQL + SCA/image gates landed**; **#206 durable multi-replica profile qualified (bounded two-process single-host)** | Evidence, comparison and reproducibility assets; independent assessment, Postgres runtime evidence and HA/DR qualification still open. |

**Dependency notes:** A (identity) unblocks B/C attribution and F5; E2 unblocks F1 (schema-driven
composer); C1 unblocks the trace-waterfall graph (F2); E4 should precede C5/C6 production use **and
G3 (multi-replica) — do not scale out before persistence lands**. G0/G1 are prerequisites for every
later deployment item.

---

## 8. Explicit non-goals (keep the blueprint honest)

- Not a managed SaaS or a model marketplace.
- Not a general-purpose agent framework (though agent observability hooks fit C/D).
- Not a fine-tuning/training platform.
- Not a proprietary cloud lock-in play — self-hostable and BYO-everything stay first-class.

---

## 9. Open questions for the next review

1. **Frontend graduation**: when do we move Streamlit → React/Next.js (F-track)? Trigger =
   multi-user RBAC + real-time graphs become must-haves.
2. **Persistence default**: Postgres as the first-class store, or keep pluggable with SQLite for
   dev? (Leaning: `BaseStore` interface, Postgres reference impl.)
3. **Policy engine**: OPA/Rego (industry standard, external) vs an embedded Python rule DSL
   (simpler, no sidecar)? 
4. **First real vector backend** to feature: pgvector (lowest ops cost) vs Qdrant/Milvus?
5. **Prometheus vs OTel-only**: expose both, or OTel collector as the single exporter?
6. Which workstream is the **next concrete PR** after approval? (Recommendation: **H0 / C2 +
   D1**, since they extend existing services and deliver immediate ops value.)

---

## 10. Relationship to existing docs

- `docs/architecture.md` — current architecture + Phase 1–3 history (#5–#42).
- `docs/ux-and-api.md` — API-first rule + Streamlit v1 plan (this doc's F-track is its P4/P5).
- `Daywise-4hourly-execution-plan.csv` — the original 30-day build plan (fully landed).
- This document — the **post-blueprint** enterprise bridge.

## 11. How this roadmap is tracked

- Umbrella issue: **#43** (`[Roadmap] Enterprise platform bridge`).
- Deployment is a first-class workstream: umbrella **#64** (`[Roadmap] Workstream G - Deployment & delivery`).
- Security audit follow-ups: **#72** (input-side redaction, H0) + umbrella **#73** (guardrail gaps
  across the RAG invocation flow) — #72, the query-length bound, the **#52** `BaseGuardrail`
  framework, **#53** (injection) and **#54** (PII/DLP) are landed. Guardrail completeness
  follow-ups **#86** (`GET /v1/guardrails`), **#87** (hit-rate metrics) and **#88**
  (standard/strict profiles) are landed too.
- Reconciliation & console-coverage follow-ups: **#81** (reconcile `docs/**` with the shipped
  surface) and **#82** (surface audit/RBAC/guardrails/resilience/OTel/cache + `/metrics` in the
  Streamlit console) are **landed**. Current reconciliation is tracked by **#191**
  (capability status - see [capability-status.md](capability-status.md)) and **#192**
  (production-readiness gap assessment).
- Horizons are GitHub **milestones**: `H0 - Observability & hardening`,
  `H1 - Multi-tenant & governed`, `H2 - Product surface`,
  `H3 - Enterprise scale & compliance`, `H4 - Post-G6 hardening & UX`.
- H0, H1, H2 and Workstream G are **complete**. Workstream H ingestion (#115-#117),
  operational DR (#118-#120), workstream M UX polish (#130-#136, #145), UX8
  persistence/deep links (#151), UX9 background jobs (#152), UX10 Dataset Studio (#153),
  UX11 cross-object evidence (#154), UX12 command palette/WCAG 2.2 AA (#155),
  UX13 responsive layout/density/themes (#156),
  policy-as-code J (#121-#123), eval expansion/CI gates
  K (#124-#126), golden path templates L (#127, `deployment/templates/`) and the
  `genai init` CLI (#128, `app/cli.py`) and the onboarding guide (#129,
  `docs/onboarding.md`) are **landed**; Workstream L is complete. On H5 the harness
  (#195-#199) and the repository identity/diagram/lifecycle docs (#187/#188/#190) are
  **landed**, as are the capability status matrix (#191) and production-readiness
  assessment (#192). The active bridge is the H5 showcase closeout (#189 demo on bot-win;
  #193 LinkedIn package drafted under `docs/showcase/`, awaiting maintainer approval and
   publish); the bounded durable multi-replica profile (#206), adoption and pilot kit (#204),

  security qualification package (#205, under `docs/security/`) and required supply-chain
   gates (#225: CodeQL, pip-audit, Trivy) and API abuse protection (#224: process-local rate limits + in-flight cap) are landed. UX items #157 (role journeys + safe demo mode) and #158 (collaboration/feedback) shipped 2026-11-15/2026-11-16.

- The Project v2 board (**#8**) carries a **Workstream** field; options A-M plus
  Cross-cutting are configured and every open issue is assigned.
- Contribution workflow (branching, PR checklist, release tags) is in
  [`CONTRIBUTING.md`](../CONTRIBUTING.md).
- **Addendum (fact-check):** [enterprise-roadmap-gaps-addendum.md](enterprise-roadmap-gaps-addendum.md) + [analysis/fact_check_usability_value_for_enterprise_architects.pdf](analysis/fact_check_usability_value_for_enterprise_architects.pdf) define the H4 workstreams H–L (#115–#129) for connectors/ingestion, multi-region/DR operations, policy-as-code, eval expansion/CI gates, and onboarding/golden paths. **UX addendum:** [analysis/ux_roadmap_fact_check.pdf](analysis/ux_roadmap_fact_check.pdf) / [analysis/ux_roadmap_fact_check.md](analysis/ux_roadmap_fact_check.md) define Workstream M — UX polish for the existing console, kept separate from Workstream F (console build-out): delivered #130–#136/#145, #151–#155, with the remaining tranche #156–#158.


- HITL console UI: #163 (review/decision console) and #164 (filters/SLA/safe export/
  sequential bulk) delivered in Workstream M against the #123 contract. True
  server-side pagination/filtering and tenant-scoped queue operations remain with
  backend #175 (Workstream J).
