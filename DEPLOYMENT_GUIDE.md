# Deployment Guide: GKE Day-2 Agentic Engineering Platform (`v0.2.0`)

**Audience:** Platform Engineering, SRE, DevSecOps, Cloud Architecture  
**Recommended Initial Mode:** Start validation in `dry_run` (`L0`), then switch to `notification_only` (`L0`) for Phase 1 reporting to each project's **Google Cloud Essential Contacts**.  
**Stack:** Gemini, Google ADK, Essential Contacts API v1, Python 3.12, FastAPI + static Web Console, Cloud Run v2, Artifact Registry, Pub/Sub, Cloud Scheduler, Terraform, OPA

---

## 1. Prerequisites

- `gcloud` CLI authenticated to your target GCP project
- Python `3.12+` and `pip`
- `opa` CLI (for `policies/day2_guardrails.rego`)
- `terraform` `>= 1.6.0`
- `curl` and VPC-internal connectivity (bastion, Cloud Shell VPC, Cloud Load Balancing + IAP, or private Cloud Build pool) for reaching the internal Cloud Run URL
- Deployer permissions to enable APIs and manage Artifact Registry, IAM, Pub/Sub, Cloud Scheduler, and Cloud Run v2

### Connectivity & Auth Notes
- **Live GKE (`--cluster_mode=gke`):** `KubernetesClusterDataSource` currently uses `use_in_cluster=True`. Use `_CLUSTER_MODE=memory` to smoke-test the Cloud Run runtime and web console first; deploy on GKE with Workload Identity (or add ADC-based GKE API auth over VPC egress) for live GKE reads.
- **Multi-project / inherited Essential Contacts:** Terraform grants `roles/essentialcontacts.viewer` on `var.project_id`. To audit multiple projects or include folder/organization-inherited contacts seamlessly across projects, also bind `roles/essentialcontacts.viewer` on the parent folder or organization.
- **Web Console & API Authentication:** All `/v1/*` routes fail closed (`HTTP 401`) unless `X-Goog-Authenticated-User-Email` is supplied by Identity-Aware Proxy (IAP) — or `--dev_user_email` is set explicitly during **local** development.

---

## 2. Configuration Reference

### CLI Flags (`python -m gke_day2_platform.server`)

| Flag | Allowed Values | Default | Description |
| :--- | :--- | :--- | :--- |
| `--mode` | `cli`, `server` | `cli` | Runs one ADK prompt locally or serves FastAPI + the web console. |
| `--autonomy_level` | `L0`, `L1`, `L2`, `L3` | `L0` | Maximum bounded autonomy tier enforced by `PolicyGate`. |
| `--execution_mode` | `dry_run`, `notification_only`, `automatic` | `notification_only` | Operating mode (simulate only, report to Essential Contacts, or execute bounded actions). |
| `--cluster_mode` | `memory`, `gke` | `memory` | Deterministic multi-project fixtures or live Kubernetes Python client. |
| `--contacts_mode` | `memory`, `gcp` | `memory` | Fixture contacts or live Google Cloud Essential Contacts v1 (`compute_contacts`). |
| `--default_project_id` | string | `GOOGLE_CLOUD_PROJECT` or `example-platform-pilot` | Default GCP project when not supplied per request. |
| `--dev_user_email` | string | `""` (disabled) | Local development identity fallback when IAP header is absent (leave empty in production). |
| `--prompt` | string | sample drift/FinOps prompt | Prompt executed when `--mode=cli`. |
| `--port` | `1`–`65535` | `8080` | HTTP port when `--mode=server`. |

---

## 3. Step 1 — Local Verification & Running the Web Console

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt pytest httpx

pytest -v tests/
opa check policies/day2_guardrails.rego
terraform -chdir=terraform fmt -check
terraform -chdir=terraform init -backend=false
terraform -chdir=terraform validate
```

### Launch the Web Interface Locally (Offline Fixtures)
```bash
python -m gke_day2_platform.server \
  --mode=server \
  --autonomy_level=L0 \
  --execution_mode=dry_run \
  --cluster_mode=memory \
  --contacts_mode=memory \
  --dev_user_email=admin@example.com \
  --port=8080
```
Open `http://127.0.0.1:8080/` to inspect the seeded projects (`example-platform-pilot` and `example-payments-prod`), verify Essential Contacts routing, switch between **Dry Run**, **Notification Only (Report)**, and **Automatic**, launch a workflow under **Processes**, inspect/export reports, manage manual remediations, and add/edit console users.

---

## 4. Step 2 — Enable Required GCP APIs

```bash
export PROJECT_ID="example-platform-pilot"
export REGION="us-central1"
export CLUSTER_NAME="prod-gke-cluster-1"
export IMAGE_TAG="v0.2.0"

gcloud auth login
gcloud config set project "${PROJECT_ID}"

gcloud services enable \
  container.googleapis.com \
  essentialcontacts.googleapis.com \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  pubsub.googleapis.com \
  cloudscheduler.googleapis.com \
  aiplatform.googleapis.com \
  monitoring.googleapis.com \
  logging.googleapis.com
```

Verify that at least one valid Essential Contact exists for each target project:
```bash
gcloud essential-contacts compute \
  --project="${PROJECT_ID}" \
  --notification-categories=technical,technical-incidents,billing,security
```

---

## 5. Step 3 — Build and Push the Runtime Container

```bash
gcloud artifacts repositories create gke-day2-platform \
  --repository-format=docker \
  --location="${REGION}" \
  --description="Container images for the Gemini + ADK Day-2 Control Plane"

gcloud builds submit \
  --config=pipelines/cloudbuild-deploy.yaml \
  --substitutions="_REGION=${REGION},_IMAGE_TAG=${IMAGE_TAG},_AUTONOMY_LEVEL=L0,_EXECUTION_MODE=dry_run,_CLUSTER_MODE=memory,_CONTACTS_MODE=gcp"
```

---

## 6. Step 4 — Provision Infrastructure with Terraform

If you created the Artifact Registry repository above, import it first:
```bash
terraform -chdir=terraform import \
  google_artifact_registry_repository.day2_repo \
  "projects/${PROJECT_ID}/locations/${REGION}/repositories/gke-day2-platform"
```

Create `terraform/terraform.tfvars` from `terraform/terraform.tfvars.example`:
```hcl
project_id       = "example-platform-pilot"
region           = "us-central1"
gke_cluster_name = "prod-gke-cluster-1"
autonomy_level   = "L0"
execution_mode   = "notification_only"
contacts_mode    = "gcp"
container_image  = "us-central1-docker.pkg.dev/example-platform-pilot/gke-day2-platform/adk-runtime:v0.2.0"
```

Apply Terraform:
```bash
terraform -chdir=terraform init
terraform -chdir=terraform plan -out=tfplan
terraform -chdir=terraform apply tfplan
```

Optional folder-level read access for multi-project Essential Contacts inheritance:
```bash
OBSERVER_SA="$(terraform -chdir=terraform output -raw observer_service_account)"
gcloud resource-manager folders add-iam-policy-binding "<FOLDER_ID>" \
  --member="serviceAccount:${OBSERVER_SA}" \
  --role="roles/essentialcontacts.viewer"
```

> **Production Web UI Access:** Expose `gke-day2-adk-runtime` internally through an HTTPS Load Balancer with a Serverless NEG and **Identity-Aware Proxy (IAP)** enabled, so browser users authenticate via Google identity and IAP injects verified headers (see `SPEC.md` §7 for cryptographic JWT verification and persistent state storage before production rollout).

---

## 7. Step 5 — Smoke Test & Mode Promotion

From an authorized VPC host or IAP-authenticated session:
```bash
RUNTIME_URL="$(terraform -chdir=terraform output -raw runtime_url)"
TOKEN="$(gcloud auth print-identity-token --audiences="${RUNTIME_URL}")"

curl -fsS -H "Authorization: Bearer ${TOKEN}" "${RUNTIME_URL}/healthz"
```

Check structured `Day2Audit` logs in Cloud Logging:
```bash
gcloud logging read \
  'resource.type="cloud_run_revision" AND resource.labels.service_name="gke-day2-adk-runtime" AND textPayload:"Day2Audit"' \
  --limit=20 \
  --format='table(timestamp,textPayload)'
```

### Recommended Promotion Sequence
1. **`L0` + `dry_run`:** Launch scans manually and inspect `simulated_dry_run` preview reports to confirm resolved Essential Contacts per project with zero outgoing alerts.
2. **`L0` + `notification_only`:** Enable report delivery to each project's Essential Contacts and capture Weeks 1–4 MTTR/FinOps baselines.
3. **`L1` + `automatic`:** After wiring the live GitOps PR provider and persistent `PlatformStateStore` (and passing SRE accuracy review), promote non-prod / Tier-2 workloads so safe high-confidence (`>= 0.85`) changes open PRs while exceptions downgrade to Essential Contacts reports.
4. **`L2`–`L3` + `automatic`:** Promote incrementally after implementing L2/L3 executors, circuit breakers, and rollback verification.

### Emergency Kill Switch
Force read-only `dry_run` immediately (halts both mutations and notifications):
```bash
gcloud run services update gke-day2-adk-runtime \
  --region="${REGION}" \
  --args="--mode=server,--autonomy_level=L0,--execution_mode=dry_run,--cluster_mode=gke,--contacts_mode=gcp,--default_project_id=${PROJECT_ID}"
```
Then mirror `autonomy_level = "L0"` and `execution_mode = "dry_run"` in `terraform.tfvars`.

---

## 8. Teardown

```bash
terraform -chdir=terraform destroy
```
