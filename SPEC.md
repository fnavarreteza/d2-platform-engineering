# Technical Specification: Multi-Service GCP Day-2 Agentic Engineering Platform (Gemini + Google ADK)

- **Version:** 0.3.0
- **Status:** Draft — Sanitized Reference Blueprint
- **Target Scope:** Existing **GKE**, **Cloud SQL**, **GCE**, **Dataproc**, and **Vertex AI** workloads across a single GCP project (`single_project`), multiple explicit projects (`multi_project`), or an entire GCP organization (`organization`)
- **Core Stack:** Python 3.12, Gemini (`gemini-2.5-flash`, `gemini-2.5-pro`), Google Agent Development Kit (ADK), Google Cloud Asset Inventory v1 (`google-cloud-asset>=4.5.0`), Google Cloud Essential Contacts v1 (`google-cloud-essential-contacts>=1.15.0`), FastAPI, vanilla HTML/CSS/JS management console, Open Policy Agent (OPA / Rego), Terraform, Google Cloud Run v2, Pub/Sub, Cloud Scheduler

---

## 1. Executive Summary & Problem Statement

While Day-1 infrastructure provisioning is largely automated via Infrastructure as Code (IaC) and CI/CD pipelines, Day-2 operations account for the majority of ongoing operational effort and incident risk (commonly estimated at ~75% of lifecycle effort across large-scale cloud platforms, especially around seasonal traffic peaks).

This platform overlays a **non-invasive, brownfield-first agentic control plane** onto existing GKE deployments without rewriting applications or replacing Day-1 pipelines. Specialized Google ADK agents sit behind a mandatory guardrail engine (`PolicyGate`) with:
- **Bounded Autonomy (`L0`–`L3`)** paired with **three explicit operating modes**: **Dry Run** (`dry_run`), **Notification Only / Report** (`notification_only`), and **Automatic** (`automatic`).
- **Per-project Google Cloud Essential Contacts delivery**, routing every report dynamically to verified recipients subscribed to the matching GCP `NotificationCategory` for that project (including contacts inherited from parent folders or organizations).
- **A built-in management web interface** served directly by FastAPI to inspect/export reports, configure the operating mode and thresholds, launch or cancel workflows, manage console users and project contact overrides, review scan results/audit logs, and manually approve, dry-run, execute, or reject remediations.

### Operational Gaps Addressed
1. **Configuration Drift:** Emergency manual cluster changes diverge from GitOps/Terraform desired state.
2. **Slow Multi-Signal Incident Triage:** SREs manually correlate metrics, logs, Kubernetes events, and recent rollouts.
3. **Defensive Over-Provisioning (FinOps):** Static peak allocations remain provisioned year-round alongside idle resources.
4. **Vulnerability & Lifecycle Debt (SecOps):** Image/dependency patches lack reachability- and tier-aware prioritization.
5. **Multi-Project Ownership Routing:** Static shared inboxes miss project-specific SRE, FinOps, and Security owners; resolving Google Cloud Essential Contacts removes manual distribution drift.

---

## 2. Scope: Implemented vs. Production Roadmap

| Capability | Current Implementation (`v0.2.0`) | Target Production State |
| :--- | :--- | :--- |
| Multi-agent ADK orchestration | Implemented (`agents.py`) with `LlmAgent`, `SequentialAgent`, `ParallelAgent`, `LoopAgent` | Persistent session/memory backend (e.g., Vertex AI Agent Engine) |
| Three canonical operating modes | Implemented (`dry_run`, `notification_only`, `automatic`) with request-scoped `ContextVar` overrides | Same, backed by persisted configuration across Cloud Run instances |
| Bounded autonomy engine & OPA parity | Implemented (`guardrails.py`) + aligned Rego v1 policy with per-action `action_min_level` (`policies/day2_guardrails.rego`) | Add distributed circuit breaker, per-window change budgets, inline OPA evaluation, and `opa test` fixtures |
| Per-project Essential Contacts lookup | Implemented (`contacts.py`) via `EssentialContactsServiceClient.compute_contacts` (`GcpEssentialContactsResolver`) + `InMemoryEssentialContactsResolver` + project-local manual overrides | Add short TTL response cache and folder/org project discovery (e.g., Cloud Asset Inventory) |
| Management web interface & REST API | Implemented (`gke_day2_platform/web/` + FastAPI `/v1/*` routes) with zero CDN dependencies and RBAC (`viewer`, `operator`, `admin`) | Front with Cloud Load Balancing + Identity-Aware Proxy (IAP) with cryptographic JWT verification |
| State persistence | Protocol-backed `InMemoryStateStore` (`store.py`) for users, runs, findings, reports, and remediations | Managed Cloud SQL (PostgreSQL) or Firestore implementation of `PlatformStateStore` |
| Report delivery transport | `InMemoryAdminNotifier` logging `EssentialContactsReportPublished` with resolved recipient list | Pub/Sub publisher writing to `gke-day2-admin-reports` feeding an email/SMTP, ChatOps, or ITSM fan-out worker |
| Multi-project & organization scope | Implemented (`cloud_resources.py`) for `single_project`, `multi_project`, and recursive `organization` project discovery via `AssetServiceClient.search_all_resources` (`cloudresourcemanager.googleapis.com/Project`, `state:ACTIVE`) | Add periodic discovery caching and optional project exclude-label filters |
| Multi-service inventory (5 GCP services) | Implemented across `gke`, `cloud_sql` (`sqladmin.googleapis.com/Instance`), `gce` (`compute.googleapis.com/Instance`), `dataproc` (`dataproc.googleapis.com/Cluster`), and `vertex_ai` (`aiplatform.googleapis.com/Endpoint`) with shared FinOps, drift, SRE, and security evaluators | Enrich with Cloud Monitoring P95 metrics, Cloud Logging queries, Admin Activity diffs, and Security Command Center findings per service |
| GKE Deployment, Event & ReplicaSet reads | Official Kubernetes Python client (`KubernetesClusterDataSource`) + multi-project `InMemoryClusterDataSource` | Add Cloud Run-to-GKE ADC auth over VPC egress (or deploy in-cluster on GKE with Workload Identity) and MCP connectors |
| Metrics / P95 & CVE scanner feeds | Deterministic fixtures in memory mode; live `get_metrics()` returns `cloud_monitoring_stub`, `get_cves()` returns `()`, live P95 mirrors requests | Cloud Monitoring / Managed Prometheus and Artifact Analysis / GKE Security Posture connectors |
| GitOps PR & L2/L3 executors | In-memory PR ledger gated by `PolicyGate`; unimplemented L2/L3 execution types downgrade cleanly to `notification_only` | Authenticated Git provider PR creation + verified L2 ChatOps executors and L3 canary rollback controllers |

---

## 3. System Architecture

```mermaid
flowchart LR
  subgraph UsersAndTriggers["Users & Event Triggers"]
    Browser["Operator / Admin Browser\n(Web Management Console)"]
    ChatOps["ChatOps / API Caller"]
    PubSubIn["Pub/Sub: gke-day2-events"]
    Sched["Cloud Scheduler\n(Daily 06:00 · notification_only)"]
  end

  subgraph Runtime["Cloud Run v2 (Internal Only / IAP) — FastAPI"]
    UI["Static Console (/, /static/*)\nSetup · Processes · Reports · Remediations · Users"]
    RBAC["RBAC Guard\n(IAP Header · viewer/operator/admin · project scope)"]
    API["REST API (/v1/*)"]
    Store["PlatformStateStore\n(Users · Runs · Findings · Reports · Remediations)"]
    Orch["day2_orchestrator (Flash)\n├─ sre_triage_pipeline (Parallel Flash -> Pro)\n├─ drift_iac_loop (Loop max 3: Pro -> Flash)\n├─ finops_pipeline (Seq: Flash -> Flash)\n└─ secops_cve_agent (Pro)"]
    Gate["PolicyGate (L0–L3 + ContextVar Mode)\ndry_run | notification_only | automatic"]
    Tools["GkeDay2Toolset (12 typed tools)"]
    Contacts["EssentialContactsResolver\n(GCP ComputeContacts + local overrides)"]
    Browser --> UI --> API
    ChatOps & PubSubIn & Sched --> API
    API --> RBAC
    RBAC --> Store & Orch & Tools
    Orch --> Gate --> Tools
    Tools --> Contacts
  end

  subgraph Targets["GCP Services & External Targets"]
    EC["GCP Essential Contacts API v1\n(projects/*/contacts:compute)"]
    GKE["Existing GKE Clusters"]
    GitOps["GitOps Repo PRs (automatic · L1+)"]
    PubSubOut["Pub/Sub: gke-day2-admin-reports\n(notification_only fan-out)"]
    Logs["Cloud Logging (Day2Audit)"]
  end

  Contacts -->|roles/essentialcontacts.viewer| EC
  Tools -->|Read-only L0| GKE
  Tools -->|EXECUTE| GitOps
  Tools -->|NOTIFICATION_ONLY| PubSubOut
  Gate --> Logs
```

### 3.1 Model Tiering Strategy

| Agent / Role | ADK Pattern | Model | Output Key | Rationale |
| :--- | :--- | :--- | :--- | :--- |
| `day2_orchestrator` | `LlmAgent` (dynamic router) | `gemini-2.5-flash` | — | Low latency for intent classification, Essential Contacts lookup, and routing. |
| `sre_metrics_reader` | `LlmAgent` (inside `ParallelAgent`) | `gemini-2.5-flash` | `sre_metrics_summary` | Concurrent latency, 5xx, and CPU throttling filtering. |
| `sre_logs_reader` | `LlmAgent` (inside `ParallelAgent`) | `gemini-2.5-flash` | `sre_logs_summary` | Concurrent scan for timeouts, `OOMKilled`, and readiness failures. |
| `sre_rollouts_reader` | `LlmAgent` (inside `ParallelAgent`) | `gemini-2.5-flash` | `sre_rollouts_summary` | Concurrent lookup of recent ReplicaSet revisions and Git SHAs. |
| `sre_root_cause_synthesizer` | `LlmAgent` (inside `SequentialAgent`) | `gemini-2.5-pro` | — | Cross-signal root-cause synthesis and blast-radius estimate. |
| `drift_patch_generator` | `LlmAgent` (inside `LoopAgent`, `max_iterations=3`) | `gemini-2.5-pro` | `draft_drift_patch` | Minimal YAML/JSON GitOps reconciliation patch drafting. |
| `drift_policy_validator` | `LlmAgent` (inside `LoopAgent`, `max_iterations=3`) | `gemini-2.5-flash` | — | Policy check, 3-mode dispatch, and `exit_loop` control. |
| `finops_analyzer` | `LlmAgent` (inside `SequentialAgent`) | `gemini-2.5-flash` | `finops_recommendations` | Deterministic P95 rightsizing evaluation and ranking. |
| `finops_pr_proposer` | `LlmAgent` (inside `SequentialAgent`) | `gemini-2.5-flash` | — | Dispatches with `BILLING,TECHNICAL` Essential Contacts categories. |
| `secops_cve_agent` | `LlmAgent` | `gemini-2.5-pro` | — | CVE reachability/tier ranking; dispatches with `SECURITY,TECHNICAL`. |

### 3.2 Hierarchy Scopes & Covered GCP Services (`cloud_resources.py`)

| Scope Value (`ScopeType`) | Required Input | Project Resolution Behavior | Terraform IAM Mode |
| :--- | :--- | :--- | :--- |
| `single_project` *(default)* | Exactly 1 `project_id` | Evaluates only that project. | `google_project_iam_member.observer_roles` on `var.project_id`. |
| `multi_project` | `>= 1` `project_ids` | Deduplicates and evaluates every listed project. | Adds `google_project_iam_member.multi_project_observer_roles` for every extra project in `var.target_project_ids`. |
| `organization` | Numeric `organization_id` (optional `organizations/` prefix stripped) | Recursively queries Cloud Asset Inventory `SearchAllResources` on `organizations/{org_id}` (`asset_types=["cloudresourcemanager.googleapis.com/Project"]`, `query="state:ACTIVE"`), covering all nested folders. | Adds `google_organization_iam_member.org_observer_roles` (including `roles/resourcemanager.organizationViewer`). |

| Service (`ResourceType`) | Cloud Asset Inventory Type | Least-Privilege Viewer Role | Shared Day-2 Evaluations |
| :--- | :--- | :--- | :--- |
| `gke` | `container.googleapis.com/Cluster` (+ Kubernetes client for Deployments) | `roles/container.viewer` | SRE triage, drift, `1.25x` P95 FinOps, CVSS/exposure/tier security scoring |
| `cloud_sql` | `sqladmin.googleapis.com/Instance` | `roles/cloudsql.viewer` | Same 4 evaluations (e.g., connection saturation, version/`public_ip` drift, tier rightsizing, advisories/posture) |
| `gce` | `compute.googleapis.com/Instance` | `roles/compute.viewer` | Same 4 evaluations (e.g., health probes, OS/machine-type drift, VM rightsizing, OS CVEs) |
| `dataproc` | `dataproc.googleapis.com/Cluster` | `roles/dataproc.viewer` | Same 4 evaluations (e.g., worker readiness, image/`idle_delete_ttl` drift, idle worker rightsizing, Spark/image CVEs) |
| `vertex_ai` | `aiplatform.googleapis.com/Endpoint` | `roles/aiplatform.viewer` | Same 4 evaluations (e.g., prediction latency/queue errors, container/replica drift, endpoint rightsizing, runtime CVEs) |

*(Discovery additionally uses `roles/cloudasset.viewer`. During `multi_project` and `organization` runs, findings are evaluated and dispatched strictly **per project**, so each project's Essential Contacts receive only their own project's reports, tagged with `resource_type` and `resource_name`.)*

---

## 4. Three Canonical Operating Modes (`ExecutionMode`)

The platform replaces earlier mode names with a single canonical 3-mode contract configured via startup flag (`--execution_mode`), Terraform (`var.execution_mode`), admin setup API (`PATCH /v1/settings`), Web UI radio selector, or per-run override (isolated to the active async task using `contextvars.ContextVar`):

| Mode | Enum Value | Cluster / GitOps Mutation | External Essential Contacts Delivery | Recorded Artifacts |
| :--- | :--- | :--- | :--- | :--- |
| **Dry Run** | `dry_run` | Blocked (simulated only) | Suppressed (`delivery_status = "simulated_dry_run"`) | Preview report (including planned recipients & patch YAML), `dry_run_preview` remediation, and `Day2Audit` log. |
| **Notification Only (Report)** *(default)* | `notification_only` | Blocked | Enabled (`delivery_status = "sent"`, or `"no_contacts_found"` if none valid) | Structured report targeted to resolved project Essential Contacts, `pending_review` remediation, and `Day2Audit` log. |
| **Automatic** | `automatic` | Permitted for actions passing `PolicyGate`, confidence ≥ `0.85`, and Tier-0 checks | Sent automatically on downgrade (low confidence, `L0`, policy violation, unapproved `tier-0`, or unimplemented L2/L3 executor) | Executed PR record (`executed` remediation) or downgraded `notification_only` report + `pending_review` remediation, and `Day2Audit` log. |

### 4.1 Guardrail Decision Table (`PolicyGate.decide_disposition`)

| `effective_mode` | `policy_decision.allowed` | `confidence` | `service_tier` / `human_approved` | Disposition |
| :--- | :--- | :--- | :--- | :--- |
| `dry_run` | Any | Any | Any | `dry_run` |
| `notification_only` | Any | Any | Any | `notification_only` |
| `automatic` | `False` | Any | Any | `notification_only` (safe downgrade) |
| `automatic` | `True` | `< 0.85` | Any | `notification_only` |
| `automatic` | `True` | `>= 0.85` | `tier-0` and `human_approved == False` | `notification_only` |
| `automatic` | `True` | `>= 0.85` | `tier-0` approved, or `tier-1`/`tier-2`/`non-prod` | `execute` |

### 4.2 Hard Safety Locks
- `AUTONOMY_INSUFFICIENT`: `configured_level >= ACTION_MIN_LEVEL.get(action_type, L3_BOUNDED)`.
- `BLAST_RADIUS_EXCEEDED`: `target_ratio <= max_blast_radius_ratio` (default `0.20`).
- `DRY_RUN_REQUIRED`: mutating actions (`min_level >= L1`) require `dry_run_passed == True`.
- `TIER0_HUMAN_APPROVAL_REQUIRED`: `tier-0` actions at `L2+` require `human_approved == True`.
- `before_tool_callback`: blocks `_MUTATING_TOOLS` (`propose_gitops_pull_request`, `execute_assisted_restart`) whenever `effective_execution_mode != automatic` or `configured_level < L1_PR_COPILOT`.
- Global `dry_run` console lock: `POST /v1/reports/{id}/resend` and non-dry-run `POST /v1/remediations/{id}/execute` return `HTTP 409` while the platform's configured mode is `dry_run`.

---

## 5. Per-Project Google Cloud Essential Contacts (`contacts.py`)

Each audited GCP project resolves its own notification audience dynamically using the **Google Cloud Essential Contacts API v1** (`essentialcontacts.googleapis.com`):

- **RPC Used:** `EssentialContactsServiceClient.compute_contacts` (`GET /v1/projects/{project_id}/contacts:compute`), which automatically includes contacts inherited from parent folders and the organization in addition to project-level contacts.
- **Required IAM Role:** `roles/essentialcontacts.viewer` bound to `day2-adk-observer` at the project level — or at the folder/organization level when managing multiple projects or resolving inherited contacts.
- **Validation Filtering:** Contacts with `validation_state == INVALID` are excluded from delivery by default (admins/viewers can inspect them in the console with `?include_invalid=true`).
- **Deduplication & Local Overrides:** Results are merged and deduplicated case-insensitively by email (combining subscribed categories). Admins can attach or remove project-local `manual_override` entries in the console without modifying upstream GCP Essential Contacts (the GCP service remains read-only).
- **Empty Audience Handling:** If no valid contact resolves for a project/category pair, `publish_admin_report()` records `delivery_status = "no_contacts_found"` and skips `AdminNotifier.notify()` rather than silently emailing a fake fallback address.

### 5.1 Action-to-`NotificationCategory` Mapping

Official `google.cloud.essentialcontacts.v1.NotificationCategory` values supported: `ALL`, `SUSPENSION`, `SECURITY`, `TECHNICAL`, `BILLING`, `LEGAL`, `PRODUCT_UPDATES`, `TECHNICAL_INCIDENTS`.

| Day-2 Action Types | Queried `NotificationCategory` List |
| :--- | :--- |
| `read_telemetry`, `assisted_rollout_restart`, `assisted_scale` | `TECHNICAL_INCIDENTS`, `TECHNICAL` |
| `detect_drift`, `validate_policy`, `propose_gitops_pr`, `publish_admin_report` | `TECHNICAL` |
| `analyze_finops`, `cleanup_unattached_resource` | `BILLING`, `TECHNICAL` |
| `prioritize_cves`, `canary_patch_deploy` | `SECURITY`, `TECHNICAL` |

*(Queries intentionally omit `ALL` because `ComputeContactsRequest` returns contacts subscribed to **any** category when `ALL` is passed in the request, while GCP already includes contacts whose subscription is `ALL` when querying targeted categories.)*

---

## 6. Module Inventory & Web Interface / REST API

### 6.1 Package Layout (`gke_day2_platform/`)
- `models.py` — Enums (`ScopeType`, `ResourceType`, `AutonomyLevel`, `ExecutionMode`, `RecommendationDisposition`, `ServiceTier`, `UserRole`, `ProcessStatus`, `RemediationStatus`), frozen dataclasses (`EvaluationScope`, `CloudResourceSnapshot`, `ResourceDriftFinding`, `ResourceFinOpsRecommendation`, `PrioritizedSecurityFinding`, `EssentialContact`, `PlatformSettings`, `ConsoleUser`, `ProcessRun`, `FindingRecord`, `RemediationRecord`, snapshots/findings/decisions/audit), and `TypedDict` payloads.
- `cloud_resources.py` — `ProjectScopeResolver` (`InMemoryProjectScopeResolver`, `GcpProjectScopeResolver`) and `CloudResourceDataSource` (`InMemoryCloudResourceDataSource`, `GcpCloudAssetDataSource`) covering `single_project`, `multi_project`, and `organization` across all 5 services.
- `contacts.py` — `EssentialContactsResolver` protocol, `ACTION_CONTACT_CATEGORIES`, `InMemoryEssentialContactsResolver`, and `GcpEssentialContactsResolver`.
- `guardrails.py` — `PolicyGate`, `ACTION_MIN_LEVEL`, `override_execution_mode` `ContextVar`, `Day2Audit` logging, and ADK `before_tool_callback`.
- `store.py` — `PlatformStateStore` protocol and `InMemoryStateStore`.
- `gke_tools.py` — `ClusterDataSource` and `AdminNotifier` protocols, cluster adapters, and 12 typed ADK tools (adds `list_project_essential_contacts` alongside the 11 existing tools).
- `agents.py` — `build_day2_platform_agent()` factory passing `project_id` and category routing guidance to sub-agents.
- `server.py` — Hybrid `absl.app` CLI runner, RBAC middleware helper, deterministic workflow runner, FastAPI REST API, and explicit `FileResponse` routes serving `web/`.
- `web/index.html`, `web/styles.css`, `web/app.js` — Zero-dependency, internal-VPC-safe console using strict DOM creation (`textContent`) with five views:
  1. **Overview & Setup:** KPI cards (`mode`, `level`, tracked projects, generated reports, pending remediations) and admin form for the 3-mode radio selector, autonomy tier (`L0`–`L3`), confidence ceiling, blast-radius cap, and default project ID.
  2. **Processes:** Manual launcher (`project_id`, `cluster_name`, optional `namespace`, workflow type, optional mode override, optional desired manifests JSON) plus run history table and Cancel control.
  3. **Reports & Results:** Filterable Essential Contacts report list (`project_id`, `disposition`, free-text search), report detail viewer with recommended YAML patch, Markdown/JSON export downloads, manual Resend button, category-filterable scan results table, and immutable `Day2Audit` log view.
  4. **Remediations:** Status-filterable manual remediation queue with **Approve**, **Dry Run** preview, **Execute** (still enforced by `PolicyGate`), and **Reject** (with audit reason) buttons.
  5. **Users & Essential Contacts:** Per-project Essential Contacts browser (category filter + invalid toggle + admin project-local override add/remove) and admin console user management table (create, role update, enable/disable, delete).

### 6.2 Authentication & RBAC Contract
- Identity header: `X-Goog-Authenticated-User-Email` (optional `accounts.google.com:` IAP prefix stripped).
- Fail-closed default: requests to `/v1/*` without an authenticated email return `HTTP 401` (unless `--dev_user_email` is explicitly set for local development). Unknown or disabled users return `HTTP 403`.
- Roles:
  - `viewer`: read settings, assigned projects/contacts, processes, reports (including Markdown/JSON export), results, remediations, and audit log.
  - `operator`: all `viewer` permissions plus launching/cancelling processes, resending reports, approving/executing/rejecting remediations, and calling `POST /v1/day2/run` within assigned projects.
  - `admin`: unrestricted cross-project visibility plus `PATCH /v1/settings`, project contact override add/delete, and full `/v1/users` CRUD (self-deletion blocked with `HTTP 409`).

### 6.3 REST Endpoints

| Endpoint | Min Role | Purpose |
| :--- | :--- | :--- |
| `GET /`, `/static/styles.css`, `/static/app.js` | Public static (behind IAP in prod) | Serves the management web console assets. |
| `GET /healthz` | Probe | Returns service status, `autonomy_level`, `execution_mode`, and `contacts_mode`. |
| `GET /v1/me` | `viewer` | Returns the active `ConsoleUser` record. |
| `GET /v1/settings` / `PATCH /v1/settings` | `viewer` / `admin` | Reads or updates active operating mode, autonomy tier, thresholds, and default project ID. |
| `GET /v1/scope/preview` | `viewer` | Expands `scope_type`, `project_ids`, and `organization_id` into target project IDs (enforcing non-admin project assignment). |
| `GET /v1/projects` | `viewer` | Lists visible GCP projects and known GKE clusters. |
| `GET /v1/resources` | `viewer` | Lists unified multi-service snapshots (`?project_id=&resource_types=&location=`). |
| `GET /v1/projects/{project_id}/contacts` | `viewer` | Resolves effective Essential Contacts (`?categories=ALL&include_invalid=false`). |
| `POST /v1/projects/{project_id}/contacts` | `admin` | Adds or replaces a project-local manual contact override. |
| `DELETE /v1/projects/{project_id}/contacts/{email}` | `admin` | Removes a project-local manual contact override. |
| `GET /v1/processes` / `POST /v1/processes` | `viewer` / `operator` | Lists runs or triggers `full_audit`, `sre_triage`, `drift_check`, `finops`, or `secops`. |
| `POST /v1/processes/{run_id}/cancel` | `operator` | Cancels a `queued` or `running` process (`HTTP 409` otherwise). |
| `GET /v1/reports` / `GET /v1/reports/{id}` | `viewer` | Lists (filterable by `project_id`, `resource_type`, `disposition`, `q`) or retrieves a single report. |
| `GET /v1/reports/{id}/export?format=md\|json` | `viewer` | Downloads a report as Markdown or JSON attachment. |
| `POST /v1/reports/{id}/resend` | `operator` | Re-resolves project Essential Contacts and resends (`HTTP 409` in `dry_run`). |
| `GET /v1/results` / `GET /v1/audit` | `viewer` | Returns diagnostic findings (`project_id`, `resource_type`, `category`, `run_id` filters) and `Day2Audit` records. |
| `GET /v1/remediations` | `viewer` | Lists tracked remediations (`project_id`, `resource_type`, `status` filters). |
| `POST /v1/remediations/{id}/approve` | `operator` | Marks `human_approved = true` with actor and timestamp. |
| `POST /v1/remediations/{id}/execute` | `operator` | Runs `dispatch_recommendation` with `{"dry_run": true\|false}` (`HTTP 409` for live call in `dry_run`). |
| `POST /v1/remediations/{id}/reject` | `operator` | Marks remediation `rejected` with mandatory `reason`. |
| `GET/POST /v1/users`, `PATCH/DELETE /v1/users/{id}` | `admin` | Full RBAC user lifecycle management. |
| `POST /v1/day2/run` | `operator` | Runs a free-form prompt through the ADK `InMemoryRunner` with strict `ExecutionMode` validation (`HTTP 422` on invalid values). |

---

## 7. Security, OPA Policy & Remaining Hardening Backlog

### Resolved in `v0.2.0`
- Request-scoped `execution_mode` overrides now use `contextvars.ContextVar` (eliminating shared-state async races) and Pydantic enforces valid `ExecutionMode` values (`HTTP 422`).
- `policies/day2_guardrails.rego` now defines an explicit per-action `action_min_level` table, maps the 3 canonical dispositions (`DRY_RUN`, `NOTIFICATION_ONLY`, `EXECUTE`), and scopes the dry-run `deny` rule to mutating actions.
- `analyze_finops_rightsizing()` guards against `memory_request_mib <= 0`.
- `dispatch_recommendation()` restricts `EXECUTE` to `propose_gitops_pr` and safely downgrades unimplemented L2/L3 action types to `notification_only`.
- Daily Cloud Scheduler payload is pinned to `execution_mode = "notification_only"`.
- Terraform sets `GOOGLE_GENAI_USE_VERTEXAI = "true"` and exposes `var.cluster_mode` (defaulting to `"memory"` for first-run Cloud Run bootability).
- Cloud Build splits initial image push (`pipelines/cloudbuild-build.yaml`) from subsequent Cloud Run rollouts (`pipelines/cloudbuild-deploy.yaml`, with explicit `--service-account`, `--no-allow-unauthenticated`, `--update-env-vars`, and `options.logging: CLOUD_LOGGING_ONLY`), accompanied by `.gcloudignore` and `.dockerignore`.

### Remaining Production Hardening Backlog

| Priority | Component | Gap | Recommended Fix |
| :--- | :--- | :--- | :--- |
| High | `server.py` (Auth) | Trusts `X-Goog-Authenticated-User-Email` assuming an upstream IAP proxy strips spoofed headers; Cloud Scheduler / Pub/Sub send OIDC bearer tokens rather than IAP headers. | Verify `X-Goog-IAP-JWT-Assertion` cryptographically for browser users and validate Google OIDC JWT `email` claims for registered service-account callers (registering `day2-adk-invoker` as an `operator`). |
| High | `store.py` / `contacts.py` | Console users, process runs, findings, reports, remediations, runtime setting edits, and contact overrides live in process memory (`InMemoryStateStore` / `_OverrideMixin`), so they reset on restart and do not synchronize across multiple Cloud Run instances. | Implement `PlatformStateStore` and override storage on Cloud SQL (PostgreSQL) or Firestore. |
| High | `gke_tools.py` (GKE) | `KubernetesClusterDataSource` uses `use_in_cluster=True` under `--cluster_mode=gke`, which works inside GKE pods rather than directly from Cloud Run. | Authenticate to the GKE API server with Google ADC over VPC egress, or deploy on GKE with Workload Identity. |
| High | `terraform/main.tf` | `google_pubsub_subscription.day2_push` emits Pub/Sub push envelopes (`{"message": {"data": "<base64>"}}`), whereas `/v1/day2/run` expects `Day2RunRequest` JSON. | Add a dedicated `/v1/day2/pubsub` decoder endpoint. |
| Medium | `gke_tools.py` (Delivery) | `InMemoryAdminNotifier` logs report deliveries locally rather than dispatching emails/messages to the resolved Essential Contacts. | Implement `PubSubAdminNotifier` publishing to `ADMIN_REPORT_TOPIC` (granting `roles/pubsub.publisher` on `gke-day2-admin-reports` to `day2-adk-observer`) plus a downstream email/ChatOps/ITSM worker. |
| Medium | `gke_tools.py` (Connectors) | Live Cloud Monitoring SLO/P95 queries, CVE scanner feeds, and GitOps PR API creation are stubs/in-memory. | Implement behind `ClusterDataSource` and dedicated PR client/MCP adapters. |
| Low | `policies/` & CI | CI runs `opa check` syntax validation without Rego unit tests. | Add `policies/day2_guardrails_test.rego` and run `opa test policies/` in GitHub Actions. |

---

## 8. Phased Rollout Plan, Operating Model & KPIs

| Phase | Horizon | Target Mode / Tier | Key Deliverables | Exit Gate |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 0: Prep** | Weeks 1–2 | `dry_run` / `L0` | Verify GCP Essential Contacts across pilot projects, enable read-only IAM, run offline `dry_run` previews to confirm recipient mapping with zero spam. | Security and project owners approve IAM, IAP access, and resolved contact lists. |
| **Phase 1: Foundation** | Months 1–2 (Q1) | `notification_only` / `L0` | Deploy runtime + web console behind IAP; activate parallel SRE triage and scheduled Essential Contacts reports for 1–2 non-Tier-0 projects. | Weeks 1–4 MTTR and FinOps baselines captured; triage accuracy signed off by SRE. |
| **Phase 2: PR Copilot** | Months 3–4 (Q2) | `automatic` / `L1` (non-prod & Tier-2) | Enable `drift_iac_loop` and FinOps rightsizing PR generation with manual review queue in the web UI. | Target PR acceptance rate met; zero incidents from proposed PRs. |
| **Phase 3: Bounded Autonomy & SecOps** | Months 5–6 (Q3) | `automatic` / `L2`–`L3` | Assisted 1-click/UI execution, orphan-resource cleanup, and canary CVE patching with auto-rollback. | FinOps savings verified on billing; CVE remediation SLA validated by SecOps. |
| **Phase 4: Multi-Project Scale** | Months 7–12 (Q4) | Tier-policy driven (`L1`–`L3`) | Folder/org-wide Essential Contacts onboarding, peak-event readiness drills, and self-service console access per project team. | Majority coverage of target projects and stable peak-event operations. |

- **Enabling Core Pod (4–5 specialists):** 1 Platform Lead, 1 SRE / Infrastructure Engineer, 1 AI / ADK Engineer, and 1–2 shared FinOps & SecOps advisors.
- **Target 12-Month KPIs** *(industry-reference objectives calibrated against Weeks 1–4 Phase 1 baseline)*:
  - **MTTR:** 40%–60% reduction (monthly)
  - **Day-2 reactive toil:** 30%–50% reduction (quarterly)
  - **Over-provisioned analyzed spend (FinOps):** 15%–25% savings (monthly)
  - **Critical reachable CVE remediation window:** > 50% reduction (monthly)
- **Key Risks & Mitigations:** Hallucination/bad change (3-mode gating, `LoopAgent`, `0.85` confidence, mandatory dry-run, Tier-0 approval lock); alert/email fatigue (start in `dry_run`, category-specific Essential Contacts filtering, `>= 15%` FinOps materiality floor); runaway LLM cost (`gemini-2.5-flash` default, `gemini-2.5-pro` only where deep reasoning is needed); unauthorized UI access (internal ingress + IAP + fail-closed RBAC + project scoping + `Day2Audit`).
