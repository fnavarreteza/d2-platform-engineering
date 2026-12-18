# Deployment Guide: Multi-Service GCP Day-2 Agentic Engineering Platform (`v0.11.0`)

**Audience:** Platform Engineering, SRE, DevSecOps, Cloud Architecture  
**Supported Scopes:** `single_project`, `multi_project` (selectable via organization project checkboxes in the UI), `folder`, or entire GCP `organization`  
**Supported Services:** `gke`, `cloud_run`, `cloud_sql`, `gce`, `dataproc`, `vertex_ai` *(all discovered automatically across your selected scope—no pre-configured GKE cluster required at deploy time)*  
**Identity Model:** **Zero default service accounts** — Terraform provisions three dedicated, least-privilege user-managed service accounts (`day2-adk-builder` for Cloud Build, `day2-adk-observer` for Cloud Run runtime, `day2-adk-invoker` for Pub/Sub & Cloud Scheduler). Neither the Compute Engine default SA nor the legacy Cloud Build SA is used.  
**Recommended First Deploy:** `single_project` + `L0` + `dry_run` + `cluster_mode = "memory"` + `inventory_mode = "memory"` + `security_mode = "memory"` + `telemetry_mode = "memory"`, then enable live `inventory_mode = "gcp"`, `security_mode = "baseline"` or `"gcp"`, and `telemetry_mode = "gcp"` (Cloud Monitoring v3) and widen to `multi_project`, `folder`, or `organization`.  
**Stack:** Gemini (Vertex AI), Google ADK, Cloud Asset Inventory v1, Essential Contacts API v1, Security Command Center v1, Artifact Analysis, Cloud Monitoring v3, Python 3.12, FastAPI + static Web Console, Cloud Run v2, Artifact Registry, Cloud Build, Pub/Sub, Cloud Scheduler, Terraform `>= 1.6.0`, OPA  
**Companion Docs:** See `MODULES_GUIDE.md` for a full file-by-file module guide, and `SPEC.md` for architecture, scoring formulas, and REST/RBAC contracts.

---

## Deployment Order (Why It Matters)

Cloud Run v2 cannot be created before the container image exists in Artifact Registry, and the image cannot be pushed before the Artifact Registry repository exists. Conversely, running `cloudbuild-deploy.yaml` before Terraform creates an unmanaged Cloud Run service that later causes `Error 409: already exists` during `terraform apply`.

Follow the exact sequence below to deploy cleanly with **zero `Error 409` conflicts and zero `terraform import` steps**:

1. Extract `gke-day2-platform.tar.gz` and verify exact filenames (avoids `Dockerfile.txt`).
2. *(Optional)* Initialize/push your Git repository.
3. Export shared shell variables and enable all required GCP APIs.
4. *(Optional)* Run local tests, OPA validation, and offline web console verification.
5. Bootstrap Artifact Registry and the **three dedicated user-managed service accounts** (`day2-adk-builder`, `day2-adk-observer`, `day2-adk-invoker`) with targeted Terraform.
6. Build and push the container image using `pipelines/cloudbuild-build.yaml` running explicitly as `day2-adk-builder` (`--service-account`).
7. Run full `terraform apply` to deploy Cloud Run v2, Pub/Sub, and Cloud Scheduler.
8. Use `pipelines/cloudbuild-deploy.yaml` (also with `--service-account="${BUILDER_SA_RESOURCE}"`) only for **subsequent** code/image redeploys.

---

## Prerequisites

- A Google Cloud project with **billing enabled**.
- Deployer IAM roles for one-time provisioning (e.g., `roles/owner`, or scoped combination of `roles/serviceusage.serviceUsageAdmin`, `roles/iam.serviceAccountAdmin`, `roles/iam.serviceAccountUser` on `day2-adk-builder`, `roles/resourcemanager.projectIamAdmin`, `roles/artifactregistry.admin`, `roles/cloudbuild.builds.editor`, `roles/run.admin`, `roles/pubsub.admin`, `roles/cloudscheduler.admin`).
- Local CLI tools: `gcloud`, `tar`, `terraform` (`>= 1.6.0`), `curl` (and `git` if pushing to a repository).
- Optional for local offline testing: Python `3.12+`, `pip`, `opa`.

---

## Step 0 — Download, Extract, and Verify the Repository Layout

> **Important:** Download the single archive **`gke-day2-platform.tar.gz`** rather than using a cloud-drive "Download folder" ZIP. ZIP exports of loose files commonly rename extensionless `text/plain` files (`pipelines/Dockerfile` → `pipelines/Dockerfile.txt`) and omit dotfiles (`.gcloudignore`, `.dockerignore`, `.gitignore`, `.github/`).

```bash
mkdir -p gke-day2-platform
tar -xzf /path/to/gke-day2-platform.tar.gz -C gke-day2-platform --strip-components=1
cd gke-day2-platform
```

If you already downloaded the loose folder and hit a missing `Dockerfile` error, normalize the filename before continuing:

```bash
test -f pipelines/Dockerfile.txt && mv pipelines/Dockerfile.txt pipelines/Dockerfile
```

Run this pre-flight check from the repository root (every file must report `OK`):

```bash
for f in \
  .gcloudignore \
  .dockerignore \
  MODULES_GUIDE.md \
  requirements.txt \
  gke_day2_platform/auth.py \
  gke_day2_platform/cloud_resources.py \
  gke_day2_platform/finops/__init__.py \
  gke_day2_platform/finops/common.py \
  gke_day2_platform/finops/gke.py \
  gke_day2_platform/finops/cloud_run.py \
  gke_day2_platform/finops/cloud_sql.py \
  gke_day2_platform/finops/gce.py \
  gke_day2_platform/finops/dataproc.py \
  gke_day2_platform/finops/vertex_ai.py \
  gke_day2_platform/security.py \
  gke_day2_platform/smoke_detector.py \
  gke_day2_platform/server.py \
  gke_day2_platform/web/index.html \
  policies/day2_guardrails.rego \
  pipelines/Dockerfile \
  pipelines/cloudbuild-build.yaml \
  pipelines/cloudbuild-deploy.yaml \
  terraform/main.tf \
  tests/auth_and_lb_test.py; do
  test -f "$f" && echo "OK: $f" || echo "MISSING: $f"
done
```

Do not move on until all 24 entries print `OK`.

---

## Step 1 — (Optional) Push to a Git Repository

Skip to Step 2 if you are deploying straight from your local directory with `gcloud builds submit`.

### Option A — New empty repository
```bash
git init -b main
git config user.name "<Your Name>"
git config user.email "<you@example.com>"
git add .
git ls-files pipelines/Dockerfile   # Must print: pipelines/Dockerfile
git commit -m "Initial GCP Day-2 platform v0.11.0"
git remote add origin https://github.com/<org-or-user>/<repo-name>.git
git push -u origin main
```

### Option B — New branch inside an existing repository
```bash
git clone https://github.com/<org-or-user>/<existing-repo>.git
cd <existing-repo>
git checkout -b feat/gke-day2-platform
tar -xzf /path/to/gke-day2-platform.tar.gz --strip-components=1
git ls-files --others --cached pipelines/Dockerfile
git add .
git commit -m "Add GCP Day-2 platform v0.11.0"
git push -u origin feat/gke-day2-platform
```

> **Note for GitHub Triggers:** If you place this solution inside a subdirectory of an existing monorepo (e.g., `platform/gke-day2/`), set the Cloud Build trigger's **Included files** and working directory accordingly, or run `gcloud builds submit` from inside that subdirectory.

---

## Step 2 — Configure Variables and Enable Required GCP APIs

Keep this same shell session open so `PROJECT_ID`, `REGION`, `REPO_NAME`, and `IMAGE_TAG` stay identical across IAM, Artifact Registry, Cloud Build, and Terraform.

```bash
export PROJECT_ID="<your-gcp-project-id>"
export REGION="us-central1"                  # Example: us-central1 or europe-west1
export REPO_NAME="gke-day2-platform"
export IMAGE_TAG="v0.11.0"
export IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/adk-runtime:${IMAGE_TAG}"

gcloud auth login
gcloud auth application-default login
gcloud config set project "${PROJECT_ID}"

export PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')"
echo "Project: ${PROJECT_ID} (${PROJECT_NUMBER}) | Region: ${REGION}"
echo "Image URI: ${IMAGE_URI}"
```

Confirm billing is active on the project (Artifact Registry, Cloud Build, and Cloud Run require it):

```bash
gcloud billing projects describe "${PROJECT_ID}" --format='value(billingEnabled)'
# Must print: True
```

Enable the required APIs on the host project:

```bash
gcloud services enable \
  cloudasset.googleapis.com \
  cloudresourcemanager.googleapis.com \
  container.googleapis.com \
  sqladmin.googleapis.com \
  compute.googleapis.com \
  dataproc.googleapis.com \
  essentialcontacts.googleapis.com \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  pubsub.googleapis.com \
  cloudscheduler.googleapis.com \
  aiplatform.googleapis.com \
  monitoring.googleapis.com \
  logging.googleapis.com \
  securitycenter.googleapis.com \
  containeranalysis.googleapis.com \
  iap.googleapis.com
```

*(Omit `securitycenter.googleapis.com` and `containeranalysis.googleapis.com` if you only plan to run `security_mode = "memory"` or `security_mode = "baseline"`.)*

Ensure the Google-managed Pub/Sub and IAP service agents exist (prevents failures on brand-new projects when creating the OIDC push subscription and External LB + IAP backend IAM binding in Step 7):

```bash
gcloud beta services identity create \
  --service=pubsub.googleapis.com \
  --project="${PROJECT_ID}"

gcloud beta services identity create \
  --service=iap.googleapis.com \
  --project="${PROJECT_ID}"
```

Confirm at least one valid Essential Contact resolves for the project (if empty, add one in **IAM & Admin → Essential Contacts** before moving past `dry_run`):

```bash
gcloud essential-contacts compute \
  --project="${PROJECT_ID}" \
  --notification-categories=technical,technical-incidents,billing,security
```

---

## Step 3 — Dedicated Service Accounts Policy (No Default Service Accounts)

This platform **never uses** the Compute Engine default service account or the legacy Cloud Build default service account—so it deploys cleanly even in hardened organizations where default service accounts are disabled, deleted, or restricted by organization policies (`constraints/iam.automaticIamGrantsForDefaultServiceAccounts`).

Terraform creates and binds **three dedicated, least-privilege user-managed service accounts** in Step 5:

| Service Account | Purpose | Scoped IAM Bindings |
| :--- | :--- | :--- |
| `day2-adk-builder` | Runs Cloud Build (`cloudbuild-build.yaml` and `cloudbuild-deploy.yaml` via `--service-account`) | `roles/logging.logWriter`, `roles/storage.objectViewer`, `roles/artifactregistry.writer`, `roles/run.admin`, plus `roles/iam.serviceAccountUser` **strictly on `day2-adk-observer`** (never project-wide). |
| `day2-adk-observer` | Cloud Run v2 runtime identity | Read-only viewer roles across GKE, Cloud Run, Cloud SQL, GCE, Dataproc, Vertex AI, Cloud Asset Inventory, Monitoring, Logging, Essential Contacts, SCC findings, and Artifact Analysis, plus `roles/pubsub.publisher` and `roles/aiplatform.user`. |
| `day2-adk-invoker` | Pub/Sub push & Cloud Scheduler OIDC caller | `roles/run.invoker` strictly on `gke-day2-adk-runtime`. |
| `service-<PROJECT_NUMBER>@gcp-sa-iap` *(Google-managed)* | External LB Identity-Aware Proxy caller (`enable_public_lb = true`) | `roles/run.invoker` strictly on `gke-day2-adk-runtime` (end-users get `roles/iap.httpsResourceAccessor` via `var.iap_allowed_members`). |

> **Note:** No manual IAM grants on any default service account are required here. Simply ensure your deployer identity has `roles/iam.serviceAccountUser` (included in `roles/owner`) so `gcloud builds submit --service-account=...` can submit builds as `day2-adk-builder`. All provided Cloud Build YAMLs already declare `options.logging: CLOUD_LOGGING_ONLY`, which is required for user-managed Cloud Build service accounts.

---

## Step 4 — Optional Local Verification & Offline Web Console

Run unit tests, OPA validation, and Terraform syntax checks before deploying:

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

To try the web console locally with deterministic multi-project fixtures:

```bash
python -m gke_day2_platform.server \
  --mode=server \
  --autonomy_level=L0 \
  --execution_mode=dry_run \
  --cluster_mode=memory \
  --inventory_mode=memory \
  --contacts_mode=memory \
  --security_mode=memory \
  --telemetry_mode=memory \
  --dev_user_email=admin@example.com \
  --port=8080
```

Open `http://127.0.0.1:8080/` in your browser to inspect all seven tabs—including the **Organization Projects Included in Solution** selector with checkboxes in **Overview & Setup** (powered by `GET /v1/projects?organization_id=...`), **FinOps (Foundation)** (backed by `GET /v1/finops/summary`), **Smoke Detector** (backed by `GET /v1/smoke-detector/forecast`), and security summaries (`GET /v1/security/summary`). (`--dev_user_email` is strictly for local development — leave it unset in Cloud Run.)

---

## Step 5 — Bootstrap Artifact Registry & Service Accounts with Terraform

Generate `terraform/terraform.tfvars` from your exported variables. Pick **one** scope (`single_project`, `multi_project`, `folder`, or `organization`)—no GKE cluster name is needed because GKE, Cloud Run, Cloud SQL, GCE, Dataproc, and Vertex AI resources are discovered automatically via Cloud Asset Inventory:

```bash
cat <<EOF > terraform/terraform.tfvars
project_id         = "${PROJECT_ID}"
region             = "${REGION}"
scope_type         = "single_project"   # single_project | multi_project | folder | organization
target_project_ids = ["${PROJECT_ID}"]  # multi_project example: ["proj-a", "proj-b"]
folder_id          = ""                 # folder example: "987654321098"
organization_id    = ""                 # organization example: "123456789012"
resource_types     = ["gke", "cloud_run", "cloud_sql", "gce", "dataproc", "vertex_ai"]
autonomy_level     = "L0"
execution_mode     = "dry_run"
cluster_mode       = "memory"           # optional; live GKE clusters are discovered via inventory_mode="gcp"
inventory_mode     = "memory"           # switch to "gcp" for live Cloud Asset Inventory discovery
contacts_mode      = "gcp"
security_mode             = "memory"           # memory | baseline | gcp (SCC v1 + Artifact Analysis)
telemetry_mode            = "memory"           # memory | gcp (Cloud Monitoring v3 Smoke Detector)
container_image           = "${IMAGE_URI}"
enable_public_lb          = true               # Exposes UI via External HTTPS LB + IAP (keeps Cloud Run ingress locked)
ui_domain                 = ""                 # e.g., "day2.example.com" (empty uses <LB_IP>.nip.io)
iap_allowed_members       = ["user:<you@example.com>"]
bootstrap_admin_email     = "<you@example.com>"
auto_provision_iap_viewer = false
EOF
```

- For **`multi_project`**, the deployer also needs IAM admin rights on each extra project listed in `target_project_ids` (Terraform grants the read-only viewer roles for GKE, Cloud Run, Cloud SQL, GCE, Dataproc, Vertex AI, Cloud Asset Inventory, Monitoring, Logging, Essential Contacts, Security Command Center findings, and Artifact Analysis occurrences automatically).
- For **`folder`**, set `scope_type = "folder"` and `folder_id = "<numeric-folder-id>"`; the deployer needs `roles/resourcemanager.folderAdmin` (or `roles/resourcemanager.folderIamAdmin`) so Terraform can bind those viewer roles plus `roles/resourcemanager.folderViewer` on `folders/<folder_id>` (or have a Folder Admin pre-grant them to `day2-adk-observer@${PROJECT_ID}.iam.gserviceaccount.com`).
- For **`organization`**, set `scope_type = "organization"` and `organization_id = "<numeric-org-id>"`; the deployer needs `roles/resourcemanager.organizationAdmin` so Terraform can bind those viewer roles plus `roles/resourcemanager.organizationViewer` at the org root (or have an Org Admin pre-grant them to `day2-adk-observer@${PROJECT_ID}.iam.gserviceaccount.com`).
- For **live telemetry (`telemetry_mode = "gcp"`)**, no additional IAM role is needed—Terraform already binds `roles/monitoring.viewer` to `day2-adk-observer`. For **posture checks without paid SCC tiers**, set `security_mode = "baseline"` alongside `inventory_mode = "gcp"`.

Initialize Terraform and create **only** the Artifact Registry repository and the three dedicated IAM service accounts (`day2-adk-builder`, `day2-adk-observer`, `day2-adk-invoker`) first:

```bash
terraform -chdir=terraform init

terraform -chdir=terraform apply \
  -target=google_artifact_registry_repository.day2_repo \
  -target=google_service_account.day2_observer \
  -target=google_project_iam_member.observer_roles \
  -target=google_service_account.day2_builder \
  -target=google_project_iam_member.builder_roles \
  -target=google_service_account_iam_member.builder_act_as_observer \
  -target=google_storage_bucket.day2_build_staging \
  -target=google_storage_bucket_iam_member.builder_staging_access \
  -target=google_service_account.day2_invoker

export BUILDER_SA_RESOURCE="$(terraform -chdir=terraform output -raw builder_service_account_resource)"
export BUILD_STAGING_BUCKET="$(terraform -chdir=terraform output -raw build_staging_bucket)"
echo "Dedicated Cloud Build SA: ${BUILDER_SA_RESOURCE}"
echo "Cloud Build Staging Bucket: gs://${BUILD_STAGING_BUCKET}/source"
```

> **Propagation:** Wait ~60 seconds after creating `day2-adk-builder` on a brand-new project before submitting the first build in Step 6 so IAM bindings finish propagating.

Allow Pub/Sub's service agent to mint OIDC tokens as `day2-adk-invoker`:

```bash
gcloud iam service-accounts add-iam-policy-binding \
  "day2-adk-invoker@${PROJECT_ID}.iam.gserviceaccount.com" \
  --project="${PROJECT_ID}" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-pubsub.iam.gserviceaccount.com" \
  --role="roles/iam.serviceAccountTokenCreator"
```

Verify the Docker repository exists in the exact target region before launching Cloud Build:

```bash
gcloud artifacts repositories describe "${REPO_NAME}" \
  --location="${REGION}" \
  --project="${PROJECT_ID}" \
  --format='table(name,format,createTime)'
```

*(If you already created `gke-day2-platform` earlier with `gcloud artifacts repositories create`, import it first and re-run the targeted apply above:)*
```bash
terraform -chdir=terraform import \
  google_artifact_registry_repository.day2_repo \
  "projects/${PROJECT_ID}/locations/${REGION}/repositories/${REPO_NAME}"
```

---

## Step 6 — Build and Push the Container Image (Initial Build)

Run from the repository root (the folder containing `pipelines/`, `policies/`, and `gke_day2_platform/`).

First confirm `.gcloudignore` is excluding `.venv/` and `terraform/.terraform/` while **including** the required files:

```bash
gcloud meta list-files-for-upload | grep -E '^(pipelines/Dockerfile|policies/day2_guardrails\.rego|requirements\.txt|gke_day2_platform/server\.py)$'
# Must list all 4 files
```

Submit the **build-and-push-only** pipeline (`pipelines/cloudbuild-build.yaml`) using the dedicated `day2-adk-builder` service account (no default Compute SA):

```bash
gcloud builds submit . \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --service-account="${BUILDER_SA_RESOURCE}" \
  --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
  --config=pipelines/cloudbuild-build.yaml \
  --substitutions="_REGION=${REGION},_REPO=${REPO_NAME},_IMAGE_TAG=${IMAGE_TAG}"
```

Confirm the tagged image landed in Artifact Registry:

```bash
gcloud artifacts docker tags list \
  "${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/adk-runtime"
```

---

## Step 7 — Provision Cloud Run, Pub/Sub, and Cloud Scheduler

Now that `IMAGE_URI` exists in Artifact Registry, apply the complete Terraform configuration:

```bash
terraform -chdir=terraform plan -out=tfplan
terraform -chdir=terraform apply tfplan
```

*(If a previous manual run of `cloudbuild-deploy.yaml` already created `gke-day2-adk-runtime`, import it before `terraform apply`:)*
```bash
terraform -chdir=terraform import \
  google_cloud_run_v2_service.day2_runtime \
  "projects/${PROJECT_ID}/locations/${REGION}/services/gke-day2-adk-runtime"
```

Optional — if auditing multiple projects or reading contacts inherited from a parent folder, grant `roles/essentialcontacts.viewer` at the folder (or organization) level:

```bash
OBSERVER_SA="$(terraform -chdir=terraform output -raw observer_service_account)"
gcloud resource-manager folders add-iam-policy-binding "<FOLDER_ID>" \
  --member="serviceAccount:${OBSERVER_SA}" \
  --role="roles/essentialcontacts.viewer"
```

> **State Hygiene:** For shared environments, configure a versioned, encrypted remote GCS backend instead of keeping `terraform.tfstate` locally, and never commit `terraform/terraform.tfvars` or `terraform/tfplan`.

---

## Step 8 — Subsequent Code / Image Redeploys

After Step 7 completes, use `pipelines/cloudbuild-deploy.yaml` whenever you want Cloud Build to validate Rego, rebuild/push a new tag, and roll a new Cloud Run revision without replacing Terraform-managed env vars (`ADMIN_REPORT_TOPIC`):

```bash
export IMAGE_TAG="v0.11.0"
export BUILDER_SA_RESOURCE="$(terraform -chdir=terraform output -raw builder_service_account_resource)"
export BUILD_STAGING_BUCKET="$(terraform -chdir=terraform output -raw build_staging_bucket)"

gcloud builds submit . \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --service-account="${BUILDER_SA_RESOURCE}" \
  --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
  --config=pipelines/cloudbuild-deploy.yaml \
  --substitutions="^##^_REGION=${REGION}##_REPO=${REPO_NAME}##_IMAGE_TAG=${IMAGE_TAG}##_SCOPE_TYPE=single_project##_TARGET_PROJECT_IDS=${PROJECT_ID}##_FOLDER_ID=##_ORGANIZATION_ID=##_RESOURCE_TYPES=gke,cloud_run,cloud_sql,gce,dataproc,vertex_ai##_AUTONOMY_LEVEL=L0##_EXECUTION_MODE=dry_run##_CLUSTER_MODE=memory##_INVENTORY_MODE=memory##_CONTACTS_MODE=gcp##_SECURITY_MODE=memory##_TELEMETRY_MODE=memory##_INGRESS=internal-and-cloud-load-balancing##_AUTH_MODE=iap_strict##_PUBLIC_LB_ENABLED=true##_BOOTSTRAP_ADMIN_EMAIL=<you@example.com>"
```

*(The `^##^` prefix instructs `gcloud` to split substitutions on `##` instead of commas so comma-separated `_TARGET_PROJECT_IDS` and `_RESOURCE_TYPES` values are preserved. Once live APIs are verified, switch `_INVENTORY_MODE=gcp`, `_SECURITY_MODE=baseline` or `gcp`, and `_TELEMETRY_MODE=gcp`.)*

Keep `container_image` in `terraform/terraform.tfvars` synchronized with `_IMAGE_TAG` so the next `terraform apply` does not roll back the image.

---

## Step 9 — Smoke Test, Web Console Access & Mode Promotion

### 9.1 Public HTTPS UI (External Load Balancer + Google Cloud IAP) & Health Check
When `enable_public_lb = true` (default), Cloud Run uses `INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`, so direct hits to `*.run.app` from the internet are blocked. Traffic enters through the **Global External Application Load Balancer** (`443` HTTPS, `80` HTTP-to-HTTPS redirect) → **IAP** (Google Account Sign-In) → **Serverless NEG** → Cloud Run (`auth_mode = "iap_strict"`):

```bash
export PUBLIC_UI_URL="$(terraform -chdir=terraform output -raw public_ui_url)"
export LB_IP="$(terraform -chdir=terraform output -raw public_lb_ip)"
echo "Public UI: ${PUBLIC_UI_URL} (Static IP: ${LB_IP})"
```

- **Custom DNS:** Point your `A` record for `ui_domain` to `LB_IP`. Wait for `google_compute_managed_ssl_certificate` (`gke-day2-adk-ssl-cert`) to transition from `PROVISIONING` to `ACTIVE`.
- **Google Account Access:** Users must be listed in `iap_allowed_members` (`roles/iap.httpsResourceAccessor`) **and** be active in the Console RBAC directory (via `bootstrap_admin_email`, added by an admin under **Users & Essential Contacts**, or `auto_provision_iap_viewer = true`).
- **OAuth Consent Screen:** On a brand-new project, ensure **APIs & Services → OAuth consent screen** is configured (Internal for Google Workspace orgs, or External with test users) so Google's IAP login prompt can issue assertions.

From an authorized VPC host (or Cloud Build private pool) using an identity with `roles/run.invoker`, you can still check internal Cloud Run health directly:

```bash
export RUNTIME_URL="$(terraform -chdir=terraform output -raw runtime_url)"
export TOKEN="$(gcloud auth print-identity-token --audiences="${RUNTIME_URL}")"

curl -fsS -H "Authorization: Bearer ${TOKEN}" "${RUNTIME_URL}/healthz"
```

Expected output:
```json
{"status":"ok","autonomy_level":"L0_OBSERVER","execution_mode":"dry_run","scope_type":"single_project","contacts_mode":"gcp","inventory_mode":"memory","security_mode":"memory","telemetry_mode":"memory","auth_mode":"iap_strict","public_lb_enabled":true}
```

### 9.2 Inspect `Day2Audit` Logs
```bash
gcloud logging read \
  "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"gke-day2-adk-runtime\" AND textPayload:\"Day2Audit\"" \
  --project="${PROJECT_ID}" \
  --limit=20 \
  --format='table(timestamp,textPayload)'
```

### 9.3 CLI Flag Reference (`python -m gke_day2_platform.server`)

| Flag | Allowed Values | Default | Description |
| :--- | :--- | :--- | :--- |
| `--mode` | `cli`, `server` | `cli` | Runs one ADK prompt or starts FastAPI + web console. |
| `--autonomy_level` | `L0`, `L1`, `L2`, `L3` | `L0` | Maximum bounded autonomy tier enforced by `PolicyGate`. |
| `--execution_mode` | `dry_run`, `notification_only`, `automatic` | `notification_only` | Operating mode. |
| `--scope_type` | `single_project`, `multi_project`, `folder`, `organization` | `single_project` | Default hierarchy scope. |
| `--target_project_ids` | comma-separated project IDs | `default_project_id` | Target projects for `single_project` / `multi_project`. |
| `--folder_id` | numeric folder ID | `""` | Target GCP folder ID when `--scope_type=folder`. |
| `--organization_id` | numeric org ID | `""` | Target GCP organization ID when `--scope_type=organization`. |
| `--resource_types` | CSV of `gke`, `cloud_run`, `cloud_sql`, `gce`, `dataproc`, `vertex_ai` | all 6 | GCP services discovered and evaluated across the scope. |
| `--cluster_mode` | `memory`, `gke` | `memory` | Optional Kubernetes Deployment client (`inventory_mode=gcp` already discovers all GKE clusters via Cloud Asset Inventory without kubeconfig). |
| `--inventory_mode` | `memory`, `gcp` | `memory` | In-memory fixtures or live Cloud Asset Inventory v1 discovery (`cloudasset.googleapis.com`). |
| `--contacts_mode` | `memory`, `gcp` | `memory` | Fixture contacts or live GCP Essential Contacts v1 (`compute_contacts`). |
| `--security_mode` | `memory`, `baseline`, `gcp` | `memory` | Posture baselines + CVE fixtures (`memory`), posture baselines only (`baseline`), or baselines + live SCC v1 + Artifact Analysis (`gcp`). |
| `--telemetry_mode` | `memory`, `gcp` | `memory` | Sample trajectories (`memory`) or live Cloud Monitoring v3 `ListTimeSeries` (`gcp`, uses existing `roles/monitoring.viewer`). |
| `--default_project_id` | string | `GOOGLE_CLOUD_PROJECT` or `example-platform-pilot` | Default GCP project when omitted per request. |
| `--dev_user_email` | string | `""` (disabled) | Local dev fallback identity header (keep empty in production). |
| `--auth_mode` | `iap_strict`, `iap_header`, `dev` | `iap_header` *(TF LB: `iap_strict`)* | HTTP authentication mode (`iap_strict` enforces cryptographic IAP JWT or Google OIDC verification). |
| `--bootstrap_admin_email` | comma-separated emails | `""` | Google Cloud account email(s) seeded as console `admin` on startup. |
| `--auto_provision_iap_viewer` | `true`, `false` | `false` | Auto-provision verified IAP Google accounts as console `viewer`s. |
| `--public_lb_enabled` | `true`, `false` | `false` | Flags External LB + IAP fronting in `/healthz` and `/v1/auth/session`. |
| `--prompt` | string | sample drift/FinOps prompt | Prompt executed in `--mode=cli`. |
| `--port` | `1`–`65535` | `$PORT` or `8080` | HTTP port in `--mode=server`. |

### 9.4 Recommended Promotion Sequence
1. **`L0` + `dry_run` (`memory` backends):** Verify container health, IAM, the 7-tab console, and resolved Essential Contacts (`simulated_dry_run` preview reports; zero outgoing messages).
2. **`L0` + `notification_only` (enable live read-only backends incrementally):** Switch `inventory_mode = "gcp"`, `security_mode = "baseline"` (or `"gcp"` once SCC v1 & Artifact Analysis are active), and `telemetry_mode = "gcp"` (Cloud Monitoring v3 Smoke Detector) in `terraform/terraform.tfvars`, run `terraform apply`, and collect Phase 1 baselines. *(Optionally add a frequent Cloud Scheduler job—e.g., hourly `0 * * * *`—calling `POST /v1/processes` with `"workflow": "smoke_detector"` and `"execution_mode": "notification_only"` once OIDC caller verification is enabled.)*
3. **`L1` + `automatic`:** After wiring a live GitOps PR client, persistent `PlatformStateStore`, and passing triage/forecast accuracy review, promote non-prod / Tier-2 workloads.
4. **`L2`–`L3` + `automatic`:** Promote only after implementing verified L2/L3 executors (canary OS patch / Cloud Deploy / autoscaling controllers), circuit breakers, and rollback checks.

### 9.5 Emergency Kill Switch
Force read-only `dry_run` immediately (halts both mutations and notifications):

```bash
gcloud run services update gke-day2-adk-runtime \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --args="--mode=server,--autonomy_level=L0,--execution_mode=dry_run,--cluster_mode=memory,--inventory_mode=memory,--contacts_mode=gcp,--security_mode=memory,--telemetry_mode=memory,--default_project_id=${PROJECT_ID},--auth_mode=iap_strict,--bootstrap_admin_email=<you@example.com>,--invoker_sa_email=day2-adk-invoker@${PROJECT_ID}.iam.gserviceaccount.com,--public_lb_enabled=true"
```

Mirror `autonomy_level = "L0"` and `execution_mode = "dry_run"` in `terraform/terraform.tfvars`.

---

## Step 10 — Troubleshooting

| Error / Symptom | Root Cause | Fix |
| :--- | :--- | :--- |
| `lstat /workspace/pipelines/Dockerfile: no such file or directory` | Drive folder ZIP renamed `Dockerfile` to `Dockerfile.txt`, `gcloud builds submit` ran from the wrong directory, or the file was not committed/uploaded. | Re-run Step 0 (`ls -la pipelines/`; rename `Dockerfile.txt` → `Dockerfile` or extract `gke-day2-platform.tar.gz`) and verify with `gcloud meta list-files-for-upload \| grep Dockerfile`. Always run `gcloud builds submit` from the repo root. |
| `name unknown: Repository "gke-day2-platform" not found` | Artifact Registry repo was not created yet, or exists in a different project/region than `_REGION`. | Check `gcloud config get-value project` and `gcloud artifacts repositories list`. Run Step 5 (targeted Terraform) or match `_REGION` to the existing repository's region. |
| `PERMISSION_DENIED` (`iam.serviceAccounts.actAs`) submitting a build or pushing images | Either `--service-account="${BUILDER_SA_RESOURCE}"` was omitted (falling back to a disabled/restricted default SA), the deployer lacks `roles/iam.serviceAccountUser` on `day2-adk-builder`, or Step 5 IAM bindings are still propagating. | Ensure Step 5 ran cleanly, confirm `${BUILDER_SA_RESOURCE}` equals `projects/${PROJECT_ID}/serviceAccounts/day2-adk-builder@${PROJECT_ID}.iam.gserviceaccount.com`, grant your deployer `roles/iam.serviceAccountUser` on `day2-adk-builder`, wait ~60s, and retry with `--service-account="${BUILDER_SA_RESOURCE}"`. |
| `INVALID_ARGUMENT: could not resolve source ... does not have storage.objects.get access` | `day2-adk-builder` cannot read the uploaded source tarball from the default Cloud Build bucket (`*_cloudbuild`) due to legacy bucket ACLs, IAM propagation, or missing bucket binding. | Apply Step 5 (`google_storage_bucket.day2_build_staging` + `google_storage_bucket_iam_member.builder_staging_access`), wait ~60s for IAM propagation, and pass `--gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source"` to `gcloud builds submit`. |
| `INVALID_ARGUMENT: if 'build.service_account' is specified...` | Custom Cloud Build SA requires explicit logging config. | Ensure `options: { logging: CLOUD_LOGGING_ONLY }` is present (included in all `pipelines/cloudbuild-*.yaml` files). |
| `Error 409: Resource '...gke-day2-platform' already exists` | Artifact Registry repo was created manually before Terraform. | Run `terraform -chdir=terraform import google_artifact_registry_repository.day2_repo "projects/${PROJECT_ID}/locations/${REGION}/repositories/${REPO_NAME}"`. |
| `Error 409: Resource '...gke-day2-adk-runtime' already exists` | `cloudbuild-deploy.yaml` created Cloud Run before `terraform apply`. | Run `terraform -chdir=terraform import google_cloud_run_v2_service.day2_runtime "projects/${PROJECT_ID}/locations/${REGION}/services/gke-day2-adk-runtime"`. For fresh projects, use `cloudbuild-build.yaml` first. |
| `Image '...adk-runtime:v0.11.0' not found` during `terraform apply` | Full `terraform apply` ran before Step 6 pushed the image, or `_IMAGE_TAG` / `_REGION` differs from `terraform.tfvars`. | Run Step 6 and confirm `container_image` in `terraform/terraform.tfvars` matches the output of `gcloud artifacts docker tags list`. |
| `Error 400` / token creator error on `google_pubsub_subscription.day2_push` | Pub/Sub service agent missing or lacks `roles/iam.serviceAccountTokenCreator` on `day2-adk-invoker`. | Run the `gcloud beta services identity create` command in Step 2 and the `add-iam-policy-binding` command in Step 5, then re-run `terraform apply`. |
| `toomanyrequests` pulling `openpolicyagent/opa:latest-static` | Docker Hub anonymous pull rate limit on shared Cloud Build worker IPs. | Mirror the OPA image into Artifact Registry (or configure an Artifact Registry remote repository proxy) and update Step 1's `name:` field. |
| `ValueError: Missing key inputs argument` from `google-genai` | `GOOGLE_GENAI_USE_VERTEXAI=true` is missing on Cloud Run. | Redeploy via updated `terraform/main.tf` or `pipelines/cloudbuild-deploy.yaml` (both set `GOOGLE_GENAI_USE_VERTEXAI=true`). |
| `ConfigException: Service host/port is not set` | `cluster_mode = "gke"` runs `load_incluster_config()`, which only exists inside a GKE pod (not Cloud Run). | Keep `cluster_mode = "memory"` on Cloud Run for initial testing, or add ADC-based GKE API auth / deploy in-cluster on GKE with Workload Identity. |
| `HTTP 401` calling `/v1/*` | Expected when neither a valid IAP JWT (`X-Goog-IAP-JWT-Assertion`) nor a verified Google OIDC Bearer token is present (`auth_mode = "iap_strict"`). | Access the UI via `public_ui_url` (External HTTPS LB + IAP), or pass `--dev_user_email=admin@example.com --auth_mode=dev` **only** when running locally. |
| `HTTP 403` at IAP login screen (`You don't have access`) | Google account lacks `roles/iap.httpsResourceAccessor` on `gke-day2-adk-backend` or OAuth consent screen is missing. | Add `"user:<email>"` (or group/domain) to `var.iap_allowed_members`, run `terraform apply`, and verify **APIs & Services → OAuth consent screen**. |
| Google-managed SSL cert stuck in `PROVISIONING` | DNS `A` record for `ui_domain` does not yet resolve to `public_lb_ip` (or HTTP/HTTPS LB propagation is still completing). | Point `ui_domain` `A` record to `terraform output -raw public_lb_ip` and wait 10–60 minutes for certificate provisioning. |
| Signed in with Google, but Console shows `Not Authorized` (`403`) | Authenticated Google email is not in the Console RBAC user store (`InMemoryStateStore`). | Set `bootstrap_admin_email` in `terraform.tfvars`, add the user in **Users & Essential Contacts**, or enable `auto_provision_iap_viewer = true`. |
| `HTTP 403` calling `/healthz` directly on `RUNTIME_URL` | Direct `*.run.app` access is blocked by `INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`, or caller lacks `roles/run.invoker` / matching OIDC `--audiences`. | Use `public_ui_url` for browser traffic, or call `RUNTIME_URL/healthz` from an authorized VPC host with `--audiences="${RUNTIME_URL}"`. |
| `PERMISSION_DENIED` or empty CVE results with `security_mode = "gcp"` | `securitycenter.googleapis.com` or `containeranalysis.googleapis.com` is disabled, SCC is not activated on the project/org, or `day2-adk-observer` lacks `roles/securitycenter.findingsViewer` / `roles/containeranalysis.occurrences.viewer`. | Enable both APIs (Step 2), confirm IAM bindings via Terraform, or temporarily set `security_mode = "baseline"` to run deterministic asset posture checks without SCC. |
| Empty forecasts with `telemetry_mode = "gcp"` | Monitored resources had fewer than 2 aligned `300s` data points inside the default `8h` lookback window, all series are currently `healthy`, or `roles/monitoring.viewer` is missing. | Pass `?include_healthy=true` to `GET /v1/smoke-detector/forecast` (or check the **Include healthy** box in the **Smoke Detector** tab) to confirm series ingestion and inspect Cloud Run logs for `Querying Cloud Monitoring`. |
| FinOps dollar totals differ from Cloud Billing invoices | Expected in MVP—`GET /v1/finops/summary` computes `pricing_basis = "reference_list_estimate_usd"` using reference on-demand vCPU/GiB rates for relative ranking. | Join your BigQuery Cloud Billing Export (FOCUS) into the FinOps estimator (see `SPEC.md` §7 and `MODULES_GUIDE.md` §6) for negotiated/invoiced actuals. |

---

## Step 11 — Teardown

```bash
terraform -chdir=terraform destroy
```

If Terraform refuses to delete a non-empty Artifact Registry repository:

```bash
gcloud artifacts repositories delete "${REPO_NAME}" \
  --project="${PROJECT_ID}" \
  --location="${REGION}" \
  --quiet
```
