# Solution & Modules Guide: Multi-Service GCP Day-2 Agentic Engineering Platform (`v0.11.2`)

This document explains **why** the platform exists, **how** its layers fit together, and the exact **purpose, inputs, outputs, GCP integrations, and extension seams** of every module and file in the repository.

---

## 1. Purpose of the Solution

Day-1 automation (Terraform, IaC modules, and CI/CD pipelines) creates cloud infrastructure consistently, while **Day-2 operations** consume most of the long-term engineering effort and outage risk: diagnosing multi-signal incidents, detecting manual configuration drift, governing cloud spend, triaging vulnerabilities, and spotting resource exhaustion before users feel an outage.

This solution overlays a **brownfield-first, non-invasive agentic control plane** onto existing Google Cloud environments—without rewriting applications or replacing Day-1 pipelines. It provides:

1. **Multi-Scope Coverage:** Evaluates a single GCP project (`single_project`), an explicit list of projects (`multi_project`), a GCP folder (`folder`), or an entire GCP organization (`organization`) including projects nested inside sub-folders.
2. **Six Covered GCP Services (Auto-Discovered — No GKE Cluster Required at Deploy Time):** Applies unified operational, FinOps, security, and forecasting checks across **GKE** (`gke`), **Cloud Run** (`cloud_run`), **Cloud SQL** (`cloud_sql`), **Compute Engine** (`gce`), **Cloud Dataproc** (`dataproc`), and **Vertex AI Endpoints** (`vertex_ai`). Under `inventory_mode = "gcp"`, Cloud Asset Inventory v1 discovers all six resource types automatically across the selected scope without asking for any GKE cluster name during installation.
3. **Per-Service FinOps Foundation Assessments:** Evaluates each service through its own dedicated Python module aligned to the FinOps Foundation Framework (`Allocation`, `Workload Optimization`, `Rate Optimization`, `Architecting & Workload Placement`, and `Sustainability`).
4. **Predictive Issue Forecasting ("Smoke Detector"):** Analyzes chronological metric trends, abrupt EWMA anomalies, and slope acceleration to predict emerging exhaustion or latency SLO breaches before static pages trigger.
5. **CVE & Security Posture Analysis:** Combines 12 deterministic asset baseline checks with optional live Security Command Center v1 and Artifact Analysis scans, ranking findings with exploit-aware scoring and pairing each with actionable remediation text and YAML patch templates.
6. **Three Canonical Operating Modes under Bounded Autonomy (`L0`–`L3`):**
   - `dry_run` — Evaluates findings and resolves notification recipients with **zero mutations and zero outbound alerts** (`simulated_dry_run`).
   - `notification_only` *(Reporting, default)* — Read-only analysis; routes structured per-project reports to verified **Google Cloud Essential Contacts** matching the finding's `NotificationCategory`, queueing candidate fixes for human review.
   - `automatic` — Executes policy-approved, high-confidence (`>= 0.85`), bounded (`target_ratio <= 0.20`) actions gated by autonomy level (`L1+` GitOps PR proposals, `L3` canary patch plans) and mandatory `tier-0` human approval. Everything else—including unfixable CVEs and CUD financial-commitment advisories—automatically downgrades to `notification_only`.
7. **Public HTTPS Management Console Behind External Load Balancer + Google Cloud IAP:** Zero-CDN static web UI served via FastAPI (`/`), exposed publicly through a **Global External HTTPS Application Load Balancer** + **Serverless NEG** + **Identity-Aware Proxy (IAP)** while keeping Cloud Run ingress locked to `INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`. Includes cryptographic IAP JWT & Google OIDC verification (`auth.py`), fail-closed RBAC (`viewer`, `operator`, `admin`), Google account session indicator / account switch (`/_gcp_iap/clear_login_cookie`), project-level access enforcement, report inspection/export/resend, FinOps and Smoke Detector dashboards, and manual remediation Approve / Dry Run / Execute / Reject workflows.

---

## 2. How the Layers Connect

```mermaid
flowchart TB
  subgraph Entry["Entrypoints, Edge Auth & Presentation"]
    LB["Global External HTTPS LB + IAP\n(Serverless NEG -> Cloud Run\nINGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER)"]
    Web["gke_day2_platform/web/\nindex.html · styles.css · app.js\n(7-tab zero-CDN console)"]
    Auth["gke_day2_platform/auth.py\nGoogleAuthVerifier (IAP JWT + OIDC)"]
    Server["gke_day2_platform/server.py\nFastAPI REST API · RBAC · CLI · workflow runner"]
    LB --> Web --> Server
    Server --> Auth
  end

  subgraph Control["Orchestration, Tooling & Governance"]
    Agents["gke_day2_platform/agents.py\nday2_orchestrator (Flash)\n• sre_triage_pipeline\n• smoke_detector_agent\n• drift_iac_loop\n• finops_pipeline\n• secops_cve_agent"]
    Gate["gke_day2_platform/guardrails.py\nPolicyGate (L0–L3) · ContextVar mode\nbefore_tool_callback · Day2Audit"]
    Tools["gke_day2_platform/gke_tools.py\nGkeDay2Toolset (22 public methods)\nClusterDataSource · AdminNotifier"]
    Store["gke_day2_platform/store.py\nPlatformStateStore / InMemoryStateStore"]
    Server --> Agents & Tools & Store
    Agents --> Gate --> Tools
  end

  subgraph Domain["Specialized Analysis & Discovery Modules"]
    Resources["cloud_resources.py\nScope & CAI v1 inventory"]
    Contacts["contacts.py\nEssential Contacts v1 +\nlocal overrides"]
    FinOps["finops/\n__init__ · common\ngke · cloud_run · cloud_sql\ngce · dataproc · vertex_ai"]
    Sec["security.py\nPosture baselines · SCC v1\nArtifact Analysis"]
    Smoke["smoke_detector.py\nOLS trend · EWMA z-score\nCloud Monitoring v3"]
    Models["models.py\nShared enums, dataclasses & TypedDicts"]
    Tools --> Resources & Contacts & FinOps & Sec & Smoke
  end

  subgraph Infra["Policy, IaC, CI/CD & Tests"]
    Rego["policies/day2_guardrails.rego"]
    TF["terraform/*.tf"]
    CB["pipelines/Dockerfile & cloudbuild-*.yaml"]
    CI[".github/workflows/day2-ci.yml"]
    Tests["tests/*_test.py"]
  end
```

### Independent Runtime Backend Flags
Each external GCP dependency is isolated behind a Python `Protocol` so teams can deploy safely with offline fixtures first and enable live APIs one layer at a time:

| Flag / Terraform Variable | Values | Default | Controlled Module | Live GCP API & IAM Role |
| :--- | :--- | :--- | :--- | :--- |
| `--cluster_mode` | `memory`, `gke` | `memory` | `gke_tools.py` | Kubernetes API (`roles/container.viewer`) |
| `--inventory_mode` | `memory`, `gcp` | `memory` | `cloud_resources.py` | Cloud Asset Inventory v1 (`roles/cloudasset.viewer` + per-service viewers including `roles/container.viewer` and `roles/run.viewer`; `roles/resourcemanager.folderViewer` for folder scope; `roles/resourcemanager.organizationViewer` for org scope) |
| `--contacts_mode` | `memory`, `gcp` | `memory` *(TF: `gcp`)* | `contacts.py` | Essential Contacts API v1 (`roles/essentialcontacts.viewer`) |
| `--security_mode` | `memory`, `baseline`, `gcp` | `memory` | `security.py` | Security Command Center v1 (`roles/securitycenter.findingsViewer`) & Artifact Analysis (`roles/containeranalysis.occurrences.viewer`) |
| `--telemetry_mode` | `memory`, `gcp` | `memory` | `smoke_detector.py` | Cloud Monitoring v3 (`roles/monitoring.viewer`) |
| `--auth_mode` | `iap_strict`, `iap_header`, `dev` | `iap_header` *(TF LB: `iap_strict`)* | `auth.py` / `server.py` | Google Cloud IAP (`X-Goog-IAP-JWT-Assertion`) & Google OIDC (`Authorization: Bearer`) |

---

## 3. Master File Catalog (49 Repository Files)

| Path | Layer | Role / Purpose |
| :--- | :--- | :--- |
| `gke_day2_platform/__init__.py` | Core package | Marks `gke_day2_platform` as an importable Python package. |
| `gke_day2_platform/models.py` | Core contracts | Single source of truth for enums (`ScopeType`, `ResourceType`, `AuthMode`, etc.), frozen dataclasses (`AuthenticatedIdentity`, etc.), and JSON-serializable `TypedDict` payloads. |
| `gke_day2_platform/auth.py` | Authentication | `GoogleAuthVerifier` verifying Google Cloud IAP JWT assertions (`X-Goog-IAP-JWT-Assertion`), Google OIDC Bearer tokens (Scheduler/PubSub), and `iap_strict` / `iap_header` / `dev` modes. |
| `gke_day2_platform/store.py` | Persistence | `PlatformStateStore` protocol and `InMemoryStateStore` holding users, runs, findings, reports, and remediations. |
| `gke_day2_platform/cloud_resources.py` | Discovery | Expands `single_project` / `multi_project` / `folder` / `organization` scope and reads unified snapshots across all 6 services via Cloud Asset Inventory v1 (or memory fixtures). |
| `gke_day2_platform/contacts.py` | Audience routing | Resolves verified, inherited per-project recipients from Essential Contacts API v1 plus local manual overrides. |
| `gke_day2_platform/finops/__init__.py` | FinOps package | Registry (`EVALUATORS_BY_RESOURCE`) dispatching each snapshot to its dedicated service evaluator and re-exporting shared helpers. |
| `gke_day2_platform/finops/common.py` | FinOps shared | Canonical FinOps Foundation domain/capability constants, `1.25x` P95 rightsizing math, reference USD cost estimators, double-count savings cap, and shared builders (allocation, rightsizing, CUD, Spot). |
| `gke_day2_platform/finops/gke.py` | FinOps service | GKE Deployment evaluator (requests rightsizing, HPA `minReplicas`, CUD, Spot node pool, allocation labels). |
| `gke_day2_platform/finops/cloud_run.py` | FinOps service | Cloud Run evaluator (container vCPU/memory rightsizing, warm `min_instances` reduction, request-based `cpu_idle` billing, CUD, allocation labels). |
| `gke_day2_platform/finops/cloud_sql.py` | FinOps service | Cloud SQL evaluator (tier rightsizing, CUD, non-prod off-hours stop / `ZONAL`, public IPv4 cost removal, allocation labels). |
| `gke_day2_platform/finops/gce.py` | FinOps service | Compute Engine evaluator (idle VM reclamation, VM rightsizing, legacy family modernization, CUD, Spot VM, allocation labels). |
| `gke_day2_platform/finops/dataproc.py` | FinOps service | Cloud Dataproc evaluator (worker rightsizing, ephemeral `idle_delete_ttl` / Serverless, YARN autoscaling, Spot secondary workers, allocation labels). |
| `gke_day2_platform/finops/vertex_ai.py` | FinOps service | Vertex AI Endpoint evaluator (machine rightsizing, `minReplicaCount` / Batch Prediction, GPU accelerator duty cycle, legacy CPU shape, CUD, allocation labels). |
| `gke_day2_platform/security.py` | SecOps engine | 12 deterministic posture baseline rules (across all 6 services), exploit-aware priority scoring, recommendation & YAML patch builder, plus read-only SCC v1 and Artifact Analysis connectors. |
| `gke_day2_platform/smoke_detector.py` | Forecasting engine | Pure-Python OLS trend time-to-breach, prior-window EWMA z-score, and acceleration forecasting plus Cloud Monitoring v3 `ListTimeSeries` reader. |
| `gke_day2_platform/guardrails.py` | Governance | `PolicyGate` enforcing `L0`–`L3` levels, blast-radius cap, dry-run lock, `tier-0` approval, task-scoped `ContextVar` mode override, `Day2Audit` logging, and ADK `before_tool_callback`. |
| `gke_day2_platform/gke_tools.py` | Tool layer | `GkeDay2Toolset` exposing 22 typed methods shared by ADK agents and FastAPI endpoints, plus `ClusterDataSource` and `AdminNotifier` protocols/implementations. |
| `gke_day2_platform/agents.py` | Multi-agent graph | `build_day2_platform_agent()` constructing `day2_orchestrator` and 5 sub-agents/pipelines with Gemini Flash/Pro model tiering. |
| `gke_day2_platform/server.py` | Runtime & API | Hybrid `absl.app` CLI runner and FastAPI HTTP server with `GoogleAuthVerifier` (`iap_strict` IAP JWT / OIDC verification), RBAC, `/v1/auth/session`, `/v1/day2/pubsub`, `/v1/processes/{run_id}/report.pdf`, deterministic workflow runner, and static UI routes. |
| `gke_day2_platform/pdf_report.py` | Executive & SRE PDF | Generates multi-page C-Level Executive & SRE Lead PDF run reports via ReportLab (KPI callouts, risk posture, domain/project tables, prioritized findings register, remediation/patch queue, and governance metadata). |
| `gke_day2_platform/web/index.html` | Web console | Zero-CDN 7-tab management console markup with Google IAP session badge, account switch link, and auth gate card. |
| `gke_day2_platform/web/styles.css` | Web console | Minimal responsive styling for KPI cards, tables, mode/status badges, auth gate banner, capability pill rows, and inline SVG sparklines. |
| `gke_day2_platform/web/app.js` | Web console | Vanilla JS API client checking `/v1/auth/session` and constructing all DOM nodes with `document.createElement` / `textContent` and `createElementNS` (never `innerHTML` for API data). |
| `policies/day2_guardrails.rego` | Policy as Code | OPA v1 Rego policy mirroring `guardrails.py` (supported resource types, per-action autonomy tier, blast radius, Tier-0 lock, and 3-mode dispositions). |
| `firestore.rules` | Database Security | Deny-all client Firestore Security Rules (`allow read, write: if false`) ensuring only server-side IAM (`day2-adk-observer` with `roles/datastore.user`) can access Firestore. |
| `terraform/main.tf` | IaC | Provisions Artifact Registry, **three dedicated user-managed SAs** (`day2-adk-builder`, `day2-adk-observer`, `day2-adk-invoker`), Pub/Sub topics & push subscription (`/v1/day2/pubsub`), Cloud Run v2 runtime (`INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`), **Global External HTTPS Application Load Balancer + Serverless NEG + Google Cloud IAP**, and daily `notification_only` Cloud Scheduler job. |
| `terraform/variables.tf` | IaC | Input variables and validation blocks (`scope_type`, `resource_types`, `autonomy_level`, `execution_mode`, `enable_public_lb`, `ui_domain`, `iap_allowed_members`, `auth_mode`, `bootstrap_admin_email`, `auto_provision_iap_viewer`, etc.). |
| `terraform/outputs.tf` | IaC | Exports `public_ui_url`, `public_lb_ip`, `ui_domain`, `iap_backend_service_name`, `iap_expected_audience`, `iap_service_agent`, `runtime_url`, `builder_service_account`, `builder_service_account_resource`, `observer_service_account`, `events_topic`, and `admin_reports_topic`. |
| `terraform/terraform.tfvars.example` | IaC example | Starting variable file configured for a safe `single_project` + `L0` + `dry_run` + `memory` + External LB/IAP first deploy. |
| `pipelines/Dockerfile` | Container build | Slim Python 3.12 container copying `requirements.txt` and the full `gke_day2_platform/` package, launching `python -m gke_day2_platform.server`. |
| `pipelines/cloudbuild-build.yaml` | CI/CD build | Initial pipeline (OPA check + Docker build + Artifact Registry push) used before full `terraform apply` to prevent Cloud Run `Error 409` conflicts. |
| `pipelines/cloudbuild-deploy.yaml` | CI/CD deploy | Subsequent redeploy pipeline rebuilding/pushing the image and running `gcloud run services update --image=...` to preserve all Terraform-managed args, env vars, ingress, and service account. |
| `scripts/deploy.sh` | Deploy automation | Cloud Shell-hardened CLI helper for `--check` preflight verification, `--app` fast redeploys, automatic staging bucket + builder IAM setup, `--infra`/`--full` Terraform (`-parallelism=1`), and `--rollback`. |
| `pipelines/cloudbuild-day2-audit.yaml` | Scheduled audit | Optional Cloud Build job that invokes `POST /v1/day2/run` in `notification_only` mode with an OIDC identity token. |
| `.github/workflows/day2-ci.yml` | PR CI | GitHub Actions workflow running `pytest -v tests/`, `opa check`, `terraform fmt -check`, and `terraform validate`. |
| `requirements.txt` | Dependencies | Pinned minimum Python package versions (`google-adk`, `google-genai`, `google-auth`, Cloud SDKs for Asset Inventory, Essential Contacts, SCC v1, Artifact Analysis, and Monitoring v3, `fastapi`, `uvicorn`, `pydantic`, `absl-py`, `immutabledict`, `kubernetes`). |
| `tests/guardrails_test.py` | Unit tests | Tests `PolicyGate.evaluate_action`, `decide_disposition` across all 3 modes, `before_tool_callback` per-tool minimum levels (including `L3` canary plans), and `override_execution_mode` scoping. |
| `tests/agents_and_tools_test.py` | Unit tests | End-to-end offline tests covering Essential Contacts filtering, 3-mode dispatch, GKE/multi-service drift/FinOps/security, all 6 FinOps Foundation modules, Smoke Detector trend/spike/healthy behavior, ADK hierarchy wiring, org-wide contact isolation, RBAC (`401`/`403`), and FastAPI endpoints. |
| `tests/auth_and_lb_test.py` | Unit tests | Tests `GoogleAuthVerifier` (`iap_strict` spoofed-header rejection, IAP JWT issuer/audience verification, Google OIDC Bearer verification), `bootstrap_admin_emails`, `auto_provision_iap_viewer`, `/v1/auth/session`, and `/v1/day2/pubsub`. |
| `.gcloudignore` | Packaging hygiene | Keeps `.venv/`, `.terraform/`, git files, and caches out of Cloud Build uploads while guaranteeing `pipelines/Dockerfile` and source folders are uploaded. |
| `.dockerignore` | Container hygiene | Keeps local state, tests, docs, and Terraform files out of the Docker build context. |
| `.gitignore` | VCS hygiene | Prevents committing secrets/local state (`terraform.tfvars`, `*.tfstate`, `tfplan`, `.venv/`, `__pycache__/`). |
| `README.md` | Documentation | Repository landing page with quick overview and documentation links. |
| `PROMPT.md` | Documentation | Self-contained verbatim build prompt to recreate the full `v0.8.0` platform from scratch. |
| `SPEC.md` | Documentation | Technical specification covering architecture, formulas, rule tables, REST/RBAC contracts, rollout plan, KPIs, and production hardening backlog. |
| `DEPLOYMENT_GUIDE.md` | Documentation | Step-by-step bootstrap order, IAM setup, Terraform & Cloud Build commands, CLI flag reference, kill switch, troubleshooting, and teardown. |
| `REDEPLOY_GUIDE.md` | Documentation | Step-by-step upgrade & redeployment playbook (code/UI-only, Terraform-only, full release upgrades, verification, and Cloud Run rollback). |
| `MODULES_GUIDE.md` | Documentation | This file—solution purpose, module-by-module guide, data flows, and extension seams. |

*(In Google Drive / GitHub, `gke-day2-platform.tar.gz` bundles the repository files with exact filenames and dotfiles preserved.)*

---

## 4. Detailed Module-by-Module Explanation

### 4.1 Core Control Plane & Contracts

#### `gke_day2_platform/models.py`
- **Purpose:** Defines every shared enum, immutable record (`@dataclasses.dataclass(frozen=True)`), and JSON-ready `TypedDict` contract so modules communicate with strict typing and no circular dependencies.
- **Key Enums:** `ScopeType` (`single_project`, `multi_project`, `folder`, `organization`), `ResourceType` (`gke`, `cloud_run`, `cloud_sql`, `gce`, `dataproc`, `vertex_ai`), `AutonomyLevel` (`L0_OBSERVER=0`..`L3_BOUNDED=3`), `ExecutionMode` (`dry_run`, `notification_only`, `automatic`), `RecommendationDisposition` (`dry_run`, `notification_only`, `execute`), `ServiceTier` (`tier-0`, `tier-1`, `tier-2`, `non-prod`), `UserRole` (`viewer`, `operator`, `admin`), `AuthMode` (`iap_strict`, `iap_header`, `dev`), `ProcessStatus`, and `RemediationStatus`.
- **Key Records:** `EvaluationScope`, `CloudResourceSnapshot` (common normalized representation of all 6 GCP services), `AuthenticatedIdentity`, `GkeDeploymentSnapshot`, `ResourceDriftFinding`, `ResourceFinOpsRecommendation`, `FinOpsAssessment`, `MetricSeries`, `SmokeDetectorForecast`, `PrioritizedSecurityFinding`, `EssentialContact`, `PlatformSettings`, `ConsoleUser`, `ProcessRun`, `FindingRecord`, `RemediationRecord`, `PolicyDecision`, `RecommendationDecision`, and `AuditRecord`.
- **Key Report Dicts:** `ScopeResolutionReport`, `CloudResourceListReport`, `ScopeFinOpsReport`, `ScopeForecastReport`, `ScopeSecurityReport`, `ProjectContactsReport`, `AdminReportDict`, `RecommendationDispatchDict`, `PrProposalDict`, and `PatchPlanDict`.

#### `gke_day2_platform/store.py`
- **Purpose:** Persists control-plane records needed by the REST API and web UI.
- **Key Symbols:** `PlatformStateStore` protocol, `InMemoryStateStore` (seeded with sample `admin@example.com`, `operator@example.com`, and `viewer@example.com` records), `new_id()`, `utc_now_iso()`, and `serialize_dataclass()`.
- **Behavior Detail:** `list_processes()`, `list_findings()`, `list_reports()`, and `list_remediations()` return entries newest-first (reverse insertion order) and support project, service, category, status, disposition, and text filtering.
- **Extension Seam:** Implement `PlatformStateStore` backed by Cloud SQL (PostgreSQL) or Firestore and pass it into `build_fastapi_app(state_store=...)`.

---

### 4.2 Discovery & Audience Resolution

#### `gke_day2_platform/cloud_resources.py`
- **Purpose:** Resolves which GCP projects are in scope and loads unified `CloudResourceSnapshot` inventory for non-GKE services (`cloud_sql`, `gce`, `dataproc`, `vertex_ai`).
- **Key Symbols:**
  - `normalize_organization_id()`, `validate_scope()`, and `parse_resource_types()`.
  - `ProjectScopeResolver` protocol, `InMemoryProjectScopeResolver` (3 sample projects across sample org `123456789012`), and `GcpProjectScopeResolver` calling Cloud Asset Inventory v1 `AssetServiceClient().search_all_resources` with `scope="organizations/{org_id}"`, `asset_types=["cloudresourcemanager.googleapis.com/Project"]`, and `query="state:ACTIVE"` (reads `additional_attributes["projectId"]` so folder-nested projects are discovered recursively).
  - `CloudResourceDataSource` protocol, `InMemoryCloudResourceDataSource` (deterministic snapshots and seeded CVE fixtures including exploited `CVE-2026-4305` and unfixable `CVE-2026-4507`), and `GcpCloudAssetDataSource` querying `sqladmin.googleapis.com/Instance`, `compute.googleapis.com/Instance`, `dataproc.googleapis.com/Cluster`, and `aiplatform.googleapis.com/Endpoint`.
- **Note:** In live `gcp` mode, `GcpCloudAssetDataSource` populates asset inventory and config/labels; its point-in-time `get_resource_metrics()` returns a `cloud_monitoring_stub` dictionary, and `get_resource_logs()` / `get_resource_changes()` / `get_security_findings()` return empty tuples (live security findings come from `security.py` and live metric time series come from `smoke_detector.py`).

#### `gke_day2_platform/contacts.py`
- **Purpose:** Dynamically determines **who should receive each project's reports** using Google Cloud Essential Contacts API v1 without duplicating distribution lists manually or mutating upstream GCP contacts.
- **Key Symbols:** `EssentialContactsResolver` protocol, `InMemoryEssentialContactsResolver`, `GcpEssentialContactsResolver`, `normalize_categories()`, and `categories_for_action()`.
- **Important Rules:**
  - Accepts only official `NotificationCategory` names (`ALL`, `SUSPENSION`, `SECURITY`, `TECHNICAL`, `BILLING`, `LEGAL`, `PRODUCT_UPDATES`, `TECHNICAL_INCIDENTS`).
  - Queries `ComputeContactsRequest(parent=f"projects/{project_id}", notification_categories=...)` so contacts inherited from parent folders or the organization are included automatically.
  - Excludes `INVALID` contacts by default (inspectable via `?include_invalid=true`), deduplicates emails case-insensitively while merging categories, and overlays admin-managed project-local `manual_override` records (`_OverrideMixin`).
  - Never fabricates a fallback email if a project has zero valid contacts (instead the report is stored as `delivery_status = "no_contacts_found"`).

---

### 4.3 Per-Service FinOps Foundation Package (`gke_day2_platform/finops/`)

Each supported service has its own evaluator exporting `evaluate(snapshot, metrics=None) -> tuple[models.FinOpsAssessment, ...]`, mapped in `finops/__init__.py` via `EVALUATORS_BY_RESOURCE`.

| Module | What It Evaluates (Rule IDs) | FinOps Foundation Domain & Capability |
| :--- | :--- | :--- |
| `finops/common.py` | Shared math & builders: `compute_rightsizing_totals()` (`1.25x` P95 headroom, `100m` CPU / `128Mi` RAM floors, `>= 15%` materiality threshold), `estimate_monthly_reference_cost_usd()`, `missing_allocation_labels()` (`cost-center`, `owner`, `env`), `build_allocation_assessment()`, `build_rightsizing_assessment()`, `build_cud_assessment()` (`>= 60%` steady P95 on `tier-0`/`tier-1`, emits `publish_admin_report` so commitments require human approval), `build_spot_assessment()` (`tier-2`/`non-prod`), `sort_assessments()`, and `summarize_assessments()` (caps combined per-resource savings at 100% of that resource's estimated monthly cost). | Shared foundation (`Understand Usage & Cost`, `Optimize Usage & Cost`) |
| `finops/gke.py` | `FINOPS-GKE-001` container request rightsizing; `FINOPS-GKE-002` HPA `minReplicas` reduction when `capacity_units >= 4` and CPU P95 `< 35%`; `FINOPS-GKE-003` 1-yr GKE/Compute Flexible CUD; `FINOPS-GKE-004` Spot node selector; `FINOPS-GKE-ALLOC` labels. | `Workload Optimization`, `Rate Optimization`, `Allocation` |
| `finops/cloud_run.py` | `FINOPS-RUN-001` container vCPU/memory rightsizing; `FINOPS-RUN-002` idle `min_instances >= 2` reduction when CPU P95 `< 35%`; `FINOPS-RUN-003` switch `cpu_always_allocated=true` to request-based `cpu_idle=true`; `FINOPS-RUN-004` 1-yr Cloud Run CUD; `FINOPS-RUN-ALLOC` labels. | `Workload Optimization`, `Architecting & Workload Placement`, `Rate Optimization`, `Allocation` |
| `finops/cloud_sql.py` | `FINOPS-SQL-001` instance tier rightsizing; `FINOPS-SQL-002` Cloud SQL CUD review; `FINOPS-SQL-003` non-prod off-hours stop & `ZONAL` availability; `FINOPS-SQL-004` public IPv4 assignment charge removal; `FINOPS-SQL-ALLOC` labels. | `Workload Optimization`, `Rate Optimization`, `Architecting & Workload Placement`, `Allocation` |
| `finops/gce.py` | `FINOPS-GCE-001` idle VM snapshot & stop when CPU P95 `< 10%` and RAM P95 `< 15%` (non-`tier-0`, `cleanup_unattached_resource`); `FINOPS-GCE-002` VM rightsizing; `FINOPS-GCE-003` previous-generation `n1-*`/`f1-*`/`g1-*` modernization; `FINOPS-GCE-004` Compute CUD; `FINOPS-GCE-005` Spot VM; `FINOPS-GCE-ALLOC` labels. | `Sustainability`, `Workload Optimization`, `Architecting & Workload Placement`, `Rate Optimization`, `Allocation` |
| `finops/dataproc.py` | `FINOPS-DP-001` worker rightsizing; `FINOPS-DP-002` ephemeral `idle_delete_ttl` (`1800s`) or Dataproc Serverless migration; `FINOPS-DP-003` YARN autoscaling policy when `capacity_units >= 4`; `FINOPS-DP-004` Spot secondary workers; `FINOPS-DP-ALLOC` labels. | `Workload Optimization`, `Architecting & Workload Placement`, `Rate Optimization`, `Allocation` |
| `finops/vertex_ai.py` | `FINOPS-VAI-001` endpoint `machineSpec` rightsizing; `FINOPS-VAI-002` lower `minReplicaCount` or Batch Prediction when `capacity_units >= 2` and CPU P95 `< 35%`; `FINOPS-VAI-003` underutilized GPU accelerator (`accelerator_duty_cycle_pct < 30%`); `FINOPS-VAI-004` legacy CPU serving shape modernization; `FINOPS-VAI-005` baseline commitment review; `FINOPS-VAI-ALLOC` labels. | `Workload Optimization`, `Architecting & Workload Placement`, `Rate Optimization`, `Allocation` |

- **Pricing Basis Transparency:** Monetary estimates are tagged `pricing_basis = "reference_list_estimate_usd"` (on-demand reference USD rates per vCPU/GiB for relative ranking—not billed Cloud Billing invoice totals).

---

### 4.4 Security, CVE & Posture Engine (`gke_day2_platform/security.py`)
- **Purpose:** Scans, normalizes, deduplicates, scores, and generates remediation plans for vulnerabilities (CVEs) and configuration posture issues across all 6 services.
- **Key Functions:**
  - `severity_from_cvss(cvss)`: `CRITICAL` (`>= 9.0`), `HIGH` (`>= 7.0`), `MEDIUM` (`>= 4.0`), `LOW` (`< 4.0`).
  - `compute_priority_score(cvss, tier, exposed, fix_avail, exploit_known=False)`: sums CVSS + tier (`+3.0` `tier-0`, else `+1.5`) + internet exposure (`+2.5`) + upstream fix available (`+1.0`) + known exploitation (`+2.0`).
  - `evaluate_posture_baselines(snapshots)`: 12 deterministic checks covering Cloud Run (`POSTURE-RUN-001` unauthenticated public ingress, `POSTURE-RUN-002` mutable `:latest` tag, `POSTURE-RUN-003` default Compute SA), Cloud SQL (`POSTURE-SQL-001` public IPv4, `POSTURE-SQL-002` backups disabled, `POSTURE-SQL-003` TLS not enforced), GCE (`POSTURE-GCE-001` Shielded VM disabled, `POSTURE-GCE-002` public IP), Dataproc (`POSTURE-DP-001` missing `idle_delete_ttl`, `POSTURE-DP-002` external node IPs), Vertex AI (`POSTURE-VAI-001` mutable `:latest` tag), and GKE (`POSTURE-GKE-001` mutable `:latest` tag).
  - `build_recommendation(item)`: returns `(recommendation, remediation_action, remediation_patch_yaml)`. Fixable `gke`/`cloud_sql`/`vertex_ai` CVEs and posture rules map to `propose_gitops_pr` (`L1`); fixable `gce`/`dataproc` CVEs map to `canary_patch_deploy` (`L3`); unfixable findings (`fix_available = False`) attach compensating-control guidance and map to `publish_admin_report` so they are never auto-executed.
  - `prioritize_findings()` deduplicates on `(project_id, resource_type, resource_name, finding_id)` and sorts descending by `priority_score`; `summarize_findings()` aggregates counts.
- **Scanners (`SecurityScanner` protocol):** `PostureBaselineScanner`, `GcpSecurityCommandCenterScanner` (SCC v1 `list_findings` with `state="ACTIVE"`), `GcpArtifactAnalysisScanner` (`google.cloud.devtools.containeranalysis_v1` Grafeas `kind="VULNERABILITY"` occurrences), and `CompositeSecurityScanner`.

---

### 4.5 Predictive Smoke Detector (`gke_day2_platform/smoke_detector.py`)
- **Purpose:** Detects degrading metrics and sudden anomalies early enough for teams to act before an SLO breach or infrastructure outage occurs.
- **Key Functions:**
  - `linear_trend(xs, ys)` — OLS slope (`units/hour`), intercept, and $R^2$ goodness-of-fit used to estimate `time_to_breach_hours` against each metric's critical threshold in `METRIC_THRESHOLDS`.
  - `ewma_and_zscore(ys, alpha=0.35)` — Computes the exponentially weighted baseline and standard deviation strictly over `ys[:-1]`, then measures the newest sample's z-score (catches sharp step-changes even below static warning limits).
  - `is_accelerating(xs, ys)` — Returns `True` when the second half of the window rises `> 25%` faster than the first half.
  - `forecast_series(series, horizon_hours=24.0)` — Produces a `SmokeDetectorForecast` with status (`critical_imminent`, `warning_trending`, `watch`, `healthy`), `risk_score` (`0`–`100`), `confidence` (`0.35`–`0.95`), `likely_issue`, `recommendation`, `remediation_action`, and patch YAML.
  - `evaluate_series()` — Batch-evaluates series, filters out `healthy` items unless `include_healthy=True`, computes status/service counters, and sorts highest-risk first.
- **Providers (`MetricSeriesProvider` protocol):** `InMemoryMetricSeriesProvider` (7 deterministic multi-service series spanning all 6 services: rising trends, an EWMA latency spike, and a healthy flat VM) and `GcpCloudMonitoringSeriesProvider` (queries Cloud Monitoring v3 `ListTimeSeries` with `300s` per-metric alignment, reversing returned points into chronological order).

---

### 4.6 Bounded Autonomy & Policy Enforcement

#### `gke_day2_platform/guardrails.py`
- **Purpose:** Mandatory runtime safety layer separating diagnosis from change execution.
- **Key Controls (`PolicyGate`):**
  - `MAX_BLAST_RADIUS_RATIO = 0.20` and `MIN_AUTO_EXECUTION_CONFIDENCE = 0.85`.
  - `ACTION_MIN_LEVEL` mapping every known action type to `L0`–`L3` (unrecognized actions conservatively default to `L3_BOUNDED`).
  - `_MUTATING_TOOL_MIN_LEVEL` enforcing per-tool gates inside ADK's `before_tool_callback`: `propose_gitops_pull_request` (`L1_PR_COPILOT`), `execute_assisted_restart` (`L2_ASSISTED`), `propose_canary_patch_plan` (`L3_BOUNDED`). Blocks whenever `effective_execution_mode != automatic` or `configured_level < required_level`.
  - `override_execution_mode()` using `contextvars.ContextVar` so concurrent HTTP requests never overwrite each other's active mode.
  - `record_audit()` appending immutable `AuditRecord` entries and writing structured `Day2Audit` log lines (recording only `sorted(args.keys())` for tool calls—never secret values).

#### `policies/day2_guardrails.rego`
- **Purpose:** OPA v1 Rego Policy-as-Code counterpart mirroring `guardrails.py` (`supported_resource_types`, `action_min_level`, `allow`, `disposition`, container resource-limit checks for GKE, and descriptive `deny` rules). Validated automatically in Cloud Build and GitHub Actions via `opa check`.

---

### 4.7 Tooling, Multi-Agent Orchestration & Web Runtime

#### `gke_day2_platform/gke_tools.py`
- **Purpose:** Unified operational facade (`GkeDay2Toolset`) called identically by both the Gemini/ADK agents and the FastAPI deterministic workflow engine.
- **Adapters:** `ClusterDataSource` (`InMemoryClusterDataSource`, `KubernetesClusterDataSource`) and `AdminNotifier` (`InMemoryAdminNotifier`).
- **Tool Groups (22 public methods):**
  - *Scope & inventory:* `get_unified_resources`, `resolve_scope_projects`, `list_cloud_resources`, `list_gke_deployments`, `list_project_essential_contacts`.
  - *Drift & SRE signals:* `detect_resource_drift`, `detect_gke_manifest_drift`, `query_resource_metrics`, `query_gke_metrics`, `query_resource_logs`, `query_gke_logs`, `get_recent_rollouts`.
  - *Specialized evaluators:* `evaluate_scope_finops`, `analyze_finops_rightsizing`, `run_smoke_detector`, `evaluate_scope_security`, `prioritize_reachable_cves`.
  - *Governance, reporting & execution ledger:* `validate_change_against_policy`, `propose_gitops_pull_request` (forwards `human_approved`, records `status: "pr_proposed"` in `proposed_prs`), `propose_canary_patch_plan` (records `status: "canary_plan_recorded"` in `scheduled_patches`), `publish_admin_report`, and `dispatch_recommendation`.

#### `gke_day2_platform/agents.py`
- **Purpose:** Assembles the hierarchical Google ADK agent graph in `build_day2_platform_agent()`, attaching `policy_gate.before_tool_callback` to every `LlmAgent` and pairing latency-sensitive routing/reads on `gemini-2.5-flash` with deep synthesis/risk tasks on `gemini-2.5-pro`:
  - `day2_orchestrator` (`Flash`) routes across 5 specialized children:
    1. `sre_triage_pipeline` (`SequentialAgent`: `ParallelAgent` of Flash metrics/logs/rollouts readers → `Pro` root-cause synthesizer).
    2. `smoke_detector_agent` (`Pro`: calls `run_smoke_detector` and dispatches `TECHNICAL_INCIDENTS,TECHNICAL`).
    3. `drift_iac_loop` (`LoopAgent`, `max_iterations=3`: `Pro` patch generator → `Flash` policy validator with `exit_loop`).
    4. `finops_pipeline` (`SequentialAgent`: `Flash` FinOps Foundation analyzer → `Flash` proposer dispatching `BILLING,TECHNICAL`).
    5. `secops_cve_agent` (`Pro`: CVE/posture evaluator dispatching `SECURITY,TECHNICAL` and invoking `propose_canary_patch_plan` when permitted).

#### `gke_day2_platform/auth.py`, `gke_day2_platform/server.py` & `gke_day2_platform/web/`
- **Purpose:** `auth.py` implements `GoogleAuthVerifier` (cryptographic `X-Goog-IAP-JWT-Assertion` verification via Google's IAP public keys, Google OIDC `Authorization: Bearer` verification for Cloud Scheduler / Pub/Sub, and `iap_strict` / `iap_header` / `dev` mode handling). `server.py` hosts the single-command CLI (`--mode=cli`) and Cloud Run FastAPI service (`--mode=server`), enforcing RBAC (`viewer`, `operator`, `admin`), `--bootstrap_admin_email`, `--auto_provision_iap_viewer`, per-project authorization, global `dry_run` locks (`HTTP 409` on live resend/execute), Pydantic request validation, `GET /v1/auth/session`, `POST /v1/day2/pubsub`, deterministic workflows (`full_audit`, `sre_triage`, `smoke_detector`, `drift_check`, `finops`, `secops`), and static asset routes for `web/{index.html,styles.css,app.js}`.
- **Web Console Tabs (7):** **Overview & Setup** (featuring the **Organization Projects Included in Solution** picker with **Load Org Projects**, search filter, Select All/Clear, and checkboxes backed by `GET /v1/projects?organization_id=...`), **Processes** (with project checkboxes for multi-project runs), **FinOps (Foundation)**, **Smoke Detector** (with horizon selector and SVG sparklines), **Reports & Results**, **Remediations**, and **Users & Essential Contacts**, plus header Google IAP auth badge, **Switch Google Account** (`/_gcp_iap/clear_login_cookie`), and auth gate banner (`#auth-gate-card`).

---

## 5. End-to-End Request Lifecycles

1. **Multi-Project / Org `full_audit`:** Operator (or Cloud Scheduler) triggers `POST /v1/processes`. `server.py` validates RBAC and calls `cloud_resources.validate_scope()` + `scope_resolver.resolve_projects()`. For **each project independently**, it runs SRE checks, drift checks (when desired specs are provided), FinOps Foundation assessments, SecOps CVE + posture scans, and Smoke Detector forecasts. Reports are dispatched strictly per project so each project's Essential Contacts see only their own project's items.
2. **FinOps Review (`workflow="finops"` or FinOps tab):** `toolset.evaluate_scope_finops()` gathers unified snapshots + resource metrics, calls `finops.evaluate_snapshots()` (routing each asset to `gke.py`, `cloud_sql.py`, `gce.py`, `dataproc.py`, or `vertex_ai.py`), aggregates capped reference savings and label compliance, and dispatches each assessment with categories `BILLING,TECHNICAL`.
3. **Smoke Detector Forecast (`workflow="smoke_detector"` or Smoke Detector tab):** `toolset.run_smoke_detector()` fetches chronological series from `InMemoryMetricSeriesProvider` or `GcpCloudMonitoringSeriesProvider`, evaluates trend/EWMA/acceleration signals, records `watch` forecasts quietly as scan results, and dispatches `critical_imminent` and `warning_trending` forecasts with categories `TECHNICAL_INCIDENTS,TECHNICAL`.
4. **SecOps CVE & Posture Handling (`workflow="secops"`):** `toolset.evaluate_scope_security()` combines `PostureBaselineScanner` (plus fixtures in `memory` mode, or SCC v1 + Artifact Analysis in `gcp` mode). Fixable findings use `confidence = 0.90` and route to `propose_gitops_pr` (`L1+`) or `canary_patch_deploy` (`L3`). Unfixable CVEs (`fix_available = False`) use `confidence = 0.50` and `action_type = "publish_admin_report"`, always delivering compensating-control guidance instead of mutating.
5. **Manual Console Remediation:** An `operator` reviews a `pending_review` item (including recommendation text and YAML patch), clicks **Approve** (recording actor and UTC timestamp), optionally clicks **Dry Run** (`{"dry_run": true}`), and clicks **Execute** (`{"dry_run": false}`), which still enforces `PolicyGate` and blocks with `HTTP 409` if the platform's global mode is `dry_run`.

---

## 6. MVP Boundaries & Production Extension Seams

| Boundary | Current Behavior | Where to Plug In Production Logic |
| :--- | :--- | :--- |
| Console/API persistence | Process memory (`InMemoryStateStore` & `_OverrideMixin`). | Implement `PlatformStateStore` (`store.py`) on Cloud SQL or Firestore. |
| Browser & service-account auth | Cryptographic `X-Goog-IAP-JWT-Assertion` + Google OIDC Bearer verification (`auth.py`) with `--auth_mode=iap_strict` behind External LB + IAP. | Add Cloud Armor WAF policies or custom RBAC group sync from Cloud Identity if needed. |
| Report delivery | Logs structured payload in `InMemoryAdminNotifier`. | Implement `AdminNotifier` (`gke_tools.py`) publishing to `ADMIN_REPORT_TOPIC` (Pub/Sub) + email/ChatOps/ITSM worker. |
| FinOps billing actuals | Reference USD estimates (`reference_list_estimate_usd`) + fixture P95 metrics. | Join BigQuery Cloud Billing Export (FOCUS) and populate live Cloud Monitoring P95 metrics inside `GcpCloudAssetDataSource` / `KubernetesClusterDataSource`. |
| Automated remediation execution | In-memory ledgers (`proposed_prs` → `pr_proposed`; `scheduled_patches` → `canary_plan_recorded`); `assisted_scale` and `cleanup_unattached_resource` downgrade to `notification_only`. | Replace ledger recording inside `GkeDay2Toolset` with authenticated Git provider PR, Cloud Deploy, OS Patch Management, and scaler clients. |
| GKE cluster auth from Cloud Run | `KubernetesClusterDataSource` loads in-cluster config. | Authenticate to GKE API server with Google ADC over VPC egress or deploy in-cluster on GKE with Workload Identity. |
| Pub/Sub push payload shape | Handled via `POST /v1/day2/pubsub` decoding base64 Pub/Sub envelopes (authenticated via `day2-adk-invoker` OIDC token). | Extend with dead-letter topic handling or Cloud Tasks retries if desired. |
