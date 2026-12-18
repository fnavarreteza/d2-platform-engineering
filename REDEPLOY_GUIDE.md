# Redeployment & Upgrade Guide (`v0.8.0`)

Use this guide whenever you pull new releases or make code, UI, policy, or infrastructure changes to an **already deployed** GCP Day-2 Agentic Engineering Platform.

*(For brand-new first-time installation from scratch, see [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md).)*

---

## 1. Prepare Your Shell Session

Run all commands from the **repository root** (`d2-platform-engineering/`):

```bash
git pull origin main
git log -n 1 --oneline

export PROJECT_ID="<your-gcp-project-id>"
export REGION="us-central1"
export REPO_NAME="gke-day2-platform"
export IMAGE_TAG="v0.8.0"                           # Match the release/tag you are deploying
export ADMIN_EMAIL="<your-google-account@domain>"   # Must match your IAP Google sign-in email

gcloud config set project "${PROJECT_ID}"

export BUILDER_SA_RESOURCE="$(terraform -chdir=terraform output -raw builder_service_account_resource)"
export BUILD_STAGING_BUCKET="${PROJECT_ID}-day2-build-staging"
```

Verify the dedicated Cloud Build staging bucket exists (one-time check after upgrading from `< v0.7.3`):

```bash
gcloud storage buckets describe "gs://${BUILD_STAGING_BUCKET}" --format='value(name)' || \
  terraform -chdir=terraform apply -auto-approve \
    -target=google_storage_bucket.day2_build_staging \
    -target=google_storage_bucket_iam_member.builder_staging_access
```

---

## 2. Choose the Right Redeploy Path

| What Changed? | Path to Use |
| :--- | :--- |
| Python backend (`gke_day2_platform/*.py`), Web Console UI (`web/*`), OPA policy (`policies/*`), or `requirements.txt` | **Scenario A — Fast Code / UI Redeploy** |
| Terraform files (`terraform/*.tf`), IAM bindings, External LB / IAP, or `terraform.tfvars` settings only | **Scenario B — Terraform-Only Update** |
| Both application code/UI **and** Terraform resources (e.g., upgrading to a new release like `v0.8.0`) | **Scenario C — Full Release Upgrade** |

---

## Scenario A — Fast Code / UI Redeploy (Cloud Build -> Cloud Run)

`pipelines/cloudbuild-deploy.yaml` runs `opa check`, builds the Docker image, pushes it to Artifact Registry, and rolls a new Cloud Run v2 revision while preserving Terraform-managed env vars (`ADMIN_REPORT_TOPIC`, `IAP_PROJECT_NUMBER`, `ALLOWED_OIDC_EMAILS`):

```bash
gcloud builds submit . \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --service-account="${BUILDER_SA_RESOURCE}" \
  --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
  --config=pipelines/cloudbuild-deploy.yaml \
  --substitutions="^##^_REGION=${REGION}##_REPO=${REPO_NAME}##_IMAGE_TAG=${IMAGE_TAG}##_SCOPE_TYPE=single_project##_TARGET_PROJECT_IDS=${PROJECT_ID}##_FOLDER_ID=##_ORGANIZATION_ID=##_RESOURCE_TYPES=gke,cloud_run,cloud_sql,gce,dataproc,vertex_ai##_AUTONOMY_LEVEL=L0##_EXECUTION_MODE=dry_run##_CLUSTER_MODE=memory##_INVENTORY_MODE=memory##_CONTACTS_MODE=gcp##_SECURITY_MODE=memory##_TELEMETRY_MODE=memory##_INGRESS=internal-and-cloud-load-balancing##_AUTH_MODE=iap_strict##_PUBLIC_LB_ENABLED=true##_BOOTSTRAP_ADMIN_EMAIL=${ADMIN_EMAIL}"
```

> **Keep Terraform in sync:** Update `container_image` in `terraform/terraform.tfvars` to `...adk-runtime:${IMAGE_TAG}` so the next `terraform apply` does not roll back Cloud Run to an older tag.

---

## Scenario B — Terraform-Only Update (IAM, LB/IAP, Settings)

Use this when you edit `terraform/terraform.tfvars` (e.g., adding users to `iap_allowed_members` or `bootstrap_admin_email`, switching `inventory_mode = "gcp"`, or changing `scope_type`) or pull Terraform changes:

```bash
terraform -chdir=terraform fmt -check
terraform -chdir=terraform validate
terraform -chdir=terraform plan -out=tfplan
terraform -chdir=terraform apply tfplan
```

To update **only** the Cloud Run service configuration (e.g., changing `bootstrap_admin_email` or backend flags) without touching Load Balancer resources:

```bash
terraform -chdir=terraform apply -target=google_cloud_run_v2_service.day2_runtime
```

---

## Scenario C — Full Release Upgrade (Code + Terraform)

When upgrading to a new release that changes **both** container code and Terraform resources:

1. **Build and push the new image first** (without touching Cloud Run yet):
   ```bash
   gcloud builds submit . \
     --project="${PROJECT_ID}" \
     --region="${REGION}" \
     --service-account="${BUILDER_SA_RESOURCE}" \
     --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
     --config=pipelines/cloudbuild-build.yaml \
     --substitutions="_REGION=${REGION},_REPO=${REPO_NAME},_IMAGE_TAG=${IMAGE_TAG}"
   ```
2. **Update `container_image` in `terraform/terraform.tfvars`** to match `${IMAGE_TAG}`:
   ```hcl
   container_image = "us-central1-docker.pkg.dev/<PROJECT_ID>/gke-day2-platform/adk-runtime:v0.8.0"
   ```
3. **Apply Terraform** to roll the new Cloud Run revision and sync all infrastructure changes together:
   ```bash
   terraform -chdir=terraform plan -out=tfplan
   terraform -chdir=terraform apply tfplan
   ```

---

## 3. Verifying Your Redeploy

1. **Confirm the active Cloud Run revision and image tag:**
   ```bash
   gcloud run services describe gke-day2-adk-runtime \
     --project="${PROJECT_ID}" \
     --region="${REGION}" \
     --format="table(status.latestReadyRevisionName,spec.template.spec.containers[0].image)"
   ```
2. **Open the Public Cockpit UI** (hard-refresh with `Ctrl+Shift+R` / `Cmd+Shift+R` to clear cached static CSS/JS):
   ```bash
   terraform -chdir=terraform output -raw public_ui_url
   ```
3. **Check recent Cloud Run logs for errors:**
   ```bash
   gcloud logging read \
     'resource.type="cloud_run_revision" AND resource.labels.service_name="gke-day2-adk-runtime" AND severity>=ERROR' \
     --project="${PROJECT_ID}" \
     --limit=10 \
     --format="table(timestamp,severity,textPayload)"
   ```

---

## 4. Instant Rollback & Emergency Kill Switch

### Roll Back to a Previous Cloud Run Revision
List recent revisions and shift 100% traffic back immediately:

```bash
gcloud run revisions list \
  --service=gke-day2-adk-runtime \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --format="table(metadata.name,spec.containers[0].image,status.conditions[0].status)"

gcloud run services update-traffic gke-day2-adk-runtime \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --to-revisions="<PREVIOUS_REVISION_NAME>=100"
```

### Emergency `dry_run` Kill Switch
Immediately halt all mutations and outbound notifications while keeping IAP auth active:

```bash
gcloud run services update gke-day2-adk-runtime \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --args="--mode=server,--autonomy_level=L0,--execution_mode=dry_run,--cluster_mode=memory,--inventory_mode=memory,--contacts_mode=gcp,--security_mode=memory,--telemetry_mode=memory,--default_project_id=${PROJECT_ID},--auth_mode=iap_strict,--bootstrap_admin_email=${ADMIN_EMAIL},--invoker_sa_email=day2-adk-invoker@${PROJECT_ID}.iam.gserviceaccount.com,--public_lb_enabled=true"
```
