# Technical Specification: Multi-Service GCP Day-2 Agentic Engineering Platform (Gemini + Google ADK)

- **Version:** 0.11.2
- **Status:** Draft — Sanitized Reference Blueprint
- **Target Scope:** Existing **GKE**, **Cloud Run**, **Cloud SQL**, **GCE**, **Dataproc**, and **Vertex AI** workloads across a single GCP project (`single_project`), multiple explicit projects (`multi_project`, selectable via organization project checkboxes in the UI), a GCP folder (`folder`), or an entire GCP organization (`organization`) — with **no GKE cluster required at deploy time** and **zero default GCP service accounts** (dedicated `day2-adk-builder`, `day2-adk-observer`, and `day2-adk-invoker` SAs)
- **Core Stack:** Python 3.12, Gemini (`gemini-2.5-flash`, `gemini-2.5-pro`), Google Agent Development Kit (ADK), Google Cloud Asset Inventory v1 (`google-cloud-asset>=4.5.0`), Google Cloud Essential Contacts v1 (`google-cloud-essential-contacts>=1.15.0`), Security Command Center v1 (`google-cloud-securitycenter>=1.48.0`), Artifact Analysis (`google-cloud-containeranalysis>=2.23.0`), Cloud Monitoring v3 (`google-cloud-monitoring>=2.32.0`), FastAPI, vanilla HTML/CSS/JS management console, Open Policy Agent (OPA / Rego), Terraform, Google Cloud Run v2, Pub/Sub, Cloud Scheduler

---

## 1. Executive Summary & Problem Statement

While Day-1 infrastructure provisioning is largely automated via Infrastructure as Code (IaC) and CI/CD pipelines, Day-2 operations account for the majority of ongoing operational effort and incident risk (commonly estimated at ~75% of lifecycle effort across large-scale cloud platforms, especially around seasonal traffic peaks).

This platform overlays a **non-invasive, brownfield-first agentic control plane** onto existing **GKE**, **Cloud Run**, **Cloud SQL**, **GCE**, **Dataproc**, and **Vertex AI** deployments—across a single project, multiple projects, a folder, or an entire GCP organization—without requiring a pre-configured GKE cluster at deploy time and without rewriting applications or replacing Day-1 pipelines. Specialized Google ADK agents sit behind a mandatory guardrail engine (`PolicyGate`) with:
- **Bounded Autonomy (`L0`–`L3`)** paired with **three explicit operating modes**: **Dry Run** (`dry_run`), **Notification Only / Report** (`notification_only`), and **Automatic** (`automatic`).
- **Per-service FinOps Foundation governance**, **predictive Smoke Detector metric forecasting**, and **CVE / security posture analysis** routed behind pluggable read-only GCP connectors.
- **Per-project Google Cloud Essential Contacts delivery**, routing every report dynamically to verified recipients subscribed to the matching GCP `NotificationCategory` for that project (including contacts inherited from parent folders or organizations).
- **A built-in 7-tab management web interface** served directly by FastAPI to inspect/export reports, explore FinOps Foundation assessments and Smoke Detector trend forecasts, configure the operating mode/scope/thresholds, launch or cancel workflows, manage console users and project contact overrides, review scan results/audit logs, and manually approve, dry-run, execute, or reject remediations.

### Operational Gaps Addressed
1. **Configuration Drift:** Emergency manual infrastructure or cluster changes diverge from GitOps/Terraform desired state.
2. **Slow Multi-Signal Incident Triage:** SREs manually correlate metrics, logs, Kubernetes events, and recent rollouts.
3. **Reactive Outage Detection:** Static threshold alerts fire only after saturation hits; predictive trend and EWMA anomaly forecasting surfaces exhaustion and latency spikes earlier.
4. **Defensive Over-Provisioning & FinOps Maturity Gaps:** Static peak allocations, missing cost-allocation labels, legacy machine families, long-lived batch clusters, and missed CUD/Spot opportunities persist without service-specific FinOps Foundation evaluations.
5. **Vulnerability & Posture Debt (SecOps):** Image, OS, and managed-service CVEs plus baseline misconfigurations lack exploit-aware, tier-weighted prioritization and compensating-control routing when no fix exists.
6. **Multi-Project Ownership Routing:** Static shared inboxes miss project-specific SRE, FinOps, and Security owners; resolving Google Cloud Essential Contacts removes manual distribution drift.

---

## 2. Scope: Implemented vs. Production Roadmap

| Capability | Current Implementation (`v0.8.0`) | Target Production State |
| :--- | :--- | :--- |
| Multi-agent ADK orchestration | Implemented (`agents.py`) with `LlmAgent`, `SequentialAgent`, `ParallelAgent`, `LoopAgent` | Persistent session/memory backend (e.g., Vertex AI Agent Engine) |
| Three canonical operating modes | Implemented (`dry_run`, `notification_only`, `automatic`) with request-scoped `ContextVar` overrides | Same, backed by persisted configuration across Cloud Run instances |
| Bounded autonomy engine & OPA parity | Implemented (`guardrails.py`) + aligned Rego v1 policy with per-action `action_min_level` (`policies/day2_guardrails.rego`) | Add distributed circuit breaker, per-window change budgets, inline OPA evaluation, and `opa test` fixtures |
| Per-project Essential Contacts lookup | Implemented (`contacts.py`) via `EssentialContactsServiceClient.compute_contacts` (`GcpEssentialContactsResolver`) + `InMemoryEssentialContactsResolver` + project-local manual overrides | Add short TTL response cache and folder/org project discovery (e.g., Cloud Asset Inventory) |
| Management web interface & REST API | Implemented (`gke_day2_platform/web/` + FastAPI `/v1/*` routes) with zero CDN dependencies, Global External HTTPS Load Balancer + Serverless NEG + Google Cloud IAP (`iap_strict` JWT & OIDC verification), and RBAC (`viewer`, `operator`, `admin`) | Optional Cloud Armor WAF rules & multi-region failover |
| State persistence | Protocol-backed `InMemoryStateStore` (`store.py`) for users, runs, findings, reports, and remediations | Managed Cloud SQL (PostgreSQL) or Firestore implementation of `PlatformStateStore` |
| Report delivery transport | `InMemoryAdminNotifier` logging `EssentialContactsReportPublished` with resolved recipient list | Pub/Sub publisher writing to `gke-day2-admin-reports` feeding an email/SMTP, ChatOps, or ITSM fan-out worker |
| Multi-project, folder & org scope | Implemented (`cloud_resources.py`) for `single_project`, `multi_project`, recursive `folder` (`folders/{folder_id}`), and recursive `organization` project discovery via `AssetServiceClient.search_all_resources` (`cloudresourcemanager.googleapis.com/Project`, `state:ACTIVE`) | Add periodic discovery caching and optional project exclude-label filters |
| Multi-service inventory (6 GCP services) | Implemented across `gke` (`container.googleapis.com/Cluster`, discovered automatically via Cloud Asset Inventory without needing a configured GKE cluster or kubeconfig), `cloud_run` (`run.googleapis.com/Service`), `cloud_sql` (`sqladmin.googleapis.com/Instance`), `gce` (`compute.googleapis.com/Instance`), `dataproc` (`dataproc.googleapis.com/Cluster`), and `vertex_ai` (`aiplatform.googleapis.com/Endpoint`) with shared FinOps, drift, SRE, forecasting, and security evaluators | Enrich with Cloud Monitoring P95 metrics, Cloud Logging queries, and Admin Activity diffs per service |
| GKE Deployment, Event & ReplicaSet reads | Optional Kubernetes Python client (`KubernetesClusterDataSource`) for deep in-cluster Deployment reads + multi-project `InMemoryClusterDataSource`; Cloud Run deployments discover GKE clusters natively via `inventory_mode="gcp"` without needing any GKE cluster at install time | Optional Cloud Run-to-GKE ADC auth over VPC egress when Pod/Deployment-level inspection is desired |
| Per-service FinOps Foundation modules | Implemented (`gke_day2_platform/finops/{common,gke,cloud_run,cloud_sql,gce,dataproc,vertex_ai}.py`) aligned to FinOps Foundation domains/capabilities (`Allocation`, `Workload Optimization`, `Rate Optimization`, `Architecting & Workload Placement`, `Sustainability`) with reference list-price USD estimates (`reference_list_estimate_usd`) and capped per-resource savings aggregation | Join BigQuery Cloud Billing Export (FOCUS) actuals, CUD/SUD utilization tables, and live Cloud Monitoring P95 queries |
| Predictive Smoke Detector forecasting | Implemented (`gke_day2_platform/smoke_detector.py`) using OLS linear regression (time-to-breach), prior-window EWMA z-score spike detection, and slope acceleration with `InMemoryMetricSeriesProvider` and read-only `GcpCloudMonitoringSeriesProvider` (`--telemetry_mode=memory\|gcp`) | Add seasonal decomposition (day-of-week/traffic peaks), alert deduplication/suppression windows, and continuous polling via Cloud Scheduler |
| CVE analysis, posture baselines & scanners | Implemented (`security.py`) with 12 deterministic posture baseline checks, exploit-aware priority scoring, actionable recommendations/patch templates, and read-only live SCC v1 + Artifact Analysis connectors selectable via `--security_mode` (`memory` \| `baseline` \| `gcp`) | Add finding suppression/SLA tracking, VEX/EPSS enrichment, and Cloud Monitoring / Managed Prometheus P95 metrics |
| GitOps PR & canary remediation executors | In-memory ledgers gated by `PolicyGate` (`propose_gitops_pull_request` -> `status: "pr_proposed"` in `proposed_prs`; `propose_canary_patch_plan` -> `status: "canary_plan_recorded"` in `scheduled_patches` at `L3`). Neither calls an external Git provider, Cloud Deploy, or OS Patch Management API yet; unfixable CVEs and unimplemented executors always route to `notification_only`. | Authenticated Git provider PR creation + verified L2 ChatOps executors and L3 Cloud Deploy / OS Patch Management canary controllers with auto-rollback |

---

## 3. System Architecture

```mermaid
flowchart LR
  subgraph UsersAndTriggers["Users & Event Triggers"]
    Browser["Operator / Admin Browser\n(Google Cloud Account Sign-In)"]
    ChatOps["ChatOps / API Caller"]
    PubSubIn["Pub/Sub: gke-day2-events"]
    Sched["Cloud Scheduler\n(Daily 06:00 · notification_only)"]
  end

  subgraph EdgeLB["Global External HTTPS Load Balancer + IAP"]
    LB["HTTPS LB (443) + Managed SSL\n+ HTTP->HTTPS Redirect (80)"]
    IAP["Identity-Aware Proxy (IAP)\nroles/iap.httpsResourceAccessor"]
    NEG["Serverless NEG\n(gke-day2-adk-neg)"]
    Browser --> LB --> IAP --> NEG
  end

  subgraph Runtime["Cloud Run v2 (INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER) — FastAPI"]
    UI["Static Console (/, /static/* · 7 tabs)\nSetup · Processes · FinOps · Smoke Detector · Reports · Remediations · Users"]
    Auth["GoogleAuthVerifier (auth.py)\nIAP JWT + Google OIDC"]
    RBAC["RBAC Guard\n(viewer/operator/admin · project scope)"]
    API["REST API (/v1/*)"]
    Store["PlatformStateStore\n(Users · Runs · Findings · Reports · Remediations)"]
    Orch["day2_orchestrator (Flash)\n├─ sre_triage_pipeline (Parallel Flash -> Pro)\n├─ smoke_detector_agent (Pro)\n├─ drift_iac_loop (Loop max 3: Pro -> Flash)\n├─ finops_pipeline (Seq: Flash -> Flash)\n└─ secops_cve_agent (Pro)"]
    Gate["PolicyGate (L0–L3 + ContextVar Mode)\ndry_run | notification_only | automatic"]
    Tools["GkeDay2Toolset (22 public methods)"]
    Engines["Domain Engines\ncloud_resources · contacts · finops/ (6 services)\nsecurity (baselines + SCC/AA) · smoke_detector"]
    NEG --> UI --> API
    ChatOps & PubSubIn & Sched --> API
    API --> Auth --> RBAC
    RBAC --> Store & Orch & Tools
    Orch --> Gate --> Tools
    Tools --> Engines
  end

  subgraph Targets["GCP Services & External Targets"]
    CAI["Cloud Asset Inventory v1\n(Org discovery + 6 services)"]
    EC["Essential Contacts API v1\n(projects/*/contacts:compute)"]
    SCC["Security Command Center v1\n& Artifact Analysis"]
    MON["Cloud Monitoring v3\n(ListTimeSeries)"]
    GKE["Existing GKE Clusters"]
    Ledgers["Remediation Ledgers (automatic)\nL1+ PR · L3 Canary Plan"]
    PubSubOut["Pub/Sub: gke-day2-admin-reports\n(notification_only fan-out)"]
    Logs["Cloud Logging (Day2Audit)"]
  end

  Engines -->|roles/cloudasset.viewer| CAI
  Engines -->|roles/essentialcontacts.viewer| EC
  Engines -->|SCC / AA viewer| SCC
  Engines -->|roles/monitoring.viewer| MON
  Tools -->|Read-only L0| GKE
  Tools -->|EXECUTE| Ledgers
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
| `finops_analyzer` | `LlmAgent` (inside `SequentialAgent`) | `gemini-2.5-flash` | `finops_recommendations` | Invokes `evaluate_scope_finops` across the 6 dedicated FinOps Foundation service modules. |
| `finops_pr_proposer` | `LlmAgent` (inside `SequentialAgent`) | `gemini-2.5-flash` | — | Dispatches with `BILLING,TECHNICAL` Essential Contacts categories. |
| `secops_cve_agent` | `LlmAgent` | `gemini-2.5-pro` | — | CVE reachability/tier ranking; dispatches with `SECURITY,TECHNICAL`. |
| `smoke_detector_agent` | `LlmAgent` | `gemini-2.5-pro` | — | Runs `run_smoke_detector` forecasting; dispatches `critical_imminent` / `warning_trending` with `TECHNICAL_INCIDENTS,TECHNICAL`. |

### 3.2 Hierarchy Scopes & Covered GCP Services (`cloud_resources.py`)

| Scope Value (`ScopeType`) | Required Input | Project Resolution Behavior | Terraform IAM Mode |
| :--- | :--- | :--- | :--- |
| `single_project` *(default)* | Exactly 1 `project_id` | Evaluates only that project. | `google_project_iam_member.observer_roles` on `var.project_id`. |
| `multi_project` | `>= 1` `project_ids` | Deduplicates and evaluates every listed project. | Adds `google_project_iam_member.multi_project_observer_roles` for every extra project in `var.target_project_ids`. |
| `folder` | Numeric `folder_id` (optional `folders/` prefix stripped) | Recursively queries Cloud Asset Inventory `SearchAllResources` on `folders/{folder_id}` (`asset_types=["cloudresourcemanager.googleapis.com/Project"]`, `query="state:ACTIVE"`), covering sub-folders. | Adds `google_folder_iam_member.folder_observer_roles` (including `roles/resourcemanager.folderViewer`). |
| `organization` | Numeric `organization_id` (optional `organizations/` prefix stripped) | Recursively queries Cloud Asset Inventory `SearchAllResources` on `organizations/{org_id}` (`asset_types=["cloudresourcemanager.googleapis.com/Project"]`, `query="state:ACTIVE"`), covering all nested folders. | Adds `google_organization_iam_member.org_observer_roles` (including `roles/resourcemanager.organizationViewer`). |

| Service (`ResourceType`) | Cloud Asset Inventory Type | Least-Privilege Viewer Role | Shared Day-2 Evaluations |
| :--- | :--- | :--- | :--- |
| `gke` | `container.googleapis.com/Cluster` (+ optional Kubernetes client for Deployments) | `roles/container.viewer` | SRE triage, drift, FinOps Foundation, Smoke Detector, CVE/posture scoring |
| `cloud_run` | `run.googleapis.com/Service` | `roles/run.viewer` | Same evaluations (container rightsizing, `min_instances`/`cpu_idle`, public ingress/SA/`:latest` posture, container CVEs, distribution memory/CPU/latency forecasting) |
| `cloud_sql` | `sqladmin.googleapis.com/Instance` | `roles/cloudsql.viewer` | Same 4 evaluations (e.g., connection saturation, version/`public_ip` drift, tier rightsizing, advisories/posture) |
| `gce` | `compute.googleapis.com/Instance` | `roles/compute.viewer` | Same 4 evaluations (e.g., health probes, OS/machine-type drift, VM rightsizing, OS CVEs) |
| `dataproc` | `dataproc.googleapis.com/Cluster` | `roles/dataproc.viewer` | Same 4 evaluations (e.g., worker readiness, image/`idle_delete_ttl` drift, idle worker rightsizing, Spark/image CVEs) |
| `vertex_ai` | `aiplatform.googleapis.com/Endpoint` | `roles/aiplatform.viewer` | Same 4 evaluations (e.g., prediction latency/queue errors, container/replica drift, endpoint rightsizing, runtime CVEs) |

*(Discovery additionally uses `roles/cloudasset.viewer`, and live vulnerability/posture collection adds `roles/securitycenter.findingsViewer` and `roles/containeranalysis.occurrences.viewer`. During `multi_project` and `organization` runs, findings are evaluated and dispatched strictly **per project**, so each project's Essential Contacts receive only their own project's reports, tagged with `resource_type` and `resource_name`.)*

### 3.3 CVE Analysis, Security Posture Baselines & Mode Routing (`security.py`)

#### Priority Scoring Formula
All CVE and posture findings are deduplicated by `(project_id, resource_type, resource_name, finding_id)` and ranked descending using `security.compute_priority_score`:

$$\text{priority\_score} = \text{round}(\text{cvss} + \text{tier\_bonus} + \text{exposure\_bonus} + \text{fix\_bonus} + \text{exploit\_bonus},\ 2)$$

- `tier_bonus`: `3.0` for `tier-0`, otherwise `1.5`.
- `exposure_bonus`: `2.5` when internet-exposed (`ATTACK_VECTOR_NETWORK` for SCC CVEs), otherwise `0.0`.
- `fix_bonus`: `1.0` when an upstream fix or fixed package version exists, otherwise `0.0`.
- `exploit_bonus`: `2.0` when known exploitation is flagged (`observed_in_the_wild` or SCC `exploitation_activity` in `{"WIDE", "CONFIRMED"}`), otherwise `0.0`.
- Canonical severity buckets (`severity_from_cvss`): `CRITICAL` (≥ `9.0`), `HIGH` (≥ `7.0`), `MEDIUM` (≥ `4.0`), `LOW` (`< 4.0`).

#### Security Scanner Modes (`--security_mode` / `var.security_mode`)

| `security_mode` | Active Scanners | GCP APIs Required | Intended Use |
| :--- | :--- | :--- | :--- |
| `memory` *(default)* | `PostureBaselineScanner` + seeded CVE fixtures (includes `CVE-2026-4305` exploited kernel CVE and `CVE-2026-4507` unfixable Vertex AI CVE) | None | Offline unit tests, demos, and safe first deploy. |
| `baseline` | `PostureBaselineScanner` only on active resource snapshots | None beyond inventory | Posture hardening across all 5 services without paid SCC tiers. |
| `gcp` | `CompositeSecurityScanner` (`PostureBaselineScanner` + `GcpSecurityCommandCenterScanner` + `GcpArtifactAnalysisScanner`) | `securitycenter.googleapis.com`, `containeranalysis.googleapis.com` | Live ACTIVE SCC v1 findings (`projects/{project_id}/sources/-`) plus Artifact Analysis Grafeas `VULNERABILITY` occurrences (`google.cloud.devtools.containeranalysis_v1`). |

#### Deterministic Posture Baseline Rules (`evaluate_posture_baselines`)

| Rule ID | Service | Trigger Condition | Default Severity / Action |
| :--- | :--- | :--- | :--- |
| `POSTURE-SQL-001` | `cloud_sql` | `config.public_ip == "true"` | `HIGH` (8.6) / `propose_gitops_pr` |
| `POSTURE-SQL-002` | `cloud_sql` | `config.backup_enabled == "false"` | `MEDIUM` (6.1) / `propose_gitops_pr` |
| `POSTURE-SQL-003` | `cloud_sql` | `config.require_ssl == "false"` | `HIGH` (7.5) / `propose_gitops_pr` |
| `POSTURE-GCE-001` | `gce` | `config.shielded_vm == "false"` | `MEDIUM` (6.5) / `propose_gitops_pr` |
| `POSTURE-GCE-002` | `gce` | `config.public_ip == "true"` | `HIGH` (7.8) / `propose_gitops_pr` |
| `POSTURE-DP-001` | `dataproc` | `config.idle_delete_ttl` in `("none", "0s")` | `MEDIUM` (5.8) / `propose_gitops_pr` |
| `POSTURE-DP-002` | `dataproc` | `config.internal_ip_only == "false"` | `HIGH` (7.6) / `propose_gitops_pr` |
| `POSTURE-VAI-001` | `vertex_ai` | `version` ends with `:latest` | `HIGH` (7.4) / `propose_gitops_pr` |
| `POSTURE-RUN-001` | `cloud_run` | `config.allow_unauthenticated == "true"` and `config.ingress == "all"` | `HIGH` (8.1) / `propose_gitops_pr` |
| `POSTURE-RUN-002` | `cloud_run` | `version` ends with `:latest` | `HIGH` (7.3) / `propose_gitops_pr` |
| `POSTURE-RUN-003` | `cloud_run` | `config.service_account` ends with `-compute@developer.gserviceaccount.com` | `MEDIUM` (6.4) / `propose_gitops_pr` |
| `POSTURE-GKE-001` | `gke` | `version` ends with `:latest` | `HIGH` (7.2) / `propose_gitops_pr` |

#### Action Mapping & Three-Mode Remediation Behavior
- Fixable `gke`, `cloud_sql`, and `vertex_ai` CVEs plus all posture baseline findings map to `propose_gitops_pr` (min level `L1_PR_COPILOT`, workflow confidence `0.90`).
- Fixable `gce` and `dataproc` CVEs map to `canary_patch_deploy` (min level `L3_BOUNDED`, workflow confidence `0.90`).
- Unfixable CVEs (`fix_available = False`) attach compensating-control guidance (ingress restriction, least-privilege IAM, workload isolation, advisory monitoring), map to `publish_admin_report` (workflow confidence `0.50`), and **never** auto-execute — even in `automatic` mode at `L3`.
- Across the three canonical modes:
  - `dry_run`: runs full scanning, recommendation, patch template synthesis, and Essential Contacts resolution; saves `simulated_dry_run` preview reports and `dry_run_preview` remediations with zero mutations or external notifications.
  - `notification_only` *(Reporting)*: zero mutations; delivers per-project reports with recommendations and YAML patches strictly to each project's valid `SECURITY,TECHNICAL` (and `ALL`) Essential Contacts and creates `pending_review` remediations.
  - `automatic`: records `status: "pr_proposed"` (`proposed_prs`) for fixable `propose_gitops_pr` at `L1+` and `status: "canary_plan_recorded"` (`scheduled_patches`) for fixable `canary_patch_deploy` at `L3` when `PolicyGate` (`target_ratio <= 0.20`, `dry_run_passed = True`, `tier-0` `human_approved = True`) and `confidence >= 0.85` pass. Any finding failing policy/level/tier/confidence — or lacking an upstream fix — downgrades cleanly to `notification_only`. *(MVP ledger note: external Git provider, Cloud Deploy, and OS Patch Management APIs are not invoked yet.)*

### 3.4 Per-Service FinOps Foundation Modules (`gke_day2_platform/finops/`)

Each supported GCP service owns a dedicated evaluator module exporting `evaluate(snapshot, metrics) -> tuple[FinOpsAssessment, ...]`, wired through `EVALUATORS_BY_RESOURCE` in `finops/__init__.py` and sharing a single canonical rightsizing formula (`1.25x` P95 headroom, `>= 15%` savings floor) in `finops/common.py`.

| Module | Service | Checks & Rule IDs | FinOps Foundation Capabilities Covered |
| :--- | :--- | :--- | :--- |
| `finops/gke.py` | `gke` | `FINOPS-GKE-001` (request rightsizing), `FINOPS-GKE-002` (HPA `minReplicas` when `>= 4` replicas & CPU P95 `< 35%`), `FINOPS-GKE-003` (1-yr GKE/Compute Flexible CUD), `FINOPS-GKE-004` (Spot node selector), `FINOPS-GKE-ALLOC` | `Workload Optimization`, `Rate Optimization`, `Allocation` |
| `finops/cloud_run.py` | `cloud_run` | `FINOPS-RUN-001` (container vCPU/RAM rightsizing), `FINOPS-RUN-002` (idle `min_instances >= 2` when CPU P95 `< 35%`), `FINOPS-RUN-003` (`cpu_always_allocated=true` -> request-based `cpu_idle=true`), `FINOPS-RUN-004` (1-yr Cloud Run CUD), `FINOPS-RUN-ALLOC` | `Workload Optimization`, `Architecting & Workload Placement`, `Rate Optimization`, `Allocation` |
| `finops/cloud_sql.py` | `cloud_sql` | `FINOPS-SQL-001` (tier rightsizing), `FINOPS-SQL-002` (Cloud SQL CUD review), `FINOPS-SQL-003` (non-prod off-hours stop / `ZONAL`), `FINOPS-SQL-004` (remove public IPv4 charge), `FINOPS-SQL-ALLOC` | `Workload Optimization`, `Rate Optimization`, `Architecting & Workload Placement`, `Allocation` |
| `finops/gce.py` | `gce` | `FINOPS-GCE-001` (idle VM snapshot & stop when CPU `< 10%` & RAM `< 15%`), `FINOPS-GCE-002` (VM rightsizing), `FINOPS-GCE-003` (legacy `n1-*`/`f1-*`/`g1-*` family modernization), `FINOPS-GCE-004` (Compute CUD), `FINOPS-GCE-005` (Spot VM), `FINOPS-GCE-ALLOC` | `Sustainability`, `Workload Optimization`, `Architecting & Workload Placement`, `Rate Optimization`, `Allocation` |
| `finops/dataproc.py` | `dataproc` | `FINOPS-DP-001` (worker rightsizing), `FINOPS-DP-002` (ephemeral `idle_delete_ttl` / Serverless migration), `FINOPS-DP-003` (YARN autoscaling policy when `>= 4` workers), `FINOPS-DP-004` (Spot secondary workers), `FINOPS-DP-ALLOC` | `Workload Optimization`, `Architecting & Workload Placement`, `Rate Optimization`, `Allocation` |
| `finops/vertex_ai.py` | `vertex_ai` | `FINOPS-VAI-001` (endpoint rightsizing), `FINOPS-VAI-002` (`minReplicaCount` / Batch Prediction when `>= 2` replicas & CPU `< 35%`), `FINOPS-VAI-003` (GPU accelerator duty cycle `< 30%`), `FINOPS-VAI-004` (legacy CPU serving shape modernization), `FINOPS-VAI-005` (baseline CUD review), `FINOPS-VAI-ALLOC` | `Workload Optimization`, `Architecting & Workload Placement`, `Rate Optimization`, `Allocation` |

- **Allocation Baseline (`Understand Usage & Cost` → `Allocation`):** Flags any asset missing `cost-center`, `owner`, or `env` labels and reports fleet-wide `allocation_compliance_pct`.
- **Pricing Basis & Double-Count Cap:** Costs and savings use transparent on-demand reference USD rates tagged `pricing_basis = "reference_list_estimate_usd"` (for prioritization only — not invoiced Cloud Billing actuals). Combined estimated savings per resource are capped at that resource's estimated monthly cost so overlapping levers (e.g., rightsizing + Spot) cannot exceed 100%.
- **Mode Integration:** Running `workflow = "finops"` (or clicking **Run & Dispatch** on the **FinOps (Foundation)** tab) routes every assessment to `BILLING,TECHNICAL` Essential Contacts under `dry_run`, `notification_only`, or `automatic` (CUD commitment advisories map to `publish_admin_report` so financial commitments always stay human-approved).

### 3.5 Predictive Smoke Detector Forecasting Engine (`gke_day2_platform/smoke_detector.py`)

Evaluates chronological metric histories across all five services using three zero-dependency statistical detectors:
1. **Linear Trend Time-to-Breach (OLS):** Fits slope (`units/hour`) and $R^2$ over the lookback window (default `8h`) and projects `time_to_breach_hours` to the service metric's `critical` threshold within `horizon_hours` (default `24h`).
2. **Prior-Window EWMA Anomaly z-Score ($\alpha = 0.35$):** Fits the baseline EWMA and standard deviation strictly across `values[:-1]` so abrupt latency or saturation spikes are flagged immediately without masking the newest point (catching anomalies even before crossing the static warning threshold).
3. **Slope Acceleration:** Flags `accelerating = True` when the second half of the series climbs more than 25% faster than the first half.

- **Statuses & Dispatch:** Series are scored `0`–`100` (`risk_score`) and classified as `critical_imminent`, `warning_trending`, `watch`, or `healthy`. When `workflow = "smoke_detector"` (or `full_audit`) runs, `critical_imminent` and `warning_trending` forecasts dispatch through `dispatch_recommendation()` to `TECHNICAL_INCIDENTS,TECHNICAL` Essential Contacts across `dry_run`, `notification_only`, and `automatic` (still subject to `PolicyGate`, confidence ≥ `0.85`, and Tier-0 approval); `watch` items are recorded under scan results without paging.
- **Telemetry Modes (`--telemetry_mode` / `var.telemetry_mode`):**
  - `memory` *(default)*: 7 deterministic trajectories spanning all 6 services (`checkout-api` rising memory, `orders-pg-primary` rising connection utilization, `billing-webhook-svc` Cloud Run rising memory, `hsm-proxy-vm-01` rising disk utilization, `daily-etl-cluster` rising HDFS utilization, `fraud-scoring-endpoint` sudden p99 latency spike, and `legacy-batch-vm-01` steady healthy control).
  - `gcp`: live read-only `GcpCloudMonitoringSeriesProvider` invoking `MetricServiceClient().list_time_series` (`300s` per-metric alignment — `ALIGN_MEAN` for gauges, `ALIGN_PERCENTILE_95`/`ALIGN_PERCENTILE_99` for Cloud Run `DISTRIBUTION` metrics — reversing reverse-chronological points to ascending order, using the existing `roles/monitoring.viewer` binding) for verified descriptors (`kubernetes.io/container/memory/limit_utilization`, `run.googleapis.com/container/{memory/utilizations,cpu/utilizations}`, `run.googleapis.com/request_latencies`, `cloudsql.googleapis.com/database/{cpu/utilization,disk/utilization,network/connections}`, `compute.googleapis.com/instance/cpu/utilization`, `dataproc.googleapis.com/cluster/hdfs/storage_utilization`, `aiplatform.googleapis.com/prediction/online/{cpu/utilization,accelerator/duty_cycle}`).

---

## 4. Three Canonical Operating Modes (`ExecutionMode`)

The platform replaces earlier mode names with a single canonical 3-mode contract configured via startup flag (`--execution_mode`), Terraform (`var.execution_mode`), admin setup API (`PATCH /v1/settings`), Web UI radio selector, or per-run override (isolated to the active async task using `contextvars.ContextVar`):

| Mode | Enum Value | Cluster / GitOps Mutation | External Essential Contacts Delivery | Recorded Artifacts |
| :--- | :--- | :--- | :--- | :--- |
| **Dry Run** | `dry_run` | Blocked (simulated only) | Suppressed (`delivery_status = "simulated_dry_run"`) | Preview report (including planned recipients & patch YAML), `dry_run_preview` remediation, and `Day2Audit` log. |
| **Notification Only (Report)** *(default)* | `notification_only` | Blocked | Enabled (`delivery_status = "sent"`, or `"no_contacts_found"` if none valid) | Structured report targeted to resolved project Essential Contacts, `pending_review` remediation, and `Day2Audit` log. |
| **Automatic** | `automatic` | Permitted for `propose_gitops_pr` (`L1+`) and `canary_patch_deploy` (`L3`) passing `PolicyGate`, confidence ≥ `0.85`, and Tier-0 checks *(MVP: in-memory ledgers)* | Sent automatically on downgrade (low confidence, `L0`/insufficient tier, policy violation, unapproved `tier-0`, unfixable CVE, CUD advisory `publish_admin_report`, or unimplemented `assisted_scale` / `cleanup_unattached_resource`) | Recorded PR (`pr_proposed`) or canary plan (`canary_plan_recorded`) (`executed` remediation), or downgraded `notification_only` report + `pending_review` remediation, and `Day2Audit` log. |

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
- `before_tool_callback`: enforces per-tool minimum autonomy via immutable `_MUTATING_TOOL_MIN_LEVEL` (`propose_gitops_pull_request: L1_PR_COPILOT`, `execute_assisted_restart: L2_ASSISTED`, `propose_canary_patch_plan: L3_BOUNDED`), blocking execution whenever `effective_execution_mode != automatic` or `configured_level < required_level`.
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

*(For a full file-by-file walkthrough of all 45 repository files, exported symbols, lifecycle flows, and extension seams, see `MODULES_GUIDE.md`.)*

### 6.1 Package Layout (`gke_day2_platform/`)
- `models.py` — Enums (`ScopeType`, `ResourceType`, `AutonomyLevel`, `ExecutionMode`, `RecommendationDisposition`, `ServiceTier`, `UserRole`, `AuthMode`, `ProcessStatus`, `RemediationStatus`), frozen dataclasses (`EvaluationScope`, `CloudResourceSnapshot`, `AuthenticatedIdentity`, `ResourceDriftFinding`, `ResourceFinOpsRecommendation`, `PrioritizedSecurityFinding`, `EssentialContact`, `PlatformSettings`, `ConsoleUser`, `ProcessRun`, `FindingRecord`, `RemediationRecord`, snapshots/findings/decisions/audit), and `TypedDict` payloads.
- `auth.py` — `GoogleAuthVerifier` validating Google Cloud IAP JWT assertions (`X-Goog-IAP-JWT-Assertion`), Google OIDC Bearer tokens (Cloud Scheduler / Pub/Sub), and `iap_strict` / `iap_header` / `dev` modes.
- `cloud_resources.py` — `ProjectScopeResolver` (`InMemoryProjectScopeResolver`, `GcpProjectScopeResolver`) and `CloudResourceDataSource` (`InMemoryCloudResourceDataSource`, `GcpCloudAssetDataSource`) covering `single_project`, `multi_project`, `folder`, and `organization` across all 6 services.
- `contacts.py` — `EssentialContactsResolver` protocol, `ACTION_CONTACT_CATEGORIES`, `InMemoryEssentialContactsResolver`, and `GcpEssentialContactsResolver`.
- `finops/` — Shared FinOps Foundation helpers (`common.py`), registry (`__init__.py`), and dedicated per-service modules (`gke.py`, `cloud_run.py`, `cloud_sql.py`, `gce.py`, `dataproc.py`, `vertex_ai.py`).
- `security.py` — `SecurityScanner` protocol, `PostureBaselineScanner` (12 baseline checks), `GcpSecurityCommandCenterScanner`, `GcpArtifactAnalysisScanner`, `CompositeSecurityScanner`, `compute_priority_score`, `build_recommendation`, `prioritize_findings`, and `summarize_findings`.
- `smoke_detector.py` — Pure-Python trend/EWMA/acceleration forecasting engine, `METRIC_THRESHOLDS`, `InMemoryMetricSeriesProvider`, and `GcpCloudMonitoringSeriesProvider`.
- `guardrails.py` — `PolicyGate`, `ACTION_MIN_LEVEL`, `_MUTATING_TOOL_MIN_LEVEL`, `override_execution_mode` `ContextVar`, `Day2Audit` logging, and ADK `before_tool_callback`.
- `store.py` — `PlatformStateStore` protocol and `InMemoryStateStore`.
- `gke_tools.py` — `ClusterDataSource` and `AdminNotifier` protocols, cluster adapters, and typed ADK tools covering single/multi-project/folder/org discovery, drift, SRE, FinOps, security/CVE ranking, `list_project_essential_contacts`, `propose_gitops_pull_request`, `propose_canary_patch_plan`, `publish_admin_report`, and `dispatch_recommendation`.
- `agents.py` — `build_day2_platform_agent()` factory passing `project_id` and category routing guidance to sub-agents.
- `server.py` — Hybrid `absl.app` CLI runner, RBAC middleware helper, deterministic workflow runner, FastAPI REST API, and explicit `FileResponse` routes serving `web/`.
- `web/index.html`, `web/styles.css`, `web/app.js` — Zero-dependency, internal-VPC-safe console using strict DOM creation (`textContent` and `createElementNS` for SVG sparklines) with seven views:
  1. **Overview & Setup:** KPI cards (`mode`, `level`, tracked projects, generated reports, pending remediations) and admin form for the 3-mode radio selector, autonomy tier (`L0`–`L3`), confidence ceiling, blast-radius cap, **Default GCP Project** selector, and **Organization Projects Included in Solution** picker (GCP Organization ID + **Load Org Projects**, live search filter, **Select All** / **Clear**, selected counter, and checkboxes choosing which org projects participate in the solution).
  2. **Processes:** Manual launcher (scope selector with project checkboxes for `multi_project`, location, workflow including `finops` and `smoke_detector`, optional mode override, optional desired specs JSON) plus run history table and Cancel control.
  3. **FinOps (Foundation):** Estimated monthly reference cost/savings KPIs, allocation label compliance %, capability chip counts, service filter, per-service assessments table, and operator **Run & Dispatch** button.
  4. **Smoke Detector:** Imminent / warning / watch / monitored-series KPIs, forecast horizon selector (`6h`/`12h`/`24h`/`48h`), healthy toggle, service filter, inline SVG trend sparklines with ETA-to-breach and recommendations, and operator **Run & Dispatch Alerts** button.
  5. **Reports & Results:** Filterable Essential Contacts report list (`project_id`, `disposition`, free-text search), report detail viewer with recommended YAML patch, Markdown/JSON export downloads, manual Resend button, category-filterable scan results table, and immutable `Day2Audit` log view.
  6. **Remediations:** Status-filterable manual remediation queue with **Approve**, **Dry Run** preview, **Execute** (still enforced by `PolicyGate`), and **Reject** (with audit reason) buttons.
  7. **Users & Essential Contacts:** Per-project Essential Contacts browser (category filter + invalid toggle + admin project-local override add/remove) and admin console user management table (create, role update, enable/disable, delete).

### 6.2 Authentication & RBAC Contract
- **Public UI via External LB + Google Cloud IAP (`--auth_mode=iap_strict`, default behind LB):** Cloud Run ingress is locked to `INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER` (never directly exposed on `*.run.app`). Users authenticate with their Google Cloud account at the External HTTPS Load Balancer's IAP prompt (`roles/iap.httpsResourceAccessor`), and `auth.py` cryptographically verifies `X-Goog-IAP-JWT-Assertion` (signature, `iss == "https://cloud.google.com/iap"`, and `/projects/<number>/global/backendServices/<id>` audience) while rejecting bare spoofed `X-Goog-Authenticated-User-Email` headers.
- **Service-to-Service OIDC:** Cloud Scheduler and Pub/Sub push (`day2-adk-invoker`) authenticate via `Authorization: Bearer <oidc-jwt>`, verified against Google OIDC certs and `ALLOWED_OIDC_EMAILS`.
- **Legacy / Local Modes (`iap_header`, `dev`):** Accept `X-Goog-Authenticated-User-Email` (or `--dev_user_email` for local development).
- **Fail-closed RBAC:** Unauthenticated `/v1/*` callers receive `HTTP 401`; unknown or disabled users receive `HTTP 403` (unless `--auto_provision_iap_viewer=true` is explicitly enabled). Initial admins are seeded via `--bootstrap_admin_email`.
- Roles:
  - `viewer`: read settings, assigned projects/contacts, processes, reports (including Markdown/JSON export), results, remediations, and audit log.
  - `operator`: all `viewer` permissions plus launching/cancelling processes, resending reports, approving/executing/rejecting remediations, and calling `POST /v1/day2/run` / `POST /v1/day2/pubsub` within assigned projects.
  - `admin`: unrestricted cross-project visibility plus `PATCH /v1/settings`, project contact override add/delete, and full `/v1/users` CRUD (self-deletion blocked with `HTTP 409`).

### 6.3 REST Endpoints

| Endpoint | Min Role | Purpose |
| :--- | :--- | :--- |
| `GET /`, `/static/styles.css`, `/static/app.js` | Public static (behind IAP in prod) | Serves the management web console assets. |
| `GET /healthz` | Probe | Returns service status, `autonomy_level`, `execution_mode`, `scope_type`, `contacts_mode`, `inventory_mode`, `security_mode`, `telemetry_mode`, `auth_mode`, and `public_lb_enabled`. |
| `GET /v1/auth/session` | Authenticated | Returns verified Google account session state (`authenticated`, `authorized`, `email`, `auth_method`, `iap_logout_url`, and `user`). |
| `GET /v1/me` | `viewer` | Returns the active `ConsoleUser` record + auth metadata. |
| `GET /v1/settings` / `PATCH /v1/settings` | `viewer` / `admin` | Reads or updates active operating mode, autonomy tier, thresholds, and default project ID. |
| `GET /v1/scope/preview` | `viewer` | Expands `scope_type`, `project_ids`, and `organization_id` into target project IDs (enforcing non-admin project assignment). |
| `GET /v1/projects` | `viewer` | Lists visible GCP projects (accepting optional `?organization_id=&folder_id=` for live Cloud Asset Inventory org/folder project discovery), known clusters, `selected_project_ids`, and per-project `selected` flags for the UI checkbox selector. |
| `GET /v1/resources` | `viewer` | Lists unified multi-service snapshots (`?project_id=&resource_types=&location=`). |
| `GET /v1/security/summary` | `viewer` | Returns prioritized CVE + posture findings with `security_mode`, `by_severity`, `by_kind`, `fixable_count`, and `exploited_count` (`?scope_type=&project_ids=&organization_id=&resource_types=`). |
| `GET /v1/finops/summary` | `viewer` | Returns per-service FinOps Foundation assessments, reference monthly cost/savings totals, allocation label compliance %, and domain/capability breakdowns (`?scope_type=&project_ids=&organization_id=&resource_types=`). |
| `GET /v1/smoke-detector/forecast` | `viewer` | Returns Smoke Detector early-warning forecasts and counts (`?scope_type=&project_ids=&organization_id=&resource_types=&horizon_hours=24&include_healthy=false`). |
| `GET /v1/projects/{project_id}/contacts` | `viewer` | Resolves effective Essential Contacts (`?categories=ALL&include_invalid=false`). |
| `POST /v1/projects/{project_id}/contacts` | `admin` | Adds or replaces a project-local manual contact override. |
| `DELETE /v1/projects/{project_id}/contacts/{email}` | `admin` | Removes a project-local manual contact override. |
| `GET /v1/processes` / `POST /v1/processes` | `viewer` / `operator` | Lists runs or triggers `full_audit`, `sre_triage`, `smoke_detector` (optional `horizon_hours`, `0 < h <= 168`), `drift_check`, `finops`, or `secops`. |
| `POST /v1/processes/{run_id}/cancel` | `operator` | Cancels a `queued` or `running` process (`HTTP 409` otherwise). |
| `GET /v1/reports` / `GET /v1/reports/{id}` | `viewer` | Lists (filterable by `project_id`, `resource_type`, `disposition`, `q`) or retrieves a single report. |
| `GET /v1/reports/{id}/export?format=md\|json` | `viewer` | Downloads a report as Markdown or JSON attachment. |
| `POST /v1/reports/{id}/resend` | `operator` | Re-resolves project Essential Contacts and resends (`HTTP 409` in `dry_run`). |
| `GET /v1/results` / `GET /v1/audit` | `viewer` | Returns diagnostic findings (`project_id`, `resource_type`, `category` [`sre`, `smoke_detector`, `drift`, `finops`, `cve`, `posture`], `run_id` filters) and `Day2Audit` records. |
| `GET /v1/remediations` | `viewer` | Lists tracked remediations (`project_id`, `resource_type`, `status` filters). |
| `POST /v1/remediations/{id}/approve` | `operator` | Marks `human_approved = true` with actor and timestamp. |
| `POST /v1/remediations/{id}/execute` | `operator` | Runs `dispatch_recommendation` with `{"dry_run": true\|false}` (`HTTP 409` for live call in `dry_run`). |
| `POST /v1/remediations/{id}/reject` | `operator` | Marks remediation `rejected` with mandatory `reason`. |
| `GET/POST /v1/users`, `PATCH/DELETE /v1/users/{id}` | `admin` | Full RBAC user lifecycle management. |
| `POST /v1/day2/run` | `operator` | Runs a free-form prompt through the ADK `InMemoryRunner` with strict `ExecutionMode` validation (`HTTP 422` on invalid values). |
| `POST /v1/day2/pubsub` | `operator` | Decodes Pub/Sub base64 push envelopes (`{"message": {"data": "..."}}`) and dispatches through `POST /v1/day2/run`. |

---

## 7. Security, OPA Policy & Remaining Hardening Backlog

### Key Improvements Delivered (`v0.2.0`–`v0.5.0`)
- **`v0.2.0`–`v0.2.1`:** Request-scoped `execution_mode` overrides via `contextvars.ContextVar`, canonical 3-mode Pydantic validation (`HTTP 422`), OPA v1 Rego parity, `memory_request_mib <= 0` guard, daily Cloud Scheduler payload pinned to `notification_only`, `GOOGLE_GENAI_USE_VERTEXAI = "true"`, `var.cluster_mode`, split Cloud Build pipelines (`cloudbuild-build.yaml` vs. `cloudbuild-deploy.yaml`), and `.gcloudignore`/`.dockerignore`.
- **`v0.3.0`:** Added `single_project`, `multi_project`, and recursive `organization` scope resolution via Cloud Asset Inventory v1, expanded evaluations to Cloud SQL, GCE, Dataproc, and Vertex AI with conditional Terraform multi-project/org IAM, comma-safe `--args=^##^...` escaping, and per-project Essential Contacts isolation.
- **`v0.4.0`:** Added `security.py` (9 posture baseline checks, `+2.0` known-exploitation weighting, read-only SCC v1 and Artifact Analysis connectors, `--security_mode`), `propose_canary_patch_plan` (`L3`), per-tool `_MUTATING_TOOL_MIN_LEVEL` callback checks, `human_approved` forwarding on `propose_gitops_pull_request`, unfixable CVE compensating-control routing, and `GET /v1/security/summary`.
- **`v0.5.0`:** Added the dedicated 5-service FinOps Foundation package (`gke_day2_platform/finops/`) with capped reference savings and label-compliance tracking (`GET /v1/finops/summary`), the pure-Python Smoke Detector forecasting module (`smoke_detector.py`) with Cloud Monitoring v3 `ListTimeSeries` (`--telemetry_mode`, `GET /v1/smoke-detector/forecast`), `smoke_detector_agent`, the **FinOps (Foundation)** and **Smoke Detector** web console tabs with inline SVG sparklines, and `MODULES_GUIDE.md`.
- **`v0.6.0`:** Removed the install-time GKE cluster variable (`gke_cluster_name` / `TARGET_GKE_CLUSTER` / `CLUSTER_NAME`) and enabled automatic Cloud Asset Inventory discovery of `container.googleapis.com/Cluster` across the selected scope; added `folder` scope (`folders/{folder_id}` + `google_folder_iam_member` + `roles/resourcemanager.folderViewer`); added `cloud_run` (`run.googleapis.com/Service`, `roles/run.viewer`, `finops/cloud_run.py`, `POSTURE-RUN-001`..`003`, Cloud Run SCC/Artifact Analysis mapping, and Cloud Run `DISTRIBUTION` metric aligners in Smoke Detector).
- **`v0.7.1` (Public UI + External LB + Google Auth):** Exposed the web console publicly through a Global External HTTPS Application Load Balancer (`EXTERNAL_MANAGED`) + Serverless NEG + Google Cloud Identity-Aware Proxy (`iap` block with optional `iap_oauth2_client_id`/`iap_oauth2_client_secret` for `hashicorp/google ~> 5.30`), locked Cloud Run ingress to `INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`, added `auth.py` cryptographic IAP JWT & Google OIDC verification (`--auth_mode=iap_strict`), `--bootstrap_admin_email`, `--auto_provision_iap_viewer`, `GET /v1/auth/session`, `POST /v1/day2/pubsub`, and UI Google account session / switch-account UX.
- **`v0.7.2` (Security Hardening):** Enforced fail-closed RBAC for non-admins with empty `assigned_projects`, scoped `GET /v1/audit` per user/project, disabled default `@example.com` seeding and unauthenticated OpenAPI/Swagger endpoints in `iap_strict`, added strict HTTP security headers (CSP, `X-Frame-Options`, HSTS, `Cache-Control: no-store`), switched `pipelines/Dockerfile` to a non-root `app` user, enforced TLS 1.2+ `MODERN` SSL policy and backend access logging on the External LB, and tightened OIDC/IAP/email/log-injection validation.
- **`v0.7.3` (Cloud Build Staging & Console Resilience):** Added a dedicated regional GCS Cloud Build staging bucket (`google_storage_bucket.day2_build_staging`) with scoped `roles/storage.objectAdmin` for `day2-adk-builder`, handled live GCP Essential Contacts API errors gracefully in `contacts.py`, defaulted all console project pickers to `default_project_id`, and switched `refreshAll()` to `Promise.allSettled()` so individual panel errors never break console login.
- **`v0.8.0` (Dark Platform Engineering Cockpit UI & Redeploy Guide):** Redesigned the zero-CDN console into a dark Platform Engineering Cockpit with a left vertical icon navigation rail, DORA-style metric tiles, 6-service health strip, pure-SVG honeycomb health heatmaps, dual pure-SVG vulnerability/posture donut charts, compact pipeline executions table, and added `REDEPLOY_GUIDE.md`.
- **`v0.8.1` (Cloud Shell-Hardened Deployment & Safe Redeploys):** Switched `pipelines/cloudbuild-deploy.yaml` to `gcloud run services update --image=...` so redeploys never wipe Terraform-managed Cloud Run args (`--bootstrap_admin_email`, `--scope_type`, `--execution_mode`, env vars), and added `scripts/deploy.sh` with Cloud Shell/`gcloud` preflight verification (`--check`), automatic regional staging bucket + builder IAM provisioning (removing `terraform output` fragility), `-parallelism=1` Terraform safeguards in Cloud Shell, approval prompts, and post-deploy verification/rollback.
- **`v0.8.2` (Full-Screen Login Page Gate):** Added a dedicated dark full-screen Login Page (`#login-screen`) displayed before entering the Platform Engineering Cockpit, showing live Google Cloud IAP session verification, verified user identity/role, **Enter Platform** / **Sign in with Google Cloud**, **Switch Google Account** (`/_gcp_iap/clear_login_cookie`), and a topbar **Login Page** return button.
- **`v0.8.3` (Admin-Scoped Org/Folder Discovery Hardening):** Restricted ad-hoc `GET /v1/projects?organization_id=...` and `?folder_id=...` discovery queries to `admin` users (`HTTP 403` for non-admins) and handled Cloud Asset Inventory permission errors gracefully without exposing raw `HTTP 500` stack traces.
- **`v0.8.4` (Per-Project Cloud Asset Inventory Resilience):** Handled per-project `PermissionDenied` / API errors gracefully in `GcpCloudAssetDataSource.get_resources()` so a single restricted or API-disabled project in a multi-project organization scope logs a warning and is skipped instead of causing an `HTTP 500`.
- **`v0.9.0` (Executive & SRE Lead PDF Run Reports):** Added `gke_day2_platform/pdf_report.py` (`reportlab`) and `GET /v1/processes/{run_id}/report.pdf` generating boardroom-ready Executive + SRE Lead multi-page PDF reports (KPI callouts, risk posture, domain/project breakdown, severity-prioritized technical findings register, remediation/patch queue, and Essential Contacts governance trail), enriched `/v1/processes` with finding counts and severity breakdowns, and added **Findings Qty** badges + **Download PDF** links to the Runs tab and Cockpit.
- **`v0.9.1` (Dedicated Security — CVEs & Patching Tab):** Added a dedicated **Security** sidebar tab (`#tab-security`) separating the **CVE & Patching Queue** (with service/severity/patchable filters, CVSS/priority scoring, package patch versions, exploit/exposure badges, YAML patch inspector, and one-click CVE scan trigger) from **Security Posture Baselines** and general resource discovery.
- **`v0.10.0` (IDP Platform Engineering Cockpit UX):** Added a `Ctrl+K` Global Command Palette, Persona View Presets (`Unified Cockpit`, `Executive`, `SRE Lead`, `FinOps`, `SecOps`), 4 actionable Bronze/Silver/Gold Platform Maturity Scorecards, a slide-over Contextual Service Inspector Drawer for all 6 GCP services, and a live topbar data freshness indicator.
- **`v0.11.0` (Cloud Firestore Persistence — Free Tier):** Implemented `FirestoreStateStore` in `gke_day2_platform/store.py` (`google-cloud-firestore`) persisting reports, workflow runs, findings (batch writes), remediations, and console users in Cloud Firestore Native Mode (`(default)`, Always Free tier eligible), added `--state_mode=firestore` / `--firestore_database` flags, Terraform `google_firestore_database.day2_state`, and least-privilege `roles/datastore.user` for `day2-adk-observer`.
- **`v0.11.1` (Secured Firestore Config & Contact Persistence):** Persisted allowlisted runtime Setup configuration (`day2_config/runtime_settings`) and manual Essential Contacts overrides (`day2_contact_overrides`) to Firestore with automatic startup restoration, while keeping auth/IAP boundaries strictly immutable; added recursive secret-key redaction, payload/depth caps, SHA-256 document-ID path-traversal protection, deny-all `firestore.rules`, and Firestore `DELETE_PROTECTION_ENABLED`.
- **`v0.11.2` (PDF Report Export Fix):** Fixed `AttributeError: 'PolicyGate' object has no attribute 'autonomy_level'` on `GET /v1/processes/{run_id}/report.pdf` (using `gate.configured_level`) and removed private `_cellvalues` mutation in `pdf_report.py`.

### Remaining Production Hardening Backlog

| Priority | Component | Gap | Recommended Fix |
| :--- | :--- | :--- | :--- |
| High | `store.py` / `contacts.py` | Console users, process runs, findings, reports, remediations, runtime setting edits, and contact overrides live in process memory (`InMemoryStateStore` / `_OverrideMixin`), so they reset on restart and do not synchronize across multiple Cloud Run instances. | Implement `PlatformStateStore` and override storage on Cloud SQL (PostgreSQL) or Firestore. |
| High | `gke_tools.py` (GKE) | `KubernetesClusterDataSource` uses `use_in_cluster=True` under `--cluster_mode=gke`, which works inside GKE pods rather than directly from Cloud Run. | Authenticate to the GKE API server with Google ADC over VPC egress, or deploy on GKE with Workload Identity. |
| Medium | `gke_tools.py` (Delivery) | `InMemoryAdminNotifier` logs report deliveries locally rather than dispatching emails/messages to the resolved Essential Contacts. | Implement `PubSubAdminNotifier` publishing to `ADMIN_REPORT_TOPIC` (granting `roles/pubsub.publisher` on `gke-day2-admin-reports` to `day2-adk-observer`) plus a downstream email/ChatOps/ITSM worker. |
| Medium | `gke_tools.py` (Connectors) | FinOps dollars use reference list-price estimates rather than Cloud Billing BigQuery export actuals, and live point-in-time P95 snapshot metrics remain stubbed; automated GitOps PRs (`pr_proposed`) and L3 canary patch plans (`canary_plan_recorded`) are recorded in-memory ledgers (live SCC v1, Artifact Analysis, and Cloud Monitoring v3 Smoke Detector time-series reads are implemented in `security.py` and `smoke_detector.py`). | Join Cloud Billing FOCUS export + Cloud Monitoring P95 queries into snapshots, and connect live Git provider PR, Cloud Deploy, and OS Patch Management executors. |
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
