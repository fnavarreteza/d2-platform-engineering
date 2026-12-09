# GCP Day-2 Agentic Engineering Platform (`v0.3.0`)

Brownfield-first Day-2 engineering control plane for existing **GKE**, **Cloud SQL**, **GCE**, **Dataproc**, and **Vertex AI** workloads across a **single project**, **multiple projects**, or an **entire Google Cloud organization**. Built with **Gemini**, **Google Agent Development Kit (ADK)**, **Cloud Asset Inventory v1**, **Essential Contacts v1**, **FastAPI**, **OPA (Rego)**, **Terraform**, and **Cloud Run v2**.

## Key Capabilities

- **Flexible Hierarchy Scope:** Run identical Day-2 evaluations (SRE triage, configuration drift, FinOps rightsizing, and SecOps/vulnerability prioritization) across `single_project`, `multi_project`, or recursive `organization` scope (powered by Cloud Asset Inventory `SearchAllResources` for active project discovery).
- **Five GCP Services on Shared Evaluators:** Covers `gke`, `cloud_sql` (`sqladmin.googleapis.com/Instance`), `gce` (`compute.googleapis.com/Instance`), `dataproc` (`dataproc.googleapis.com/Cluster`), and `vertex_ai` (`aiplatform.googleapis.com/Endpoint`) with shared `1.25x` P95 FinOps math, shared CVSS/reachability/tier scoring, and uniform drift diffs.
- **Three Operating Modes:** `dry_run` (simulate without mutating or sending reports), `notification_only` (deliver structured reports with zero mutations), and `automatic` (execute policy-approved high-confidence changes or safely downgrade to reports).
- **Per-Project Essential Contacts Delivery:** Resolves verified contacts (including folder/org-inherited entries) per project via `EssentialContactsServiceClient.compute_contacts`, mapped by GCP `NotificationCategory` (`TECHNICAL_INCIDENTS`, `TECHNICAL`, `BILLING`, `SECURITY`), isolating each project's reports to its own contacts.
- **Built-in Management Web Console:** Zero-CDN UI served at `/` with fail-closed RBAC (`viewer`, `operator`, `admin`), scope selector + target-project preview, per-service checkboxes and filters, report viewer/Markdown+JSON export/resend, scan results, `Day2Audit` log, manual remediation controls, and user/contact override management.

## Documentation

- [PROMPT.md](PROMPT.md) — Self-contained prompt to recreate the platform from scratch.
- [SPEC.md](SPEC.md) — Architecture, scope & multi-service data model, 3-mode decision table, Essential Contacts mapping, REST API & RBAC contract, rollout plan, KPIs, and hardening backlog.
- [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) — End-to-end bootstrap order (`single_project`, `multi_project`, and `organization`), API enablement, Cloud Build pipelines, Terraform IAM, troubleshooting, and teardown.

## Repository Layout

- `gke_day2_platform/` — Domain models (`models.py`), scope & Cloud Asset Inventory adapters (`cloud_resources.py`), Essential Contacts resolver (`contacts.py`), bounded autonomy guardrails (`guardrails.py`), state store (`store.py`), unified tools (`gke_tools.py`), hierarchical ADK agents (`agents.py`), FastAPI/CLI server (`server.py`), and static console (`web/`).
- `policies/day2_guardrails.rego` — OPA v1 Rego guardrail policy validating resource types, autonomy tiers, blast radius, and the 3 modes.
- `terraform/` — Artifact Registry, least-privilege project / multi-project / organization IAM, Pub/Sub, internal-only Cloud Run v2 runtime, and daily Cloud Scheduler audit job.
- `pipelines/` — `Dockerfile`, `cloudbuild-build.yaml` (initial build/push before Terraform), `cloudbuild-deploy.yaml` (subsequent Cloud Run redeploys), and `cloudbuild-day2-audit.yaml`.
- `.github/workflows/day2-ci.yml` — PR validation workflow (`pytest`, `opa check`, `terraform fmt`/`validate`).
- `tests/` — Offline unit tests (`guardrails_test.py`, `agents_and_tools_test.py`).
