# Build Prompt: Multi-Service GCP Day-2 Agentic Engineering Platform (Gemini + Google ADK)

Use the consolidated prompt below verbatim (replacing the bracketed placeholders in **Target Defaults**) with Gemini or an AI coding agent to recreate the complete, standalone **GCP Day-2 Agentic Engineering Platform** (`v0.11.2`), covering **single-project, multi-project, folder, or full Google Cloud organization** scopes (with an interactive **organization project selector and checkboxes** in the UI), **GKE, Cloud Run, Cloud SQL, GCE, Dataproc, and Vertex AI** (discovered automatically with **no GKE cluster required at deploy time**), **zero default service accounts** (dedicated `day2-adk-builder`, `day2-adk-observer`, and `day2-adk-invoker` SAs), **per-service FinOps Foundation assessment modules**, a **predictive Smoke Detector forecasting engine**, **CVE analysis and deterministic security posture baselines**, per-project **Google Cloud Essential Contacts** report delivery, **three canonical operating modes** (`dry_run`, `notification_only`, `automatic`), the **7-tab role-gated management web console**, Terraform, Cloud Build, OPA policy, tests, and docs (see `MODULES_GUIDE.md` for an onboarding walkthrough of every file).

---

```text
You are a Staff Platform Engineer and AI Systems Architect. Build a standalone,
brownfield-first **Multi-Service GCP Day-2 Agentic Engineering Platform**
(`v0.11.2`, retaining package name `gke_day2_platform` for repository continuity)
using **Python 3.12**, **Gemini**, **Google Agent Development Kit (ADK)**,
**Google Cloud Asset Inventory v1**, **Google Cloud Essential Contacts v1**,
**Security Command Center v1**, **Artifact Analysis (Grafeas)**, **Google Cloud
Monitoring v3**, **FastAPI**, **Open Policy Agent (OPA / Rego)**, **Terraform**,
and **Google Cloud Run v2**.

The platform overlays existing **GKE**, **Cloud Run**, **Cloud SQL**, **GCE**,
**Dataproc**, and **Vertex AI** deployments across a **single project**
(`single_project`), an explicit list of **multiple projects** (`multi_project`),
a **GCP folder** (`folder`), or an **entire Google Cloud organization**
(`organization`) without requiring a pre-configured GKE cluster at deploy time
and without rewriting applications or replacing Day-1 IaC/CI/CD pipelines. It
operates under strict **Bounded Autonomy
(L0–L3)** with three canonical operating modes (**Dry Run**, **Notification Only
/ Report**, and **Automatic**), delivers per-project reports strictly to
verified recipients from **Google Cloud Essential Contacts**, and exposes a
built-in zero-CDN **7-tab web console** to configure settings, preview scopes,
launch/cancel workflows, inspect FinOps Foundation assessments and Smoke
Detector forecasts, view/export/resend reports, review results and audit logs,
manage users and project contact overrides, and manually handle remediations.

## Target Defaults (Parameterize via flags/env/tfvars — never hardcode secrets)
- Package name: `gke_day2_platform`
- Default GCP region: `[REGION, e.g. us-central1]`
- Sample GCP folder & org IDs (fixtures/docs only):
  `[FOLDER_ID, e.g. 987654321098]`, `[ORG_ID, e.g. 123456789012]`
- Sample GCP project IDs (fixtures/docs only):
  `[PROJECT_A, e.g. example-platform-pilot]`,
  `[PROJECT_B, e.g. example-payments-prod]`,
  `[PROJECT_C, e.g. example-analytics-prod]`
- No GKE cluster name is required in installation variables or Terraform; GKE
  clusters and all other services are discovered automatically across the scope
  via Cloud Asset Inventory v1.
- Workload Kubernetes labels: `[TIER_LABEL, e.g. platform.example.com/tier]`,
  `[PROJECT_LABEL, e.g. platform.example.com/project-id]`
- Default GitOps repository placeholder: `[GITOPS_REPO, e.g. example-org/gitops-gke]`
- Default daily audit schedule & timezone: `0 6 * * *` (`[TIMEZONE, e.g. UTC]`)
- Default startup mode:
  `--autonomy_level=L0 --execution_mode=notification_only --scope_type=single_project`
- Default backend modes (independent protocols for phased rollout):
  `--cluster_mode=memory --inventory_mode=memory --contacts_mode=memory --security_mode=memory --telemetry_mode=memory`
  (Terraform defaults `contacts_mode = "gcp"` and the remaining four to `"memory"`
  so initial Cloud Run deployments boot cleanly before live APIs are enabled.)
- Gemini models:
  - Fast routing & telemetry model (`FLASH_MODEL`): `gemini-2.5-flash`
  - Deep reasoning & risk model (`PRO_MODEL`): `gemini-2.5-pro`

## Repository Layout (45 files)
Create this standalone structure with no monorepo-specific import paths and no
external frontend build toolchain or CDN dependencies (so the console loads
cleanly behind IAP/External HTTPS Load Balancing or internal VPCs):

.
├── README.md
├── PROMPT.md
├── SPEC.md
├── DEPLOYMENT_GUIDE.md
├── MODULES_GUIDE.md
├── requirements.txt
├── .gcloudignore
├── .dockerignore
├── .gitignore
├── gke_day2_platform/
│   ├── __init__.py
│   ├── models.py
│   ├── auth.py
│   ├── store.py
│   ├── cloud_resources.py
│   ├── contacts.py
│   ├── finops/
│   │   ├── __init__.py
│   │   ├── common.py
│   │   ├── gke.py
│   │   ├── cloud_run.py
│   │   ├── cloud_sql.py
│   │   ├── gce.py
│   │   ├── dataproc.py
│   │   └── vertex_ai.py
│   ├── security.py
│   ├── smoke_detector.py
│   ├── guardrails.py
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
    ├── agents_and_tools_test.py
    └── auth_and_lb_test.py

## Detailed Module Requirements

### 1. `gke_day2_platform/models.py`
Use `from __future__ import annotations`, strict type hints, immutable
`@dataclasses.dataclass(frozen=True)` records, `enum` types, and JSON-ready
`TypedDict` contracts:
- Enums (single canonical values — no duplicate aliases):
  - `ScopeType(str, enum.Enum)`: `SINGLE_PROJECT = "single_project"`,
    `MULTI_PROJECT = "multi_project"`, `FOLDER = "folder"`,
    `ORGANIZATION = "organization"`.
  - `ResourceType(str, enum.Enum)`: `GKE = "gke"`, `CLOUD_RUN = "cloud_run"`,
    `CLOUD_SQL = "cloud_sql"`, `GCE = "gce"`, `DATAPROC = "dataproc"`,
    `VERTEX_AI = "vertex_ai"` (plus `ALL_RESOURCE_TYPES` tuple).
  - `AutonomyLevel(enum.IntEnum)`: `L0_OBSERVER = 0`, `L1_PR_COPILOT = 1`,
    `L2_ASSISTED = 2`, `L3_BOUNDED = 3`.
  - `ExecutionMode(str, enum.Enum)`: `DRY_RUN = "dry_run"`,
    `NOTIFICATION_ONLY = "notification_only"`, `AUTOMATIC = "automatic"`.
  - `RecommendationDisposition(str, enum.Enum)`: `DRY_RUN = "dry_run"`,
    `NOTIFICATION_ONLY = "notification_only"`, `EXECUTE = "execute"`.
  - `ServiceTier(str, enum.Enum)`: `TIER_0 = "tier-0"`, `TIER_1 = "tier-1"`,
    `TIER_2 = "tier-2"`, `NON_PROD = "non-prod"`.
  - `UserRole(str, enum.Enum)`: `VIEWER = "viewer"`, `OPERATOR = "operator"`,
    `ADMIN = "admin"`.
  - `AuthMode(str, enum.Enum)`: `IAP_STRICT = "iap_strict"`,
    `IAP_HEADER = "iap_header"`, `DEV = "dev"`.
  - `ProcessStatus(str, enum.Enum)`: `QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`,
    `CANCELLED`.
  - `RemediationStatus(str, enum.Enum)`: `PENDING_REVIEW`, `APPROVED`,
    `EXECUTED`, `REJECTED`, `DRY_RUN_PREVIEW`.
- Frozen dataclasses:
  - `EvaluationScope`, `CloudResourceSnapshot`, `GkeDeploymentSnapshot`
    (with `project_id`), `DriftFinding`, `ResourceDriftFinding`,
    `FinOpsRecommendation`, `ResourceFinOpsRecommendation`, `FinOpsAssessment`
    (includes `rule_id`, `framework_domain`, `framework_capability`, reference
    USD cost/savings fields, `summary`, `recommendation`, `remediation_action`,
    `remediation_patch_yaml`, `confidence`), `MetricSeries`,
    `SmokeDetectorForecast` (includes trend `slope_per_hour`, `r_squared`,
    `baseline_ewma`, `z_score`, `accelerating`, `predicted_value_at_horizon`,
    `time_to_breach_hours`, `status`, `severity`, `risk_score`, `confidence`,
    `likely_issue`, `summary`, `recommendation`, `remediation_action`,
    `remediation_patch_yaml`, `recent_values`, `source`), `CveFinding`,
    `PrioritizedSecurityFinding` (includes `finding_kind`, `severity`,
    `exploit_known`, `package_name`, `installed_version`, `fixed_version`,
    `recommendation`, `remediation_action`, `remediation_patch_yaml`, `source`),
    `EssentialContact`, `PlatformSettings` (`autonomy_level`, `execution_mode`,
    `max_blast_radius_ratio`, `min_confidence`, `scope_type`,
    `target_project_ids`, `organization_id`, `enabled_resource_types`,
    `default_project_id`, `contacts_mode`, `inventory_mode`, `security_mode`,
    `telemetry_mode`, `auth_mode`, `public_lb_enabled`), `AuthenticatedIdentity`,
    `ConsoleUser`, `ProcessRun` (`run_id`, `scope_type`,
    `target_project_ids`, `organization_id`, `resource_types`, `cluster_name`,
    `workflow`, `execution_mode`, `status`, `initiated_by`, `started_at_utc`,
    `finished_at_utc`, `summary`, `finding_count`, `report_ids`),
    `FindingRecord` (tagged with `project_id`, `resource_type`, `location`,
    `resource_name`), `RemediationRecord` (tagged with `resource_type`,
    `location`, `resource_name`, `recommendation`, `fix_available`, approval/
    rejection metadata, `report_id`, `execution_status`), `PolicyDecision`,
    `RecommendationDecision`, `AuditRecord`.
- `TypedDict` contracts: `RawCveInput`, `RawSecurityFinding` (`total=False`),
  `DeploymentListReport`, `CloudResourceListReport`, `ScopeResolutionReport`,
  `DriftReport`, `ResourceDriftReport`, `FinOpsReport`, `ScopeFinOpsReport`
  (includes `pricing_basis`, `recommendations`, `assessments`,
  `total_estimated_monthly_cost_usd`, `total_estimated_monthly_savings_usd`,
  `allocation_compliance_pct`, `by_service`, `by_domain`, `by_capability`),
  `ScopeForecastReport` (`telemetry_mode`, `horizon_hours`,
  `monitored_series_count`, `forecast_count`, `imminent_count`,
  `warning_count`, `watch_count`, `by_status`, `by_service`, `forecasts`),
  `CveReport`, `ScopeSecurityReport` (`security_mode`, `finding_count`,
  `fixable_count`, `exploited_count`, `by_severity`, `by_kind`, `findings`),
  `ProjectContactsReport`, `PolicyDecisionDict`, `PrProposalDict`
  (`total=False`), `PatchPlanDict` (`total=False`), `AdminReportDict`
  (including `project_id`, `resource_type`, `resource_name`, `recommendation`,
  `contact_categories`, `delivery_status` [`simulated_dry_run` | `sent` |
  `no_contacts_found`], `recipients`), and `RecommendationDispatchDict`
  (`execution_result: PrProposalDict | PatchPlanDict`).

### 2. `gke_day2_platform/cloud_resources.py`
Implement scope resolution and multi-service inventory via **Google Cloud Asset
Inventory v1** (`google-cloud-asset>=4.5.0`):
- `normalize_folder_id`, `normalize_organization_id`, `parse_resource_types`,
  and `validate_scope` (1 project for `single_project`, `>= 1` unique projects
  for `multi_project`, non-empty numeric `folder_id` stripping `folders/` for
  `folder`, non-empty numeric `organization_id` stripping `organizations/` for
  `organization`).
- `ProjectScopeResolver` protocol: `InMemoryProjectScopeResolver` (seeded with
  sample folder `[FOLDER_ID]` and org `[ORG_ID]`) and `GcpProjectScopeResolver`
  calling `AssetServiceClient().search_all_resources` on `folders/{folder_id}`
  or `organizations/{org_id}` with `asset_types=["cloudresourcemanager.googleapis.com/Project"]`
  and `query="state:ACTIVE"`.
- `CloudResourceDataSource` protocol: `InMemoryCloudResourceDataSource`
  (fixtures covering `cloud_run`, `cloud_sql`, `gce`, `dataproc`, and
  `vertex_ai` across the 3 projects, plus sample CVEs including `CVE-2026-4610`
  on Cloud Run, `CVE-2026-4305` on GCE, and unfixable `CVE-2026-4507` on Vertex
  AI) and `GcpCloudAssetDataSource` querying **all 6** asset types including
  `container.googleapis.com/Cluster` (automatic GKE cluster discovery without
  kubeconfig) and `run.googleapis.com/Service`.

### 3. `gke_day2_platform/contacts.py`
Implement per-project **Google Cloud Essential Contacts v1** resolution
(`google-cloud-essential-contacts>=1.15.0`):
- Accept only official `NotificationCategory` values (`ALL`, `SUSPENSION`,
  `SECURITY`, `TECHNICAL`, `BILLING`, `LEGAL`, `PRODUCT_UPDATES`,
  `TECHNICAL_INCIDENTS`).
- Map Day-2 actions to specific target categories (omit `ALL` in
  `ComputeContactsRequest` since GCP automatically includes contacts subscribed
  to `ALL` when specific categories are queried):
  - SRE / restart / scale -> `("TECHNICAL_INCIDENTS", "TECHNICAL")`
  - Drift / policy validation / generic GitOps PR / report -> `("TECHNICAL",)`
  - FinOps / orphan cleanup -> `("BILLING", "TECHNICAL")`
  - CVE prioritization / canary patch -> `("SECURITY", "TECHNICAL")`
- `EssentialContactsResolver` protocol with `_OverrideMixin` for read-through
  project-local `manual_override` records (never mutating upstream GCP contacts),
  `InMemoryEssentialContactsResolver` (seeded across all 3 projects including
  inherited `ALL` and an `INVALID` entry), and `GcpEssentialContactsResolver`
  calling `EssentialContactsServiceClient().compute_contacts`. Exclude
  `validation_state == "INVALID"` by default (toggleable with
  `include_invalid=True`) and deduplicate emails case-insensitively.

### 4. `gke_day2_platform/finops/` (Per-Service FinOps Foundation Modules)
Create `common.py`, `__init__.py` (`EVALUATORS_BY_RESOURCE`,
`evaluate_resource`, `evaluate_snapshots`, `compute_rightsizing_totals`,
`summarize_assessments`, `PRICING_BASIS = "reference_list_estimate_usd"`), and
six dedicated service modules exporting `evaluate(snapshot, metrics=None)`:
- Canonical `compute_rightsizing_totals()` in `common.py` (`1.25x` P95 headroom,
  `100m` CPU / `128Mi` RAM floors, skipping `units <= 0`, `cpu_req <= 0`, or
  `mem_req <= 0`, threshold `>= 15%`). Reuse this helper from `gke_tools.py`.
- Align every `FinOpsAssessment` to official FinOps Foundation domains and
  capabilities: `Understand Usage & Cost` -> `Allocation` (mandatory labels
  `cost-center`, `owner`, `env`); `Optimize Usage & Cost` -> `Workload
  Optimization`, `Rate Optimization`, `Architecting & Workload Placement`, and
  `Sustainability`.
- Service modules:
  - `gke.py`: `FINOPS-GKE-001` (request rightsizing), `FINOPS-GKE-002` (HPA
    `minReplicas` when `capacity_units >= 4` and CPU P95 `< 35%`),
    `FINOPS-GKE-003` (1-yr GKE/Compute Flexible CUD when steady `>= 60%` on
    `tier-0`/`tier-1`, emitted as `publish_admin_report`), `FINOPS-GKE-004`
    (Spot node selector for `tier-2`/`non-prod`), `FINOPS-GKE-ALLOC`.
  - `cloud_run.py`: `FINOPS-RUN-001` (container vCPU/memory rightsizing),
    `FINOPS-RUN-002` (idle `min_instances >= 2` when CPU P95 `< 35%`),
    `FINOPS-RUN-003` (`cpu_always_allocated=true` while CPU P95 `< 35%` ->
    request-based `cpu_idle=true`), `FINOPS-RUN-004` (1-yr Cloud Run CUD),
    `FINOPS-RUN-ALLOC`.
  - `cloud_sql.py`: `FINOPS-SQL-001` (tier rightsizing), `FINOPS-SQL-002` (CUD
    review), `FINOPS-SQL-003` (non-prod off-hours stop / `ZONAL`),
    `FINOPS-SQL-004` (public IPv4 charge removal), `FINOPS-SQL-ALLOC`.
  - `gce.py`: `FINOPS-GCE-001` (idle VM snapshot & stop under `Sustainability`
    when CPU P95 `< 10%` and RAM P95 `< 15%` for non-`tier-0`,
    `cleanup_unattached_resource`) or `FINOPS-GCE-002` (VM rightsizing),
    `FINOPS-GCE-003` (previous-generation `n1-*`/`f1-*`/`g1-*` modernization),
    `FINOPS-GCE-004` (Compute CUD), `FINOPS-GCE-005` (Spot VM),
    `FINOPS-GCE-ALLOC`.
  - `dataproc.py`: `FINOPS-DP-001` (worker rightsizing), `FINOPS-DP-002`
    (ephemeral `idle_delete_ttl: 1800s` / Dataproc Serverless), `FINOPS-DP-003`
    (YARN autoscaling policy when `capacity_units >= 4`), `FINOPS-DP-004` (Spot
    secondary workers), `FINOPS-DP-ALLOC`.
  - `vertex_ai.py`: `FINOPS-VAI-001` (endpoint rightsizing), `FINOPS-VAI-002`
    (`minReplicaCount` / Batch Prediction when `capacity_units >= 2` and CPU
    P95 `< 35%`), `FINOPS-VAI-003` (underutilized GPU when `accelerator` is set
    and `accelerator_duty_cycle_pct < 30`), `FINOPS-VAI-004` (legacy CPU shape
    modernization), `FINOPS-VAI-005` (baseline commitment review),
    `FINOPS-VAI-ALLOC`.
- Cap combined estimated monthly savings per resource at that resource's
  estimated monthly reference cost so overlapping levers never exceed 100%, and
  sort descending by `(estimated_monthly_savings_usd, severity_rank, rule_id)`.

### 5. `gke_day2_platform/security.py`
Implement unified CVE analysis, posture baselines, recommendations, and
read-only GCP scanner connectors:
- `severity_from_cvss`, `compute_priority_score(cvss, tier, exposed, fix_avail,
  exploit_known=False)` (`cvss + tier_bonus[3.0|1.5] + exposure_bonus[2.5|0.0]
  + fix_bonus[1.0|0.0] + exploit_bonus[2.0|0.0]`), `prioritize_findings`
  (dedupes on `(project_id, resource_type, resource_name, finding_id)`), and
  `summarize_findings`.
- `build_recommendation(item)` -> `(recommendation, remediation_action,
  remediation_patch_yaml)`: unfixable findings (`fix_available=False`) produce
  compensating-control guidance and `publish_admin_report` (never auto-executed,
  even at `L3` `automatic`); posture rules and fixable `gke`/`cloud_sql`/
  `vertex_ai` CVEs map to `propose_gitops_pr` (`L1`); fixable `gce`/`dataproc`
  CVEs map to `canary_patch_deploy` (`L3`).
- `evaluate_posture_baselines(snapshots)`: `POSTURE-SQL-001` (public IPv4),
  `POSTURE-SQL-002` (backups disabled), `POSTURE-SQL-003` (TLS not enforced),
  `POSTURE-GCE-001` (Shielded VM disabled), `POSTURE-GCE-002` (external IP),
  `POSTURE-DP-001` (missing `idle_delete_ttl`), `POSTURE-DP-002` (external node
  IPs), `POSTURE-VAI-001` (`:latest` serving image tag), `POSTURE-RUN-001`
  (unauthenticated public Cloud Run ingress), `POSTURE-RUN-002` (mutable
  `:latest` Cloud Run image tag), `POSTURE-RUN-003` (default Compute Engine SA
  on Cloud Run), and `POSTURE-GKE-001` (`:latest` Deployment image tag).
- `SecurityScanner` protocol: `PostureBaselineScanner`,
  `GcpSecurityCommandCenterScanner` (`google-cloud-securitycenter>=1.48.0`,
  `SecurityCenterClient().list_findings(parent=f"projects/{project_id}/sources/-", filter='state="ACTIVE"')`),
  `GcpArtifactAnalysisScanner` (`google-cloud-containeranalysis>=2.23.0`,
  `from google.cloud.devtools import containeranalysis_v1`,
  `ContainerAnalysisClient().get_grafeas_client().list_occurrences(parent=f"projects/{project_id}", filter='kind="VULNERABILITY"')`,
  respecting requested `resource_types` when `by_image` is empty), and
  `CompositeSecurityScanner`.
- Support `--security_mode`: `memory` (baselines + CVE fixtures), `baseline`
  (baselines only, no SCC required), and `gcp` (`CompositeSecurityScanner`).

### 6. `gke_day2_platform/smoke_detector.py`
Implement pure-Python deterministic metric forecasting across all 5 services:
- `METRIC_THRESHOLDS` defining warning/critical thresholds, units, likely issue,
  recommendation, remediation action, per-metric `gcp_aligner` (`ALIGN_MEAN`
  for gauges, `ALIGN_PERCENTILE_95`/`ALIGN_PERCENTILE_99` for Cloud Run
  `DISTRIBUTION` metrics), and verified GCP Monitoring descriptor mappings
  (`kubernetes.io/container/memory/limit_utilization`,
  `run.googleapis.com/container/{memory/utilizations,cpu/utilizations}`,
  `run.googleapis.com/request_latencies`,
  `cloudsql.googleapis.com/database/{cpu/utilization,disk/utilization,network/connections}`,
  `compute.googleapis.com/instance/cpu/utilization`,
  `dataproc.googleapis.com/cluster/hdfs/storage_utilization`,
  `aiplatform.googleapis.com/prediction/online/{cpu/utilization,accelerator/duty_cycle}`).
- `linear_trend(xs, ys)` (OLS slope/hr, intercept, `r_squared`),
  `ewma_and_zscore(ys, alpha=0.35)` (fit strictly over prior window `ys[:-1]`),
  `is_accelerating(xs, ys)` (second-half positive slope `> 1.25x` first half),
  `forecast_series(series, horizon_hours=24.0)`, and `evaluate_series()`.
- Classify series into `critical_imminent`, `warning_trending`, `watch`, or
  `healthy` with composite `risk_score` (`0`–`100`) and `confidence`
  (`0.35`–`0.95`).
- `MetricSeriesProvider` protocol: `InMemoryMetricSeriesProvider` (6 sample
  trajectories spanning all 5 services: 2 `critical_imminent`, 3
  `warning_trending`, and 1 flat `healthy` VM control) and
  `GcpCloudMonitoringSeriesProvider` (`google-cloud-monitoring>=2.32.0`,
  `MetricServiceClient().list_time_series` with `300s` `ALIGN_MEAN`, reversing
  reverse-chronological points to ascending order).

### 7. `gke_day2_platform/guardrails.py` & `gke_day2_platform/store.py`
- `PolicyGate` (`guardrails.py`): `MAX_BLAST_RADIUS_RATIO = 0.20`,
  `MIN_AUTO_EXECUTION_CONFIDENCE = 0.85`, immutable `ACTION_MIN_LEVEL` (unknown
  actions default to `L3_BOUNDED`), immutable `_MUTATING_TOOL_MIN_LEVEL`
  (`propose_gitops_pull_request: L1_PR_COPILOT`,
  `execute_assisted_restart: L2_ASSISTED`,
  `propose_canary_patch_plan: L3_BOUNDED`), task-scoped
  `override_execution_mode(mode)` using `contextvars.ContextVar`,
  `evaluate_action` (`AUTONOMY_INSUFFICIENT`, `BLAST_RADIUS_EXCEEDED`,
  `DRY_RUN_REQUIRED`, `TIER0_HUMAN_APPROVAL_REQUIRED`), `decide_disposition`
  (downgrading blocked, low-confidence, or unapproved `tier-0` items under
  `automatic` to `notification_only`), `record_audit` logging `Day2Audit` with
  `sorted(args.keys())` only, and ADK `before_tool_callback`.
- `PlatformStateStore` protocol and newest-first `InMemoryStateStore`
  (`store.py`) seeded with example `admin`, `operator`, and `viewer` users,
  plus `new_id`, `utc_now_iso`, and `serialize_dataclass`.

### 8. `gke_day2_platform/gke_tools.py` & `gke_day2_platform/agents.py`
- `GkeDay2Toolset` (`gke_tools.py`): inject `ClusterDataSource`, `PolicyGate`,
  `AdminNotifier`, `EssentialContactsResolver`, `CloudResourceDataSource`,
  `ProjectScopeResolver`, `SecurityScanner`, `security_mode`,
  `MetricSeriesProvider`, `telemetry_mode`, and `default_project_id`. Expose
  22 public methods covering scope/inventory, drift, SRE metrics/logs/rollouts,
  `evaluate_scope_finops`, `analyze_finops_rightsizing`, `run_smoke_detector`,
  `evaluate_scope_security`, `prioritize_reachable_cves`,
  `list_project_essential_contacts`, `validate_change_against_policy`,
  `propose_gitops_pull_request` (forwarding `human_approved`, recording
  `status="pr_proposed"` in `proposed_prs`), `propose_canary_patch_plan`
  (recording `status="canary_plan_recorded"` in `scheduled_patches`),
  `publish_admin_report` (`simulated_dry_run` | `sent` | `no_contacts_found`),
  and `dispatch_recommendation` (always routing `publish_admin_report` and
  unimplemented executors such as `assisted_scale` and
  `cleanup_unattached_resource` cleanly to `notification_only`).
- `build_day2_platform_agent()` (`agents.py`): attach `before_tool_callback` to
  every `LlmAgent`. `day2_orchestrator` (`Flash`) delegates to:
  1. `sre_triage_pipeline` (`SequentialAgent`: `ParallelAgent` of Flash metrics,
     logs, and rollouts readers -> `Pro` root-cause synthesizer)
  2. `smoke_detector_agent` (`Pro`, calling `run_smoke_detector` and passing
     `TECHNICAL_INCIDENTS,TECHNICAL`)
  3. `drift_iac_loop` (`LoopAgent`, `max_iterations=3`: `Pro` patch generator ->
     `Flash` policy validator with `exit_loop`)
  4. `finops_pipeline` (`SequentialAgent`: `Flash` FinOps Foundation analyzer ->
     `Flash` proposer passing `BILLING,TECHNICAL`)
  5. `secops_cve_agent` (`Pro`, attaching `propose_canary_patch_plan` and
     passing `SECURITY,TECHNICAL`)

### 9. `gke_day2_platform/auth.py`, `gke_day2_platform/server.py` & `gke_day2_platform/web/`
- `auth.py`: implement `GoogleAuthVerifier` verifying Google Cloud IAP JWT
  assertions (`X-Goog-IAP-JWT-Assertion` against
  `https://www.gstatic.com/iap/verify/public_key`, issuer
  `https://cloud.google.com/iap`, and `IAP_EXPECTED_AUDIENCE` /
  `IAP_PROJECT_NUMBER`), Google OIDC Bearer tokens (for Scheduler/PubSub), and
  `iap_strict` / `iap_header` / `dev` modes (rejecting bare spoofed
  `X-Goog-Authenticated-User-Email` headers in `iap_strict`).
- CLI flags: `--mode` (`cli` | `server`), `--autonomy_level` (`L0`–`L3`),
  `--execution_mode` (`dry_run` | `notification_only` | `automatic`),
  `--scope_type` (`single_project` | `multi_project` | `folder` | `organization`),
  `--target_project_ids`, `--folder_id`, `--organization_id`, `--resource_types`,
  `--cluster_mode` (`memory` | `gke`), `--inventory_mode` (`memory` | `gcp`),
  `--contacts_mode` (`memory` | `gcp`), `--security_mode` (`memory` |
  `baseline` | `gcp`), `--telemetry_mode` (`memory` | `gcp`),
  `--default_project_id` (fallback `GOOGLE_CLOUD_PROJECT`), `--dev_user_email`
  (default `""`; fail closed with HTTP 401), `--auth_mode` (`iap_strict` |
  `iap_header` | `dev`), `--iap_expected_audience`, `--iap_project_number`,
  `--oidc_expected_audience`, `--allowed_oidc_emails`, `--bootstrap_admin_email`,
  `--invoker_sa_email`, `--auto_provision_iap_viewer`, `--public_lb_enabled`,
  `--prompt`, `--port` (default `$PORT` or `8080`). Forward all backend mode
  flags in both `server` and `cli` execution branches.
- Fail-closed RBAC backed by `GoogleAuthVerifier`, checking active user status,
  role (`viewer` / `operator` / `admin`), and non-admin `assigned_projects`.
- REST endpoints: `GET /`, `/static/styles.css`, `/static/app.js`,
  `GET /healthz`, `GET /v1/auth/session`, `GET /v1/me`, `GET/PATCH /v1/settings`,
  `GET /v1/scope/preview`,
  `GET /v1/projects` (accepting optional `?organization_id=&folder_id=` to
  discover active org/folder projects and return `selected_project_ids` plus
  per-project `selected` booleans, enforcing non-admin `assigned_projects`),
  `GET /v1/resources`, `GET /v1/security/summary`, `GET /v1/finops/summary`,
  `GET /v1/smoke-detector/forecast`,
  `GET/POST /v1/projects/{project_id}/contacts`,
  `DELETE /v1/projects/{project_id}/contacts/{email}`,
  `GET/POST /v1/processes` (`full_audit`, `sre_triage`, `smoke_detector`,
  `drift_check`, `finops`, `secops`, optional `horizon_hours`),
  `POST /v1/processes/{run_id}/cancel`, `GET /v1/reports`,
  `GET /v1/reports/{id}`, `GET /v1/reports/{id}/export?format=md|json`,
  `POST /v1/reports/{id}/resend` (HTTP 409 in `dry_run`), `GET /v1/results`,
  `GET /v1/audit`, `GET /v1/remediations`,
  `POST /v1/remediations/{id}/{approve,execute,reject}` (HTTP 409 for live
  execute while global mode is `dry_run`), `GET/POST /v1/users`,
  `PATCH/DELETE /v1/users/{id}` (HTTP 409 on self-delete), `POST /v1/day2/run`,
  `POST /v1/day2/pubsub`.
- Zero-CDN 7-tab static console using safe DOM APIs (`createElement`,
  `textContent`, and `createElementNS` for inline SVG sparklines—never
  `innerHTML` with API data), Google IAP auth badge, **Switch Google Account**
  (`/_gcp_iap/clear_login_cookie`), and auth gate card (`#auth-gate-card`): **Overview & Setup** (with an **Organization
  Projects Included in Solution** picker featuring GCP Organization ID + Load
  Org Projects, live filter, Select All/Clear, selected counter, and checkboxes
  selecting which organization projects belong to the solution, plus a dropdown
  for Default GCP Project), **Processes** (with project checkboxes for
  multi-project runs and target project preview), **FinOps (Foundation)**
  (reference cost/savings KPIs, allocation compliance %, capability chips,
  service filter, Run & Dispatch), **Smoke Detector** (imminent/warning/watch/
  monitored KPIs, horizon selector, include-healthy toggle, inline SVG
  sparklines, Run & Dispatch Alerts), **Reports & Results** (including `posture`
  and `smoke_detector` filters and recommendation detail), **Remediations**
  (summary + recommendation and manual controls), and **Users & Essential
  Contacts**.

### 10. Policy, Terraform, Pipelines, CI, Tests & Docs
- `policies/day2_guardrails.rego`: OPA v1 (`:=` defaults, `if`/`contains`),
  validating `supported_resource_types`, per-action `action_min_level`,
  blast-radius cap `0.20`, confidence `0.85`, GKE resource limits, Tier-0
  approval lock, and `DRY_RUN` / `NOTIFICATION_ONLY` / `EXECUTE` dispositions.
- `terraform/`: do NOT use any default GCP service account (Compute Engine
  default SA or legacy Cloud Build SA) and do NOT require `gke_cluster_name` or
  `TARGET_GKE_CLUSTER`. Provision three dedicated user-managed SAs:
  `day2-adk-builder` (with `roles/logging.logWriter`, `roles/storage.objectViewer`,
  `roles/artifactregistry.writer`, `roles/run.admin`, and
  `roles/iam.serviceAccountUser` scoped strictly on `day2-adk-observer`,
  exported as `builder_service_account` and `builder_service_account_resource`
  for `gcloud builds submit --service-account`), `day2-adk-observer` (read-only
  viewer roles across `container`, `run`, `cloudsql`, `compute`, `dataproc`,
  `aiplatform`, `cloudasset`, `monitoring`, `logging`, `essentialcontacts`,
  `securitycenter.findingsViewer`, `containeranalysis.occurrences.viewer` for
  the host project, conditionally for extra `target_project_ids`, conditionally
  on `folders/${var.folder_id}` plus `roles/resourcemanager.folderViewer`, and
  conditionally at the org root plus `roles/resourcemanager.organizationViewer`),
  and `day2-adk-invoker` (`roles/run.invoker`). Expose the public UI via a
  Global External HTTPS Application Load Balancer (`EXTERNAL_MANAGED`) +
  Serverless NEG + Google Cloud IAP (`enable_public_lb = true`, managed SSL
  cert, HTTP-to-HTTPS redirect, `roles/iap.httpsResourceAccessor`, and
  `roles/run.invoker` for `service-<PROJECT_NUMBER>@gcp-sa-iap.iam.gserviceaccount.com`)
  while locking Cloud Run ingress to `INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`
  (never exposing `*.run.app` directly). Set `GOOGLE_GENAI_USE_VERTEXAI = "true"`,
  validate and pass `scope_type`, `target_project_ids`, `folder_id`,
  `organization_id`, `resource_types`, `autonomy_level`, `execution_mode`,
  `cluster_mode`, `inventory_mode`, `contacts_mode`, `security_mode`,
  `telemetry_mode`, `auth_mode`, `bootstrap_admin_email`, and
  `auto_provision_iap_viewer` to Cloud Run v2, point Pub/Sub push to
  `/v1/day2/pubsub`, and pin the daily Cloud Scheduler audit payload to
  `execution_mode = "notification_only"`.
- `pipelines/` & CI: slim Python 3.12 `Dockerfile` copying all of
  `gke_day2_platform/`; split `cloudbuild-build.yaml` (initial build/push before
  full `terraform apply`) from `cloudbuild-deploy.yaml` (subsequent redeploys
  using `--args=^##^...`, `--service-account`, `--no-allow-unauthenticated`,
  `--update-env-vars`, and `options.logging: CLOUD_LOGGING_ONLY`), plus
  `cloudbuild-day2-audit.yaml`, `.gcloudignore`, `.dockerignore`, `.gitignore`,
  and `.github/workflows/day2-ci.yml` (`pytest`, `opa check`, `terraform fmt` /
  `validate`).
- `tests/`: cover `PolicyGate` actions, 3-mode disposition, per-tool
  `before_tool_callback` (`L1` PR and `L3` canary plan), `ContextVar` scoping,
  Essential Contacts filtering, 3-mode security dispatch (including approved
  `tier-0` PR, `L3` canary plan, and unfixable CVE routing), all 5 FinOps
  Foundation service evaluators (including idle GCE VM, underutilized GPU, and
  capped savings), Smoke Detector trend/spike/healthy forecasting, 5-branch ADK
  wiring, org-wide contact isolation, RBAC (`401`/`403`), and FastAPI endpoints,
  plus `auth_and_lb_test.py` (`iap_strict` spoofed header rejection, IAP JWT &
  OIDC verification, `bootstrap_admin_emails`, `auto_provision_iap_viewer`,
  `/v1/auth/session`, `/v1/day2/pubsub`).
- Docs: include `README.md`, `PROMPT.md`, `SPEC.md`, `DEPLOYMENT_GUIDE.md`, and
  `MODULES_GUIDE.md` explaining the solution's purpose and every file/module.

### Verification Before Finishing
1. Run `pytest -v tests/`.
2. Run `opa check policies/day2_guardrails.rego`.
3. Run `terraform -chdir=terraform fmt -check && terraform -chdir=terraform init -backend=false && terraform -chdir=terraform validate`.
4. List remaining production hardening items honestly (persistent Cloud
   SQL/Firestore `PlatformStateStore`, Pub/Sub + email fan-out delivery worker,
   Cloud Billing BigQuery FOCUS export actuals replacing
   `reference_list_estimate_usd`, live point-in-time P95 snapshot metrics,
   external Git PR / Cloud Deploy / OS Patch / scaler executors replacing
   in-memory ledgers, and Cloud Run-to-GKE ADC auth).
```
