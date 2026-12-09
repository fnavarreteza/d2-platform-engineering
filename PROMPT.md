# Build Prompt: GKE Day-2 Agentic Engineering Platform (Gemini + Google ADK)

Use the prompt below verbatim (replacing the bracketed placeholders in **Target Defaults**) with Gemini or an AI coding agent to recreate the complete, standalone **GCP Day-2 Agentic Engineering Platform** (`v0.3.0`), supporting **single-project, multi-project, or full Google Cloud organization** scopes, unified evaluations across **GKE, Cloud SQL, GCE, Dataproc, and Vertex AI**, per-project **Google Cloud Essential Contacts** report delivery, **three operating modes** (`dry_run`, `notification_only`, `automatic`), and the **role-gated management web interface**.

---

```text
You are a Staff Platform Engineer and AI Systems Architect. Build a standalone,
brownfield-first **GKE Day-2 Agentic Engineering Platform** using **Python
3.12**, **Gemini**, **Google Agent Development Kit (ADK)**, **Google Cloud
Asset Inventory v1**, **Google Cloud Essential Contacts v1**, **FastAPI**,
**Open Policy Agent (OPA / Rego)**, **Terraform**, and **Google Cloud Run v2**.

The platform overlays existing **GKE**, **Cloud SQL**, **GCE**, **Dataproc**,
and **Vertex AI** deployments across a **single project** (`single_project`),
an explicit list of **multiple projects** (`multi_project`), or an **entire
Google Cloud organization** (`organization`) without rewriting applications or
replacing Day-1 IaC/CI/CD pipelines. It operates under strict **Bounded Autonomy
(L0–L3)** with three explicit operating modes (**Dry Run**, **Notification Only
/ Report**, and **Automatic**), delivers per-project reports to verified
recipients from **Google Cloud Essential Contacts**, and exposes a built-in
**web interface** to view/export reports and manually manage operating setup,
processes, users, project contacts, scan results, and remediations.

## Target Defaults (Parameterize via flags/env/tfvars — do not hardcode secrets)
- Package name: `gke_day2_platform`
- Default GCP region: `[REGION, e.g. us-central1]`
- Sample GCP project IDs (fixtures/docs only): `[PROJECT_A, e.g. example-platform-pilot]`,
  `[PROJECT_B, e.g. example-payments-prod]`
- Sample GKE cluster names (fixtures/examples only): `[CLUSTER_A, e.g. prod-gke-cluster-1]`,
  `[CLUSTER_B, e.g. payments-gke-cluster-1]`
- Workload Kubernetes labels: `[TIER_LABEL, e.g. platform.example.com/tier]`,
  `[PROJECT_LABEL, e.g. platform.example.com/project-id]`
- Default GitOps repository placeholder: `[GITOPS_REPO, e.g. example-org/gitops-gke]`
- Default daily audit schedule & timezone: `0 6 * * *` (`[TIMEZONE, e.g. UTC]`)
- Default startup mode: `--autonomy_level=L0 --execution_mode=notification_only`
- Gemini models:
  - Fast routing & telemetry model (`FLASH_MODEL`): `gemini-2.5-flash`
  - Deep reasoning model (`PRO_MODEL`): `gemini-2.5-pro`

## Repository Layout
Create the following standalone structure (no monorepo-specific import paths and
no external frontend build toolchain or CDN dependencies so the UI runs cleanly
behind `INGRESS_TRAFFIC_INTERNAL_ONLY` VPCs):

.
├── README.md
├── requirements.txt
├── .gcloudignore
├── .dockerignore
├── .gitignore
├── gke_day2_platform/
│   ├── __init__.py
│   ├── models.py
│   ├── cloud_resources.py
│   ├── contacts.py
│   ├── guardrails.py
│   ├── store.py
│   ├── gke_tools.py
│   ├── agents.py
│   ├── server.py
│   └── web/
│       ├── index.html
│       ├── styles.css
│       └── app.js
├── policies/
│   └── day2_guardrails.rego
├── terraform/
│   ├── main.tf
│   ├── variables.tf
│   ├── outputs.tf
│   └── terraform.tfvars.example
├── pipelines/
│   ├── Dockerfile
│   ├── cloudbuild-build.yaml
│   ├── cloudbuild-deploy.yaml
│   └── cloudbuild-day2-audit.yaml
├── .github/
│   └── workflows/
│       └── day2-ci.yml
└── tests/
    ├── guardrails_test.py
    └── agents_and_tools_test.py

## Detailed Module Requirements

### 1. `gke_day2_platform/models.py`
Use `from __future__ import annotations`, strict type hints, immutable
`@dataclasses.dataclass(frozen=True)` records, `enum` types, and JSON-serializable
`TypedDict` contracts:
- Enums:
  - `AutonomyLevel(enum.IntEnum)`: `L0_OBSERVER = 0`, `L1_PR_COPILOT = 1`,
    `L2_ASSISTED = 2`, `L3_BOUNDED = 3`.
  - `ExecutionMode(str, enum.Enum)` (three canonical modes — no duplicate aliases):
    - `DRY_RUN = "dry_run"` — simulate evaluation and resolve contacts; never
      mutate clusters, open PRs, or send external notifications.
    - `NOTIFICATION_ONLY = "notification_only"` — never mutate or open PRs;
      deliver structured reports to the target project's Essential Contacts.
    - `AUTOMATIC = "automatic"` — execute bounded action when `PolicyGate`,
      confidence, and Tier-0 approval rules pass; otherwise automatically
      downgrade to `notification_only` and notify project Essential Contacts.
  - `RecommendationDisposition(str, enum.Enum)`: `DRY_RUN = "dry_run"`,
    `NOTIFICATION_ONLY = "notification_only"`, `EXECUTE = "execute"`.
  - `ServiceTier(str, enum.Enum)`: `TIER_0 = "tier-0"`, `TIER_1 = "tier-1"`,
    `TIER_2 = "tier-2"`, `NON_PROD = "non-prod"`.
  - `UserRole(str, enum.Enum)`: `VIEWER = "viewer"`, `OPERATOR = "operator"`,
    `ADMIN = "admin"`.
  - `ProcessStatus(str, enum.Enum)`: `QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`,
    `CANCELLED`.
  - `RemediationStatus(str, enum.Enum)`: `PENDING_REVIEW`, `APPROVED`,
    `EXECUTED`, `REJECTED`, `DRY_RUN_PREVIEW`.
- Frozen dataclasses:
  - `EssentialContact` (`project_id`, `email`, `categories`, `validation_state`,
    `language_tag`, `source` [`gcp_essential_contacts` | `manual_override`],
    `resource_name`).
  - `PlatformSettings` (`autonomy_level`, `execution_mode`,
    `max_blast_radius_ratio`, `min_confidence`, `default_project_id`,
    `contacts_mode`).
  - `ConsoleUser` (`user_id`, `email`, `display_name`, `role`,
    `assigned_projects`, `active`).
  - `ProcessRun` (`run_id`, `project_id`, `cluster_name`, `workflow`,
    `execution_mode`, `status`, `initiated_by`, `started_at_utc`,
    `finished_at_utc`, `summary`, `finding_count`, `report_ids`).
  - `FindingRecord` (`finding_id`, `run_id`, `project_id`, `cluster_name`,
    `namespace`, `deployment`, `category`, `severity`, `summary`, `details`).
  - `RemediationRecord` (`remediation_id`, `run_id`, `project_id`,
    `cluster_name`, `namespace`, `deployment`, `action_type`, `service_tier`,
    `target_ratio`, `confidence`, `dry_run_passed`, `summary`, `repo`, `branch`,
    `recommended_patch_yaml`, `status`, `human_approved`, `approved_by`,
    `approved_at_utc`, `rejected_by`, `rejection_reason`, `report_id`,
    `execution_status`).
  - Existing domain records (`GkeDeploymentSnapshot` with `project_id`,
    `DriftFinding`, `FinOpsRecommendation`, `CveFinding`, `PolicyDecision`,
    `RecommendationDecision`, `AuditRecord`).
- `TypedDict` contracts: `RawCveInput` (including `project_id`),
  `DeploymentListReport`, `DriftReport`, `FinOpsReport`, `CveReport`,
  `ProjectContactsReport`, `PolicyDecisionDict`, `PrProposalDict` (`total=False`),
  `AdminReportDict` (including `project_id`, `contact_categories`,
  `delivery_status` [`simulated_dry_run` | `sent` | `no_contacts_found`], and
  resolved `recipients`), and `RecommendationDispatchDict` (including
  `project_id` and `notified`).

- Scope & multi-service types:
  - `ScopeType(str, enum.Enum)`: `SINGLE_PROJECT = "single_project"`,
    `MULTI_PROJECT = "multi_project"`, `ORGANIZATION = "organization"`.
  - `ResourceType(str, enum.Enum)`: `GKE = "gke"`, `CLOUD_SQL = "cloud_sql"`,
    `GCE = "gce"`, `DATAPROC = "dataproc"`, `VERTEX_AI = "vertex_ai"`.
  - Frozen dataclasses: `EvaluationScope`, `CloudResourceSnapshot`,
    `ResourceDriftFinding`, `ResourceFinOpsRecommendation`, and
    `PrioritizedSecurityFinding`. Tag `AdminReportDict`, `FindingRecord`, and
    `RemediationRecord` with `resource_type` and `resource_name` (plus
    `location`), and store `scope_type`, `target_project_ids`,
    `organization_id`, and `resource_types` on `PlatformSettings` and
    `ProcessRun`.

### 1b. `gke_day2_platform/cloud_resources.py`
Implement scope resolution and multi-service inventory using **Google Cloud
Asset Inventory v1** (`google-cloud-asset>=4.5.0`):
- `validate_scope(scope)`: require 1 project for `single_project`, `>= 1`
  unique projects for `multi_project`, and a non-empty `organization_id`
  (stripping optional `organizations/` prefix) for `organization`.
- `ProjectScopeResolver` protocol with `InMemoryProjectScopeResolver` (seeded
  with 3 projects across a sample org) and `GcpProjectScopeResolver` calling
  `AssetServiceClient().search_all_resources` with
  `scope=f"organizations/{org_id}"`,
  `asset_types=["cloudresourcemanager.googleapis.com/Project"]`, and
  `query="state:ACTIVE"`, reading `additional_attributes["projectId"]` so
  projects nested under folders are discovered recursively.
- `CloudResourceDataSource` protocol with `InMemoryCloudResourceDataSource`
  (deterministic fixtures covering `cloud_sql`, `gce`, `dataproc`, and
  `vertex_ai` across the 3 projects) and `GcpCloudAssetDataSource` querying
  `container.googleapis.com/Cluster`, `sqladmin.googleapis.com/Instance`,
  `compute.googleapis.com/Instance`, `dataproc.googleapis.com/Cluster`, and
  `aiplatform.googleapis.com/Endpoint` (keeping Cloud Monitoring P95, Cloud
  Logging, and Security Command Center findings as explicit stubs in live mode).
- Reuse a single FinOps helper (`1.25x` P95 headroom, `>= 15%` savings floor)
  and a single security priority formula (`cvss + tier_bonus + exposure_bonus +
  fix_bonus`) across all five services, dispatching reports strictly per
  project so each project's Essential Contacts receive only their project's
  findings.

### 2. `gke_day2_platform/contacts.py`
Implement per-project Google Cloud Essential Contacts v1 resolution:
- Accept only the official `NotificationCategory` values: `ALL`, `SUSPENSION`,
  `SECURITY`, `TECHNICAL`, `BILLING`, `LEGAL`, `PRODUCT_UPDATES`,
  `TECHNICAL_INCIDENTS`.
- Map Day-2 actions to target categories (do not blindly request `ALL` in
  `ComputeContactsRequest`, since GCP already returns contacts subscribed to
  `ALL` when querying specific categories):
  - SRE / restart / scale -> `("TECHNICAL_INCIDENTS", "TECHNICAL")`
  - Drift / policy validation / generic GitOps PR / report -> `("TECHNICAL",)`
  - FinOps / orphan resource cleanup -> `("BILLING", "TECHNICAL")`
  - CVE prioritization / canary patch -> `("SECURITY", "TECHNICAL")`
- Define `EssentialContactsResolver` protocol (`resolve_contacts`,
  `add_override`, `remove_override`, `list_projects`).
- Exclude contacts with `validation_state == "INVALID"` by default (allow
  `include_invalid=True` for console inspection), deduplicate case-insensitively
  by email while merging subscribed categories, and merge read-through
  project-local `manual_override` entries without mutating upstream GCP
  Essential Contacts.
- Implement `InMemoryEssentialContactsResolver` (seeded with multiple contacts
  across `[PROJECT_A]` and `[PROJECT_B]`, including inherited `ALL` and an
  `INVALID` entry for verification).
- Implement `GcpEssentialContactsResolver` using `google.cloud.essential_contacts_v1`
  (`google-cloud-essential-contacts>=1.15.0`) calling
  `EssentialContactsServiceClient().compute_contacts(request=ComputeContactsRequest(parent=f"projects/{project_id}", notification_categories=...))`
  so contacts inherited from parent folders or organizations are included.

### 3. `gke_day2_platform/guardrails.py`
- Constants: `MAX_BLAST_RADIUS_RATIO = 0.20`,
  `MIN_AUTO_EXECUTION_CONFIDENCE = 0.85`, immutable `ACTION_MIN_LEVEL` mapping
  (unknown actions default to `L3_BOUNDED`), and
  `_MUTATING_TOOLS = frozenset({"propose_gitops_pull_request", "execute_assisted_restart"})`.
- Default runtime posture: `configured_level=L0_OBSERVER`,
  `execution_mode=NOTIFICATION_ONLY`.
- Scope per-request `execution_mode` overrides with `contextvars.ContextVar`
  exposed via `effective_execution_mode` and `override_execution_mode(mode)`.
- `evaluate_action(...)`: enforce `AUTONOMY_INSUFFICIENT`,
  `BLAST_RADIUS_EXCEEDED`, `DRY_RUN_REQUIRED` (for `min_level >= L1`), and
  `TIER0_HUMAN_APPROVAL_REQUIRED` (for `tier-0` at `L2+`).
- `decide_disposition(...)`:
  - `dry_run` -> `DRY_RUN`
  - `notification_only` -> `NOTIFICATION_ONLY`
  - `automatic` when `!allowed`, `confidence < min_confidence`, or unapproved
    `tier-0` -> `NOTIFICATION_ONLY` (safe downgrade)
  - `automatic` otherwise -> `EXECUTE`
- `before_tool_callback(tool, args, context)`: block `_MUTATING_TOOLS` whenever
  `effective_execution_mode != AUTOMATIC` or `configured_level < L1_PR_COPILOT`,
  logging `Day2Audit` with agent, tool, level, mode, allowed status, and
  `sorted(args.keys())` only.

### 4. `gke_day2_platform/store.py`
Define `PlatformStateStore` protocol and `InMemoryStateStore` (replaceable with
Cloud SQL or Firestore) for managed users (seeded in memory mode with `admin`,
`operator`, and `viewer` example users), process runs, diagnostic findings,
reports (filterable by `project_id`, `disposition`, and search text `q`), and
remediation records (filterable by `project_id` and `status`).

### 5. `gke_day2_platform/gke_tools.py`
- Inject `ClusterDataSource`, `PolicyGate`, `AdminNotifier`,
  `EssentialContactsResolver`, and `default_project_id`.
- Expose 12 typed ADK tool methods: the 11 core inventory/drift/SRE/FinOps/CVE/
  policy/PR/report/dispatch tools plus `list_project_essential_contacts(project_id="", categories_csv="", include_invalid=False)`.
- `analyze_finops_rightsizing`: `1.25x` P95 headroom (floors `100m` CPU, `128Mi`
  memory), skipping workloads where `replicas_desired <= 0`,
  `cpu_request_millicores <= 0`, or `memory_request_mib <= 0`, threshold `>= 15%`.
- `prioritize_reachable_cves`: `round(cvss + tier_bonus + exposure_bonus + fix_bonus, 2)`
  (`tier_bonus`: `3.0` for `tier-0` else `1.5`; `exposure_bonus`: `2.5` if
  exposed else `0.0`; `fix_bonus`: `1.0` if fix available else `0.0`).
- `publish_admin_report`: resolve project Essential Contacts matching the
  action's categories (merging optional `recipients_csv`, deduplicated); in
  `dry_run` (or `simulate_only=True`), record `delivery_status="simulated_dry_run"`
  and `disposition="dry_run"` without calling `admin_notifier.notify()`; when
  zero valid contacts exist, record `delivery_status="no_contacts_found"` without
  fabricating a fallback recipient; otherwise record `delivery_status="sent"`
  and invoke `admin_notifier.notify(report)`.
- `dispatch_recommendation`: honor `DRY_RUN` (`executed=False, notified=False`),
  `EXECUTE` (invoke `propose_gitops_pull_request` for `propose_gitops_pr`;
  safely downgrade unimplemented L2/L3 executors to `notification_only`), and
  `NOTIFICATION_ONLY`.
- Seed `InMemoryClusterDataSource` with sample deployments and CVEs spanning
  both `[PROJECT_A]` and `[PROJECT_B]`.

### 6. `gke_day2_platform/agents.py`
Keep the hierarchical multi-agent graph (every `LlmAgent` attaches
`policy_gate.before_tool_callback`):
- `day2_orchestrator` (`LlmAgent`, `flash_model`, tools:
  `list_project_essential_contacts`, `publish_admin_report`) ->
  1. `sre_triage_pipeline` (`SequentialAgent`: `ParallelAgent` of Flash metrics,
     logs, and rollout readers -> Pro root-cause synthesizer)
  2. `drift_iac_loop` (`LoopAgent`, `max_iterations=3`: Pro patch generator ->
     Flash policy validator with `exit_loop`)
  3. `finops_pipeline` (`SequentialAgent`: Flash analyzer -> Flash proposer
     passing `BILLING,TECHNICAL`)
  4. `secops_cve_agent` (`LlmAgent`, `pro_model`, passing `SECURITY,TECHNICAL`)

### 7. `gke_day2_platform/server.py` & `gke_day2_platform/web/`
- CLI flags: `--mode` (`cli` | `server`), `--autonomy_level` (`L0`–`L3`, default
  `L0`), `--execution_mode` (`dry_run` | `notification_only` | `automatic`,
  default `notification_only`), `--cluster_mode` (`memory` | `gke`),
  `--contacts_mode` (`memory` | `gcp`, default `memory`), `--default_project_id`
  (falls back to `GOOGLE_CLOUD_PROJECT`), `--dev_user_email` (default `""`;
  fail closed with HTTP 401 when identity header is absent), `--prompt`, `--port`.
- Fail-closed RBAC helper reading `X-Goog-Authenticated-User-Email` (stripping
  optional `accounts.google.com:` IAP prefix; allow `--dev_user_email` strictly
  for local development), enforcing active status, role (`viewer` / `operator` /
  `admin`), and `assigned_projects` scope for non-admins.
- Serve static UI from `gke_day2_platform/web/` via explicit `FileResponse`
  routes (`GET /`, `/static/styles.css`, `/static/app.js`).
- REST API endpoints:
  - `GET /healthz`, `GET /v1/me`
  - `GET /v1/settings`, `PATCH /v1/settings` (`admin`)
  - `GET /v1/projects`
  - `GET /v1/projects/{project_id}/contacts` (`all`),
    `POST /v1/projects/{project_id}/contacts` (`admin`),
    `DELETE /v1/projects/{project_id}/contacts/{email}` (`admin`)
  - `GET /v1/processes`, `POST /v1/processes` (`operator+`, supports
    `full_audit`, `sre_triage`, `drift_check`, `finops`, `secops`),
    `POST /v1/processes/{run_id}/cancel` (`operator+`)
  - `GET /v1/reports` (`project_id`, `disposition`, `q` filters),
    `GET /v1/reports/{report_id}`,
    `GET /v1/reports/{report_id}/export?format=md|json`,
    `POST /v1/reports/{report_id}/resend` (`operator+`, HTTP 409 in `dry_run`)
  - `GET /v1/results`, `GET /v1/audit`
  - `GET /v1/remediations`,
    `POST /v1/remediations/{id}/approve` (`operator+`),
    `POST /v1/remediations/{id}/execute` (`operator+`, accepts `{"dry_run": bool}`,
    HTTP 409 for live execution when platform mode is `dry_run`),
    `POST /v1/remediations/{id}/reject` (`operator+`, requires `reason`)
  - `GET /v1/users`, `POST /v1/users`, `PATCH /v1/users/{id}`,
    `DELETE /v1/users/{id}` (`admin`; block self-deletion with HTTP 409)
  - `POST /v1/day2/run` (`operator+`, validates `execution_mode` enum via
    Pydantic with HTTP 422 on invalid values and wraps execution in
    `gate.override_execution_mode(...)`).
- Web console (`index.html`, `styles.css`, `app.js`):
  - Zero external CDN assets; construct all dynamic UI rows with safe DOM APIs
    (`document.createElement` / `textContent`, never `innerHTML` with API data).
  - Five tabs: **Overview & Setup** (KPI cards + 3-mode radio setup form),
    **Processes** (manual workflow launcher + history & cancel action),
    **Reports & Results** (filterable Essential Contacts report table, detail
    viewer with patch YAML, Markdown/JSON download, resend button, findings
    table, and `Day2Audit` table), **Remediations** (Approve, Dry Run preview,
    Execute, Reject controls), and **Users & Essential Contacts** (per-project
    contact lookup + manual override form, plus admin user CRUD table).
  - Hide controls that exceed the signed-in user's RBAC role.

### 8. `policies/day2_guardrails.rego`, `terraform/`, `pipelines/`, CI & Tests
- Rego (`package day2.guardrails`): `default allow = false`,
  `default disposition = "NOTIFICATION_ONLY"`, `action_min_level` map mirroring
  `guardrails.py` (unknown actions -> `3`), `disposition := "DRY_RUN"` for
  `dry_run`, `disposition := "EXECUTE"` only under `automatic` when allowed,
  `confidence >= 0.85`, and Tier-0 is approved; scope dry-run `deny` strictly to
  mutating actions.
- Terraform: include `roles/essentialcontacts.viewer` on `day2-adk-observer`
  (comment that folder/org binding is required for multi-project or inherited
  contacts), validate `execution_mode` against
  `["dry_run", "notification_only", "automatic"]` (default `notification_only`),
  add `contacts_mode` (`memory` | `gcp`, default `gcp`), pass `--contacts_mode`
  and `--default_project_id` to Cloud Run v2, and pin the daily Cloud Scheduler
  job payload to `"execution_mode": "notification_only"`.
- Pipelines & CI: update defaults to `notification_only` / `gcp`, use a
  configurable `_IMAGE_TAG` substitution in Cloud Build deploy, and run
  `pytest -v tests/` (installing `requirements.txt pytest httpx`), `opa check`,
  and `terraform fmt -check` / `terraform validate` in GitHub Actions.
- Unit tests (`tests/guardrails_test.py`, `tests/agents_and_tools_test.py`):
  cover `evaluate_action`, all 3 modes in `decide_disposition`,
  `before_tool_callback`, `override_execution_mode`, per-project Essential
  Contacts category/validity filtering, `dry_run` notification suppression,
  ADK agent wiring, and FastAPI `TestClient` end-to-end flows for RBAC
  (`401`/`403` + project scoping), settings updates, contact overrides, process
  runs, report viewing/export, manual remediation approval/execution, and user
  CRUD.

- Scope & service controls: add `--scope_type`, `--target_project_ids`,
  `--organization_id`, `--resource_types`, and `--inventory_mode`
  (`memory` | `gcp`), `GET /v1/scope/preview`, `GET /v1/resources`, optional
  `resource_type` filters on `/v1/reports`, `/v1/results`, and
  `/v1/remediations`, and default `--port` from `$PORT` (fallback `8080`). Add
  `single_project` / `multi_project` / `organization` selectors, a live
  project-preview button, checkboxes for all 5 services, and service columns/
  filters to the Web UI.
- Terraform & pipelines: include `roles/cloudsql.viewer`, `roles/compute.viewer`,
  `roles/dataproc.viewer`, `roles/aiplatform.viewer`, and
  `roles/cloudasset.viewer`, conditional project IAM bindings for extra
  `target_project_ids` in `multi_project` mode, and conditional
  `google_organization_iam_member` bindings (including
  `roles/resourcemanager.organizationViewer`) in `organization` mode; set
  `GOOGLE_GENAI_USE_VERTEXAI = "true"`; parameterize `cluster_mode` and
  `inventory_mode`. Split initial build/push (`cloudbuild-build.yaml`) from
  Cloud Run redeploys (`cloudbuild-deploy.yaml`, using `--args=^##^...` so
  comma-separated values stay intact, `--service-account`, and
  `options.logging: CLOUD_LOGGING_ONLY`), include `.gcloudignore` and
  `.dockerignore`, and validate `supported_resource_types` in Rego.
- Tests: cover `single_project`, `multi_project`, and recursive `organization`
  resolution, all 5 services across FinOps, security, and drift checks,
  `/v1/scope/preview`, and per-project Essential Contacts isolation during an
  org-wide `full_audit`.

### Verification Before Finishing
1. Run `pytest -v tests/`.
2. Run `opa check policies/day2_guardrails.rego`.
3. Run `terraform -chdir=terraform fmt -check && terraform -chdir=terraform init -backend=false && terraform -chdir=terraform validate`.
4. List remaining production hardening items clearly (IAP cryptographic JWT
   verification, persistent Cloud SQL/Firestore `StateStore`, Pub/Sub/email fan-out
   delivery worker for Essential Contacts reports, Cloud Monitoring metrics/P95,
   CVE scanner feed, GitOps PR provider API, and Cloud Run-to-GKE API auth).
```
