# Deployment Guide: Multi-Service GCP Day-2 Agentic Engineering Platform (`v0.6.0`)

**Audience:** Platform Engineering, SRE, DevSecOps, Cloud Architecture  
**Supported Scopes:** `single_project`, `multi_project`, `folder`, or entire GCP `organization`  
**Supported Services:** `gke`, `cloud_run`, `cloud_sql`, `gce`, `dataproc`, `vertex_ai` *(all discovered automatically across your selected scope—no pre-configured GKE cluster required at deploy time)*  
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
4. Grant IAM roles to the Cloud Build service account.
5. Bootstrap Artifact Registry and platform service accounts with targeted Terraform.
6. Build and push the container image using `pipelines/cloudbuild-build.yaml` (build/push only).
7. Run full `terraform apply` to deploy Cloud Run v2, Pub/Sub, and Cloud Scheduler.
8. Use `pipelines/cloudbuild-deploy.yaml` only for **subsequent** code/image redeploys.

---

## Prerequisites

- A Google Cloud project with **billing enabled**.
- Deployer IAM roles for one-time provisioning (e.g., `roles/owner`, or scoped combination of `roles/serviceusage.serviceUsageAdmin`, `roles/iam.serviceAccountAdmin`, `roles/resourcemanager.projectIamAdmin`, `roles/artifactregistry.admin`, `roles/cloudbuild.builds.editor`, `roles/run.admin`, `roles/pubsub.admin`, `roles/cloudscheduler.admin`).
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
  terraform/main.tf; do
  test -f "$f" && echo "OK: $f" || echo "MISSING: $f"
done
```

Do not move on until all 22 entries print `OK`.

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
git commit -m "Initial GCP Day-2 platform v0.6.0"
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
git commit -m "Add GCP Day-2 platform v0.6.0"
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
export IMAGE_TAG="v0.6.0"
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
  containeranalysis.googleapis.com
```

*(Omit `securitycenter.googleapis.com` and `containeranalysis.googleapis.com` if you only plan to run `security_mode = "memory"` or `security_mode = "baseline"`.)*

Ensure the Google-managed Pub/Sub service agent exists (prevents failures on brand-new projects when creating the OIDC push subscription in Step 7):

```bash
gcloud beta services identity create \
  --service=pubsub.googleapis.com \
  --project="${PROJECT_ID}"
```

Confirm at least one valid Essential Contact resolves for the project (if empty, add one in **IAM & Admin → Essential Contacts** before moving past `dry_run`):

```bash
gcloud essential-contacts compute \
  --project="${PROJECT_ID}" \
  --notification-categories=technical,technical-incidents,billing,security
```

---

## Step 3 — Grant Cloud Build Service Account Permissions

Newer GCP projects run `gcloud builds submit` as the **Compute Engine default service account** (`${PROJECT_NUMBER}-compute@developer.gserviceaccount.com`), while older projects use the legacy Cloud Build service account (`${PROJECT_NUMBER}@cloudbuild.gserviceaccount.com`). Set `BUILD_SA` to the account your project uses (the command below defaults to the Compute Engine default SA; pass `--service-account` in Step 6 if you prefer a dedicated user-managed SA):

```bash
export BUILD_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
# If your project uses the legacy Cloud Build SA instead, uncomment:
# export BUILD_SA="${PROJECT_NUMBER}@cloudbuild.gserviceaccount.com"

for role in \
  roles/logging.logWriter \
  roles/storage.objectViewer \
  roles/artifactregistry.writer \
  roles/run.admin \
  roles/iam.serviceAccountUser; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${BUILD_SA}" \
    --role="${role}" \
    --condition=None >/dev/null
done
echo "Granted Cloud Build roles to ${BUILD_SA}"
```

> **Note:** Wait ~60 seconds after the first IAM binding on a brand-new project for propagation before running Step 6. All provided Cloud Build YAMLs already declare `options.logging: CLOUD_LOGGING_ONLY`, which also satisfies user-managed build service accounts.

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

Open `http://127.0.0.1:8080/` in your browser to inspect all seven tabs—including **FinOps (Foundation)** (backed by `GET /v1/finops/summary`), **Smoke Detector** (backed by `GET /v1/smoke-detector/forecast`), and security summaries (`GET /v1/security/summary`). (`--dev_user_email` is strictly for local development — leave it unset in Cloud Run.)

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
security_mode      = "memory"           # memory | baseline | gcp (SCC v1 + Artifact Analysis)
telemetry_mode     = "memory"           # memory | gcp (Cloud Monitoring v3 Smoke Detector)
container_image    = "${IMAGE_URI}"
EOF
```

- For **`multi_project`**, the deployer also needs IAM admin rights on each extra project listed in `target_project_ids` (Terraform grants the read-only viewer roles for GKE, Cloud Run, Cloud SQL, GCE, Dataproc, Vertex AI, Cloud Asset Inventory, Monitoring, Logging, Essential Contacts, Security Command Center findings, and Artifact Analysis occurrences automatically).
- For **`folder`**, set `scope_type = "folder"` and `folder_id = "<numeric-folder-id>"`; the deployer needs `roles/resourcemanager.folderAdmin` (or `roles/resourcemanager.folderIamAdmin`) so Terraform can bind those viewer roles plus `roles/resourcemanager.folderViewer` on `folders/<folder_id>` (or have a Folder Admin pre-grant them to `day2-adk-observer@${PROJECT_ID}.iam.gserviceaccount.com`).
- For **`organization`**, set `scope_type = "organization"` and `organization_id = "<numeric-org-id>"`; the deployer needs `roles/resourcemanager.organizationAdmin` so Terraform can bind those viewer roles plus `roles/resourcemanager.organizationViewer` at the org root (or have an Org Admin pre-grant them to `day2-adk-observer@${PROJECT_ID}.iam.gserviceaccount.com`).
- For **live telemetry (`telemetry_mode = "gcp"`)**, no additional IAM role is needed—Terraform already binds `roles/monitoring.viewer` to `day2-adk-observer`. For **posture checks without paid SCC tiers**, set `security_mode = "baseline"` alongside `inventory_mode = "gcp"`.

Initialize Terraform and create **only** the Artifact Registry repository and IAM service accounts first:

```bash
terraform -chdir=terraform init

terraform -chdir=terraform apply \
  -target=google_artifact_registry_repository.day2_repo \
  -target=google_service_account.day2_observer \
  -target=google_project_iam_member.observer_roles \
  -target=google_service_account.day2_invoker
```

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

Submit the **build-and-push-only** pipeline (`pipelines/cloudbuild-build.yaml`):

```bash
gcloud builds submit . \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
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
export IMAGE_TAG="v0.6.1"

gcloud builds submit . \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --config=pipelines/cloudbuild-deploy.yaml \
  --substitutions="^##^_REGION=${REGION}##_REPO=${REPO_NAME}##_IMAGE_TAG=${IMAGE_TAG}##_SCOPE_TYPE=single_project##_TARGET_PROJECT_IDS=${PROJECT_ID}##_FOLDER_ID=##_ORGANIZATION_ID=##_RESOURCE_TYPES=gke,cloud_run,cloud_sql,gce,dataproc,vertex_ai##_AUTONOMY_LEVEL=L0##_EXECUTION_MODE=dry_run##_CLUSTER_MODE=memory##_INVENTORY_MODE=memory##_CONTACTS_MODE=gcp##_SECURITY_MODE=memory##_TELEMETRY_MODE=memory"
```

*(The `^##^` prefix instructs `gcloud` to split substitutions on `##` instead of commas so comma-separated `_TARGET_PROJECT_IDS` and `_RESOURCE_TYPES` values are preserved. Once live APIs are verified, switch `_INVENTORY_MODE=gcp`, `_SECURITY_MODE=baseline` or `gcp`, and `_TELEMETRY_MODE=gcp`.)*

Keep `container_image` in `terraform/terraform.tfvars` synchronized with `_IMAGE_TAG` so the next `terraform apply` does not roll back the image.

---

## Step 9 — Smoke Test, Web Console Access & Mode Promotion

### 9.1 Health Check (from an authorized VPC host or Cloud Build private pool)
Because Cloud Run uses `INGRESS_TRAFFIC_INTERNAL_ONLY`, requests from the public internet time out or return `404`. From inside the VPC (using an identity granted `roles/run.invoker`):

```bash
export RUNTIME_URL="$(terraform -chdir=terraform output -raw runtime_url)"
export TOKEN="$(gcloud auth print-identity-token --audiences="${RUNTIME_URL}")"

curl -fsS -H "Authorization: Bearer ${TOKEN}" "${RUNTIME_URL}/healthz"
```

Expected output:
```json
{"status":"ok","autonomy_level":"L0_OBSERVER","execution_mode":"dry_run","scope_type":"single_project","contacts_mode":"gcp","inventory_mode":"memory","security_mode":"memory","telemetry_mode":"memory"}
```

> **Expected `HTTP 401` on `/v1/*`:** Direct `curl` calls to `/v1/*` with only a Cloud Run OIDC token return `HTTP 401` by design until fronted by **Identity-Aware Proxy (IAP)** injecting `X-Goog-Authenticated-User-Email` (matching an active user in the console user store). Expose `gke-day2-adk-runtime` internally behind an HTTPS Load Balancer + Serverless NEG + IAP to grant engineers browser access to `/`. See `SPEC.md` §7 for production cryptographic IAP/OIDC JWT verification and persistent `PlatformStateStore`.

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
  --args="--mode=server,--autonomy_level=L0,--execution_mode=dry_run,--cluster_mode=memory,--inventory_mode=memory,--contacts_mode=gcp,--security_mode=memory,--telemetry_mode=memory,--default_project_id=${PROJECT_ID}"
```

Mirror `autonomy_level = "L0"` and `execution_mode = "dry_run"` in `terraform/terraform.tfvars`.

---

## Step 10 — Troubleshooting

| Error / Symptom | Root Cause | Fix |
| :--- | :--- | :--- |
| `lstat /workspace/pipelines/Dockerfile: no such file or directory` | Drive folder ZIP renamed `Dockerfile` to `Dockerfile.txt`, `gcloud builds submit` ran from the wrong directory, or the file was not committed/uploaded. | Re-run Step 0 (`ls -la pipelines/`; rename `Dockerfile.txt` → `Dockerfile` or extract `gke-day2-platform.tar.gz`) and verify with `gcloud meta list-files-for-upload \| grep Dockerfile`. Always run `gcloud builds submit` from the repo root. |
| `name unknown: Repository "gke-day2-platform" not found` | Artifact Registry repo was not created yet, or exists in a different project/region than `_REGION`. | Check `gcloud config get-value project` and `gcloud artifacts repositories list`. Run Step 5 (targeted Terraform) or match `_REGION` to the existing repository's region. |
| `PERMISSION_DENIED` pushing image or uploading Cloud Build logs | Active Cloud Build SA (`<number>-compute@developer.gserviceaccount.com` on newer projects or `<number>@cloudbuild.gserviceaccount.com` on older projects) lacks IAM roles. | Re-run Step 3 for the exact service account printed in the failed build's **Execution Details**, wait ~60s, and retry. |
| `INVALID_ARGUMENT: if 'build.service_account' is specified...` | Custom Cloud Build SA requires explicit logging config. | Ensure `options: { logging: CLOUD_LOGGING_ONLY }` is present (included in all `pipelines/cloudbuild-*.yaml` files). |
| `Error 409: Resource '...gke-day2-platform' already exists` | Artifact Registry repo was created manually before Terraform. | Run `terraform -chdir=terraform import google_artifact_registry_repository.day2_repo "projects/${PROJECT_ID}/locations/${REGION}/repositories/${REPO_NAME}"`. |
| `Error 409: Resource '...gke-day2-adk-runtime' already exists` | `cloudbuild-deploy.yaml` created Cloud Run before `terraform apply`. | Run `terraform -chdir=terraform import google_cloud_run_v2_service.day2_runtime "projects/${PROJECT_ID}/locations/${REGION}/services/gke-day2-adk-runtime"`. For fresh projects, use `cloudbuild-build.yaml` first. |
| `Image '...adk-runtime:v0.6.0' not found` during `terraform apply` | Full `terraform apply` ran before Step 6 pushed the image, or `_IMAGE_TAG` / `_REGION` differs from `terraform.tfvars`. | Run Step 6 and confirm `container_image` in `terraform/terraform.tfvars` matches the output of `gcloud artifacts docker tags list`. |
| `Error 400` / token creator error on `google_pubsub_subscription.day2_push` | Pub/Sub service agent missing or lacks `roles/iam.serviceAccountTokenCreator` on `day2-adk-invoker`. | Run the `gcloud beta services identity create` command in Step 2 and the `add-iam-policy-binding` command in Step 5, then re-run `terraform apply`. |
| `toomanyrequests` pulling `openpolicyagent/opa:latest-static` | Docker Hub anonymous pull rate limit on shared Cloud Build worker IPs. | Mirror the OPA image into Artifact Registry (or configure an Artifact Registry remote repository proxy) and update Step 1's `name:` field. |
| `ValueError: Missing key inputs argument` from `google-genai` | `GOOGLE_GENAI_USE_VERTEXAI=true` is missing on Cloud Run. | Redeploy via updated `terraform/main.tf` or `pipelines/cloudbuild-deploy.yaml` (both set `GOOGLE_GENAI_USE_VERTEXAI=true`). |
| `ConfigException: Service host/port is not set` | `cluster_mode = "gke"` runs `load_incluster_config()`, which only exists inside a GKE pod (not Cloud Run). | Keep `cluster_mode = "memory"` on Cloud Run for initial testing, or add ADC-based GKE API auth / deploy in-cluster on GKE with Workload Identity. |
| `HTTP 401` calling `/v1/*` | Expected when `X-Goog-Authenticated-User-Email` is absent. | Put the service behind IAP for browser access, or pass `--dev_user_email=admin@example.com` **only** when running locally. |
| `HTTP 403` calling `/healthz` or timeout/404 | Caller lacks `roles/run.invoker`, OIDC `--audiences` does not match `RUNTIME_URL`, or caller is outside the VPC (`INGRESS_TRAFFIC_INTERNAL_ONLY`). | Call from an authorized VPC host and regenerate the token with `--audiences="${RUNTIME_URL}"`. |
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
