# Redeployment & Upgrade Guide (`v0.11.0`)

Use this guide whenever you pull new releases or make code, UI, policy, or infrastructure changes to an **already deployed** GCP Day-2 Agentic Engineering Platform.

*(For brand-new first-time installation from scratch, see [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md).)*

---

## 1. Recommended: One-Command Cloud Shell-Safe Deploy (`scripts/deploy.sh`)

`scripts/deploy.sh` automates the full redeploy workflow and eliminates the most common Cloud Shell deployment errors:
- Verifies `gcloud` auth, active project, IPv4 API reachability, required APIs, `day2-adk-builder` SA, Artifact Registry repo, and Cloud Run status (`--check`).
- Never depends on `terraform output -raw build_staging_bucket` — automatically creates `gs://${PROJECT_ID}-day2-build-staging` and grants `roles/storage.objectAdmin` to `day2-adk-builder` if missing.
- Uses `pipelines/cloudbuild-deploy.yaml` (`gcloud run services update --image=...`) so all Terraform-managed Cloud Run flags (`--bootstrap_admin_email`, `--scope_type`, `--execution_mode`, `--ingress`, env vars) are **preserved automatically**.
- Caps Terraform to `-parallelism=1` inside Cloud Shell to avoid `connection refused` / IPv6 socket exhaustion.
- Prompts for your explicit approval before every mutating step, then verifies the new Cloud Run revision and checks Cloud Logging for startup errors.

### Quick Start in Cloud Shell

Run from the **repository root** (`d2-platform-engineering/`):

```bash
git pull origin main
chmod +x scripts/deploy.sh

# 1. Verify Cloud Shell & gcloud integration (read-only)
./scripts/deploy.sh --check

# 2. Fast Code / UI redeploy (auto-detects project, region, and latest git tag)
./scripts/deploy.sh
```

### Common Options

| Command | What It Does |
| :--- | :--- |
| `./scripts/deploy.sh --check` | Read-only verification of Cloud Shell, `gcloud` auth, APIs, builder SA, staging bucket, and Cloud Run |
| `./scripts/deploy.sh --dry-run` | Runs preflight checks and prints the exact deploy commands without executing mutations |
| `./scripts/deploy.sh` | Fast Code/UI redeploy using the latest git tag (prompts for approval before deploying) |
| `./scripts/deploy.sh --tag v0.11.0` | Deploy a specific image tag |
| `./scripts/deploy.sh --infra` | Run Terraform `fmt`/`validate`/`plan`/`apply` with Cloud Shell `-parallelism=1` safeguards |
| `./scripts/deploy.sh --full` | Build & push image (`cloudbuild-build.yaml`) + Cloud Shell-safe Terraform apply |
| `./scripts/deploy.sh --rollback` | List recent Cloud Run revisions (pass `--rollback <REVISION>` to shift 100% traffic back) |

---

## 2. Manual Commands (If Running Without `scripts/deploy.sh`)

### Scenario A — Fast Code / UI Redeploy (Cloud Build -> Cloud Run)

`pipelines/cloudbuild-deploy.yaml` runs `opa check`, builds and pushes the image, and calls `gcloud run services update --image=...` so all existing Terraform-managed args and env vars stay intact:

```bash
git pull origin main
export PROJECT_ID="<your-gcp-project-id>"
export REGION="us-central1"
export REPO_NAME="gke-day2-platform"
export IMAGE_TAG="v0.11.0"
export BUILDER_SA_RESOURCE="projects/${PROJECT_ID}/serviceAccounts/day2-adk-builder@${PROJECT_ID}.iam.gserviceaccount.com"
export BUILD_STAGING_BUCKET="${PROJECT_ID}-day2-build-staging"

gcloud builds submit . \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --service-account="${BUILDER_SA_RESOURCE}" \
  --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
  --config=pipelines/cloudbuild-deploy.yaml \
  --substitutions="_REGION=${REGION},_REPO=${REPO_NAME},_IMAGE_TAG=${IMAGE_TAG}"
```

> **Keep Terraform in sync:** Update `container_image` in `terraform/terraform.tfvars` to `...adk-runtime:${IMAGE_TAG}` before your next Terraform apply so Terraform does not revert Cloud Run to an older image tag.

### Scenario B — Terraform-Only Update (Cloud Shell Safe)

In Cloud Shell, always pass `-parallelism=1` to avoid transient `connection refused` / IPv6 dial errors against `compute.googleapis.com` and `artifactregistry.googleapis.com`:

```bash
terraform -chdir=terraform fmt -check
terraform -chdir=terraform validate
terraform -chdir=terraform plan -parallelism=1 -out=tfplan
terraform -chdir=terraform apply -parallelism=1 tfplan
```

If Cloud Shell still reports `connect: connection refused` or `cannot assign requested address`, restart the Cloud Shell VM via **⋮ (More) → Restart** and retry with `-parallelism=1`.

### Scenario C — Full Release Upgrade (Code + Terraform)

1. Build and push the image first (`pipelines/cloudbuild-build.yaml`):
   ```bash
   gcloud builds submit . \
     --project="${PROJECT_ID}" \
     --region="${REGION}" \
     --service-account="${BUILDER_SA_RESOURCE}" \
     --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
     --config=pipelines/cloudbuild-build.yaml \
     --substitutions="_REGION=${REGION},_REPO=${REPO_NAME},_IMAGE_TAG=${IMAGE_TAG}"
   ```
2. Update `container_image` in `terraform/terraform.tfvars` to `...adk-runtime:${IMAGE_TAG}`.
3. Apply Terraform with `-parallelism=1`:
   ```bash
   terraform -chdir=terraform plan -parallelism=1 -out=tfplan
   terraform -chdir=terraform apply -parallelism=1 tfplan
   ```

---

## 3. Verification & Rollback

### Verify Active Revision & Logs
```bash
gcloud run services describe gke-day2-adk-runtime \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --format="table(status.latestReadyRevisionName,spec.template.spec.containers[0].image)"

gcloud logging read \
  'resource.type="cloud_run_revision" AND resource.labels.service_name="gke-day2-adk-runtime" AND severity>=ERROR' \
  --project="${PROJECT_ID}" \
  --limit=10 \
  --format="table(timestamp,severity,textPayload)"
```

### Instant Rollback
```bash
./scripts/deploy.sh --rollback
./scripts/deploy.sh --rollback <PREVIOUS_REVISION_NAME>
```

### Emergency `dry_run` Kill Switch
```bash
gcloud run services update gke-day2-adk-runtime \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --args="--mode=server,--autonomy_level=L0,--execution_mode=dry_run,--cluster_mode=memory,--inventory_mode=memory,--contacts_mode=gcp,--security_mode=memory,--telemetry_mode=memory,--default_project_id=${PROJECT_ID},--auth_mode=iap_strict,--bootstrap_admin_email=${ADMIN_EMAIL},--invoker_sa_email=day2-adk-invoker@${PROJECT_ID}.iam.gserviceaccount.com,--public_lb_enabled=true"
```
