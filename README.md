# GKE Day-2 Agentic Engineering Platform (`v0.2.0`)

Brownfield-first Day-2 engineering control plane for existing multi-project GKE deployments, built with **Gemini**, **Google Agent Development Kit (ADK)**, **Google Cloud Essential Contacts v1**, **FastAPI**, **OPA (Rego)**, **Terraform**, and **Cloud Run v2**.

## Key Capabilities

- **Three Operating Modes:** `dry_run` (simulate without mutating or sending reports), `notification_only` (deliver structured reports with zero mutations), and `automatic` (execute policy-approved high-confidence changes or safely downgrade to reports).
- **Per-Project Essential Contacts Delivery:** Resolves verified contacts (including inherited folder/organization entries) via `EssentialContactsServiceClient.compute_contacts`, mapped by GCP `NotificationCategory` (`TECHNICAL_INCIDENTS`, `TECHNICAL`, `BILLING`, `SECURITY`), with read-through project-local overrides.
- **Built-in Management Web Console:** Served at `/` with zero external CDN dependencies and fail-closed RBAC (`viewer`, `operator`, `admin`) to configure setup/mode, launch or cancel workflows, view/export/resend reports, inspect scan results and `Day2Audit` logs, manage console users and contact overrides, and manually approve, dry-run, execute, or reject remediations.

## Documentation

- [PROMPT.md](PROMPT.md) — Self-contained prompt to recreate the platform from scratch.
- [SPEC.md](SPEC.md) — Architecture, 3-mode decision table, Essential Contacts mapping, REST API & RBAC contract, rollout plan, KPIs, and production hardening backlog.
- [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) — Local console startup, Essential Contacts & GCP API setup, Cloud Build, Terraform provisioning, mode promotion, kill switch, and teardown.

## Repository Layout

- `gke_day2_platform/` — Domain models (`models.py`), Essential Contacts resolver (`contacts.py`), bounded autonomy guardrails (`guardrails.py`), state store (`store.py`), cluster adapters and 12 ADK tools (`gke_tools.py`), hierarchical multi-agent graph (`agents.py`), FastAPI/CLI server (`server.py`), and static console (`web/`).
- `policies/day2_guardrails.rego` — OPA Rego guardrail policy aligned with `PolicyGate`.
- `terraform/` — Artifact Registry, least-privilege IAM (including `roles/essentialcontacts.viewer`), Pub/Sub topics/subscription, internal-only Cloud Run v2 runtime, and daily Cloud Scheduler audit job pinned to `notification_only`.
- `pipelines/` — `Dockerfile`, `cloudbuild-build.yaml` (initial build/push before Terraform), `cloudbuild-deploy.yaml` (subsequent Cloud Run redeploys), and `cloudbuild-day2-audit.yaml`.
- `.github/workflows/day2-ci.yml` — PR validation workflow (`pytest`, `opa check`, `terraform fmt`/`validate`).
- `tests/` — Offline unit tests (`guardrails_test.py`, `agents_and_tools_test.py`).
