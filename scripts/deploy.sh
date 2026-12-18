#!/usr/bin/env bash
# ==============================================================================
# Cloud Shell-Hardened Deployment & Verification Helper (v0.11.1)
# ==============================================================================
# Eliminates the most common Cloud Shell deployment errors:
#   1. "Output build_staging_bucket not found" (never depends on terraform output;
#      auto-creates gs://${PROJECT_ID}-day2-build-staging + builder IAM if needed)
#   2. "storage.objects.get denied" for day2-adk-builder SA
#   3. Cloud Run --bootstrap_admin_email wiped out on redeploy (uses
#      pipelines/cloudbuild-deploy.yaml -> `gcloud run services update --image`)
#   4. Terraform "connection refused" / IPv6 errors in Cloud Shell (enforces
#      -parallelism=1 in Cloud Shell and checks IPv4 API reachability first)
#
# Usage:
#   ./scripts/deploy.sh --check                 # Verify gcloud/Cloud Shell setup
#   ./scripts/deploy.sh                         # Fast app/UI redeploy (default)
#   ./scripts/deploy.sh --tag v0.11.1            # Deploy a specific release tag
#   ./scripts/deploy.sh --infra                 # Terraform-only (Cloud Shell safe)
#   ./scripts/deploy.sh --full                  # Build image + Terraform apply
#   ./scripts/deploy.sh --rollback [REVISION]   # List or roll back Cloud Run rev
#   ./scripts/deploy.sh --dry-run               # Preflight + print commands only
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

MODE="app"
PROJECT_ID="${PROJECT_ID:-}"
REGION="${REGION:-}"
IMAGE_TAG="${IMAGE_TAG:-}"
REPO_NAME="${REPO_NAME:-gke-day2-platform}"
SERVICE_NAME="${SERVICE_NAME:-gke-day2-adk-runtime}"
DRY_RUN="false"
AUTO_YES="false"
ROLLBACK_REV=""

log()  { printf '[deploy] %s\n' "$*"; }
ok()   { printf '[  OK  ] %s\n' "$*"; }
warn() { printf '[ WARN ] %s\n' "$*" >&2; }
err()  { printf '[ERROR ] %s\n' "$*" >&2; }

usage() {
  cat <<'EOF'
Usage: ./scripts/deploy.sh [OPTIONS]

Modes (pick one; default is --app):
  --check                  Verify Cloud Shell, gcloud auth, APIs, SA, bucket, and Cloud Run
  --app                    Fast Code/UI redeploy via Cloud Build (preserves Terraform args)
  --infra                  Run Terraform fmt/validate/plan/apply with Cloud Shell safeguards
  --full                   Build & push image (cloudbuild-build.yaml) + Terraform apply
  --rollback [REVISION]    List revisions, or shift 100% traffic to REVISION

Options:
  --project <PROJECT_ID>   GCP project ID (auto-detected from tfvars or gcloud config)
  --region <REGION>        GCP region (auto-detected from tfvars or defaults to us-central1)
  --tag <IMAGE_TAG>        Container image tag (defaults to latest git tag or v0.11.1)
  --dry-run                Run preflight checks and print commands without executing mutations
  --yes, -y                Skip interactive approval prompt
  -h, --help               Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check)     MODE="check"; shift ;;
    --app)       MODE="app"; shift ;;
    --infra)     MODE="infra"; shift ;;
    --full)      MODE="full"; shift ;;
    --rollback)
      MODE="rollback"
      if [[ $# -gt 1 && "${2}" != --* ]]; then
        ROLLBACK_REV="$2"
        shift 2
      else
        shift
      fi
      ;;
    --project)   PROJECT_ID="$2"; shift 2 ;;
    --region)    REGION="$2"; shift 2 ;;
    --tag)       IMAGE_TAG="$2"; shift 2 ;;
    --dry-run)   DRY_RUN="true"; shift ;;
    --yes|-y)    AUTO_YES="true"; shift ;;
    -h|--help)   usage; exit 0 ;;
    *)           err "Unknown argument: $1"; usage; exit 2 ;;
  esac
done

# Helper: extract simple string assignment from terraform/terraform.tfvars if present
read_tfvar() {
  local key="$1"
  local tfvars="${REPO_ROOT}/terraform/terraform.tfvars"
  if [[ -f "${tfvars}" ]]; then
    sed -nE "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*\"([^\"]+)\".*/\1/p" "${tfvars}" | head -n 1
  fi
}

# 1. Resolve defaults
if [[ -z "${PROJECT_ID}" ]]; then
  PROJECT_ID="$(read_tfvar project_id || true)"
fi
if [[ -z "${PROJECT_ID}" ]] && command -v gcloud >/dev/null 2>&1; then
  PROJECT_ID="$(gcloud config get-value project --quiet 2>/dev/null || true)"
  [[ "${PROJECT_ID}" == "(unset)" ]] && PROJECT_ID=""
fi
if [[ -z "${REGION}" ]]; then
  REGION="$(read_tfvar region || true)"
fi
REGION="${REGION:-us-central1}"

if [[ -z "${IMAGE_TAG}" ]]; then
  IMAGE_TAG="$(git describe --tags --exact-match 2>/dev/null || git describe --tags --abbrev=0 2>/dev/null || echo 'v0.11.1')"
fi

STAGING_BUCKET="${PROJECT_ID}-day2-build-staging"
BUILDER_SA_EMAIL="day2-adk-builder@${PROJECT_ID}.iam.gserviceaccount.com"
BUILDER_SA_RESOURCE="projects/${PROJECT_ID}/serviceAccounts/${BUILDER_SA_EMAIL}"

IS_CLOUD_SHELL="${CLOUD_SHELL:-false}"
if [[ "${IS_CLOUD_SHELL}" == "true" ]]; then
  TF_PARALLELISM=1
else
  TF_PARALLELISM=4
fi

confirm_action() {
  local prompt="$1"
  if [[ "${DRY_RUN}" == "true" ]]; then
    log "[dry-run] Skipping execution: ${prompt}"
    return 0
  fi
  if [[ "${AUTO_YES}" == "true" ]]; then
    return 0
  fi
  printf '\n%s [y/N]: ' "${prompt}"
  read -r reply
  if [[ ! "${reply}" =~ ^[Yy]([Ee][Ss])?$ ]]; then
    log "Aborted by user."
    exit 0
  fi
}

# 2. Cloud Shell & gcloud preflight verification
run_preflight() {
  local failures=0
  log "=== Cloud Shell & gcloud Integration Check ==="

  if [[ "${IS_CLOUD_SHELL}" == "true" ]]; then
    ok "Running inside Google Cloud Shell (Terraform parallelism capped at ${TF_PARALLELISM})"
  else
    log "Running outside Cloud Shell (standard workstation; Terraform parallelism=${TF_PARALLELISM})"
  fi

  if ! command -v gcloud >/dev/null 2>&1; then
    err "gcloud CLI is not installed or not on PATH."
    return 1
  fi
  ok "gcloud found: $(gcloud version 2>/dev/null | head -n 1)"

  local active_account
  active_account="$(gcloud auth list --filter=status:ACTIVE --format='value(account)' --quiet 2>/dev/null | head -n 1 || true)"
  if [[ -z "${active_account}" ]]; then
    err "No active gcloud account. Run: gcloud auth login"
    failures=$((failures + 1))
  else
    ok "Authenticated as: ${active_account}"
  fi

  if [[ -z "${PROJECT_ID}" ]]; then
    err "PROJECT_ID is unset. Pass --project <ID>, set terraform/terraform.tfvars, or run: gcloud config set project <ID>"
    return 1
  fi

  local project_num
  project_num="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)' --quiet 2>/dev/null || true)"
  if [[ -z "${project_num}" ]]; then
    err "Cannot access project '${PROJECT_ID}'. Check project ID and IAM permissions."
    failures=$((failures + 1))
  else
    ok "Project verified: ${PROJECT_ID} (number: ${project_num}, region: ${REGION})"
  fi

  # Check IPv4 HTTPS reachability (catches broken Cloud Shell VM networking early)
  if command -v curl >/dev/null 2>&1; then
    if curl -4 -fsS --max-time 8 -o /dev/null https://storage.googleapis.com/generate_204 2>/dev/null; then
      ok "IPv4 connectivity to Google Cloud APIs verified"
    else
      warn "IPv4 connectivity check to storage.googleapis.com failed. If you are in Cloud Shell, try More (⋮) -> Restart."
    fi
  fi

  # Check core APIs
  local required_apis=(
    "cloudbuild.googleapis.com"
    "run.googleapis.com"
    "artifactregistry.googleapis.com"
    "storage.googleapis.com"
  )
  local enabled_apis
  enabled_apis="$(gcloud services list --enabled --project="${PROJECT_ID}" --format='value(config.name)' --quiet 2>/dev/null || true)"
  for api in "${required_apis[@]}"; do
    if grep -qx "${api}" <<< "${enabled_apis}"; then
      ok "API enabled: ${api}"
    else
      err "Required API not enabled: ${api}"
      failures=$((failures + 1))
    fi
  done

  # Check dedicated builder SA
  if gcloud iam service-accounts describe "${BUILDER_SA_EMAIL}" --project="${PROJECT_ID}" --format='value(email)' --quiet >/dev/null 2>&1; then
    ok "Builder SA exists: ${BUILDER_SA_EMAIL}"
  else
    err "Builder SA missing: ${BUILDER_SA_EMAIL} (run Terraform bootstrap first — see DEPLOYMENT_GUIDE.md)"
    failures=$((failures + 1))
  fi

  # Check Artifact Registry repo
  if gcloud artifacts repositories describe "${REPO_NAME}" --project="${PROJECT_ID}" --location="${REGION}" --format='value(name)' --quiet >/dev/null 2>&1; then
    ok "Artifact Registry repo exists: ${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}"
  else
    err "Artifact Registry repo '${REPO_NAME}' missing in ${REGION} (run Terraform bootstrap first)"
    failures=$((failures + 1))
  fi

  # Check staging bucket
  if gcloud storage buckets describe "gs://${STAGING_BUCKET}" --project="${PROJECT_ID}" --format='value(name)' --quiet >/dev/null 2>&1; then
    ok "Cloud Build staging bucket exists: gs://${STAGING_BUCKET}"
  else
    warn "Cloud Build staging bucket gs://${STAGING_BUCKET} does not exist yet (will be created automatically on deploy)"
  fi

  # Check Cloud Run service status
  local current_rev current_img
  current_rev="$(gcloud run services describe "${SERVICE_NAME}" --project="${PROJECT_ID}" --region="${REGION}" --format='value(status.latestReadyRevisionName)' --quiet 2>/dev/null || true)"
  current_img="$(gcloud run services describe "${SERVICE_NAME}" --project="${PROJECT_ID}" --region="${REGION}" --format='value(spec.template.spec.containers[0].image)' --quiet 2>/dev/null || true)"
  if [[ -n "${current_rev}" ]]; then
    ok "Cloud Run service '${SERVICE_NAME}' ready: ${current_rev} (${current_img})"
  else
    warn "Cloud Run service '${SERVICE_NAME}' not found yet in ${REGION} (expected before initial Terraform apply)"
  fi

  if [[ "${failures}" -gt 0 ]]; then
    err "Preflight failed with ${failures} issue(s). Resolve them before deploying."
    return 1
  fi
  ok "All preflight checks passed."
}

# 3. Ensure dedicated regional GCS staging bucket & builder IAM (no terraform output dependency)
ensure_staging_bucket() {
  if gcloud storage buckets describe "gs://${STAGING_BUCKET}" --project="${PROJECT_ID}" --format='value(name)' --quiet >/dev/null 2>&1; then
    ok "Using staging bucket: gs://${STAGING_BUCKET}"
  else
    log "Creating regional Cloud Build staging bucket: gs://${STAGING_BUCKET} (${REGION})"
    if [[ "${DRY_RUN}" == "true" ]]; then
      log "[dry-run] gcloud storage buckets create gs://${STAGING_BUCKET} --project=${PROJECT_ID} --location=${REGION} --uniform-bucket-level-access --public-access-prevention --quiet"
    else
      gcloud storage buckets create "gs://${STAGING_BUCKET}" \
        --project="${PROJECT_ID}" \
        --location="${REGION}" \
        --uniform-bucket-level-access \
        --public-access-prevention \
        --quiet
    fi
  fi

  log "Ensuring ${BUILDER_SA_EMAIL} has roles/storage.objectAdmin on gs://${STAGING_BUCKET}"
  if [[ "${DRY_RUN}" == "true" ]]; then
    log "[dry-run] gcloud storage buckets add-iam-policy-binding gs://${STAGING_BUCKET} --member=serviceAccount:${BUILDER_SA_EMAIL} --role=roles/storage.objectAdmin --quiet"
  else
    gcloud storage buckets add-iam-policy-binding "gs://${STAGING_BUCKET}" \
      --member="serviceAccount:${BUILDER_SA_EMAIL}" \
      --role="roles/storage.objectAdmin" \
      --quiet >/dev/null
    ok "Builder SA staging bucket IAM verified."
  fi
}

# 4. Post-deploy verification
verify_deployment() {
  log "=== Post-Deploy Verification ==="
  local rev img ready
  rev="$(gcloud run services describe "${SERVICE_NAME}" --project="${PROJECT_ID}" --region="${REGION}" --format='value(status.latestReadyRevisionName)' --quiet)"
  img="$(gcloud run services describe "${SERVICE_NAME}" --project="${PROJECT_ID}" --region="${REGION}" --format='value(spec.template.spec.containers[0].image)' --quiet)"
  ready="$(gcloud run services describe "${SERVICE_NAME}" --project="${PROJECT_ID}" --region="${REGION}" --format='value(status.conditions[0].status)' --quiet)"

  ok "Active revision : ${rev}"
  ok "Deployed image  : ${img}"
  ok "Service Ready   : ${ready}"

  if [[ "${img}" != *":${IMAGE_TAG}" ]]; then
    warn "Active image (${img}) does not end with :${IMAGE_TAG}!"
  fi

  local ui_url=""
  if command -v terraform >/dev/null 2>&1 && [[ -f "${REPO_ROOT}/terraform/terraform.tfstate" ]]; then
    ui_url="$(terraform -chdir=terraform output -raw public_ui_url 2>/dev/null || true)"
  fi
  if [[ -n "${ui_url}" ]]; then
    ok "Public Cockpit  : ${ui_url} (hard-refresh with Ctrl+Shift+R)"
  fi

  log "Checking recent ERROR logs for ${rev}..."
  local recent_errors
  recent_errors="$(gcloud logging read \
    "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"${SERVICE_NAME}\" AND resource.labels.revision_name=\"${rev}\" AND severity>=ERROR" \
    --project="${PROJECT_ID}" \
    --limit=5 \
    --format='table(timestamp,severity,textPayload)' \
    --quiet 2>/dev/null || true)"
  if [[ -n "${recent_errors}" ]]; then
    warn "Recent errors detected on ${rev}:"
    printf '%s\n' "${recent_errors}"
  else
    ok "No ERROR logs recorded on revision ${rev}."
  fi
}

# 5. Execute selected mode
run_preflight

if [[ "${MODE}" == "check" ]]; then
  exit 0
fi

if [[ "${MODE}" == "rollback" ]]; then
  if [[ -z "${ROLLBACK_REV}" ]]; then
    log "Recent revisions for ${SERVICE_NAME}:"
    gcloud run revisions list \
      --service="${SERVICE_NAME}" \
      --project="${PROJECT_ID}" \
      --region="${REGION}" \
      --limit=10 \
      --format='table(metadata.name,spec.containers[0].image,status.conditions[0].status,metadata.creationTimestamp)' \
      --quiet
    log "To roll back, run: ./scripts/deploy.sh --rollback <REVISION_NAME>"
    exit 0
  fi

  confirm_action "Shift 100% traffic of ${SERVICE_NAME} (${PROJECT_ID}/${REGION}) to ${ROLLBACK_REV}?"
  if [[ "${DRY_RUN}" == "true" ]]; then
    log "[dry-run] gcloud run services update-traffic ${SERVICE_NAME} --project=${PROJECT_ID} --region=${REGION} --to-revisions=${ROLLBACK_REV}=100 --quiet"
  else
    gcloud run services update-traffic "${SERVICE_NAME}" \
      --project="${PROJECT_ID}" \
      --region="${REGION}" \
      --to-revisions="${ROLLBACK_REV}=100" \
      --quiet
    ok "Rolled back ${SERVICE_NAME} to ${ROLLBACK_REV}."
  fi
  exit 0
fi

cat <<EOF

=== Deployment Plan ===
  Mode            : ${MODE}
  Project         : ${PROJECT_ID}
  Region          : ${REGION}
  Image Tag       : ${IMAGE_TAG}
  Target Image    : ${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/adk-runtime:${IMAGE_TAG}
  Staging Bucket  : gs://${STAGING_BUCKET}
  Builder SA      : ${BUILDER_SA_EMAIL}
  TF Parallelism  : ${TF_PARALLELISM}
  Dry Run         : ${DRY_RUN}
EOF

if [[ "${MODE}" == "app" ]]; then
  confirm_action "Build and deploy ${IMAGE_TAG} to Cloud Run service ${SERVICE_NAME} (preserving all Terraform args/env vars)?"
  ensure_staging_bucket

  if [[ "${DRY_RUN}" == "true" ]]; then
    log "[dry-run] gcloud builds submit . --project=${PROJECT_ID} --region=${REGION} --service-account=${BUILDER_SA_RESOURCE} --gcs-source-staging-dir=gs://${STAGING_BUCKET}/source --config=pipelines/cloudbuild-deploy.yaml --substitutions=_REGION=${REGION},_REPO=${REPO_NAME},_SERVICE=${SERVICE_NAME},_IMAGE_TAG=${IMAGE_TAG} --quiet"
    exit 0
  fi

  gcloud builds submit . \
    --project="${PROJECT_ID}" \
    --region="${REGION}" \
    --service-account="${BUILDER_SA_RESOURCE}" \
    --gcs-source-staging-dir="gs://${STAGING_BUCKET}/source" \
    --config=pipelines/cloudbuild-deploy.yaml \
    --substitutions="_REGION=${REGION},_REPO=${REPO_NAME},_SERVICE=${SERVICE_NAME},_IMAGE_TAG=${IMAGE_TAG}" \
    --quiet

  verify_deployment
  exit 0
fi

if [[ "${MODE}" == "full" ]]; then
  confirm_action "Build & push ${IMAGE_TAG} (cloudbuild-build.yaml) and then run Cloud Shell-safe Terraform apply?"
  ensure_staging_bucket

  if [[ "${DRY_RUN}" == "true" ]]; then
    log "[dry-run] gcloud builds submit . --project=${PROJECT_ID} --region=${REGION} --service-account=${BUILDER_SA_RESOURCE} --gcs-source-staging-dir=gs://${STAGING_BUCKET}/source --config=pipelines/cloudbuild-build.yaml --substitutions=_REGION=${REGION},_REPO=${REPO_NAME},_IMAGE_TAG=${IMAGE_TAG} --quiet"
  else
    gcloud builds submit . \
      --project="${PROJECT_ID}" \
      --region="${REGION}" \
      --service-account="${BUILDER_SA_RESOURCE}" \
      --gcs-source-staging-dir="gs://${STAGING_BUCKET}/source" \
      --config=pipelines/cloudbuild-build.yaml \
      --substitutions="_REGION=${REGION},_REPO=${REPO_NAME},_IMAGE_TAG=${IMAGE_TAG}" \
      --quiet
  fi
  MODE="infra"
fi

if [[ "${MODE}" == "infra" ]]; then
  if ! command -v terraform >/dev/null 2>&1; then
    err "terraform CLI is not installed."
    exit 1
  fi

  log "Running Terraform validation & plan (parallelism=${TF_PARALLELISM})..."
  terraform -chdir=terraform fmt -check
  terraform -chdir=terraform validate

  if [[ "${DRY_RUN}" == "true" ]]; then
    log "[dry-run] terraform -chdir=terraform plan -parallelism=${TF_PARALLELISM} -out=tfplan"
    log "[dry-run] terraform -chdir=terraform apply -parallelism=${TF_PARALLELISM} tfplan"
    exit 0
  fi

  terraform -chdir=terraform plan -parallelism="${TF_PARALLELISM}" -out=tfplan
  confirm_action "Apply Terraform plan (terraform/tfplan) to ${PROJECT_ID}?"
  terraform -chdir=terraform apply -parallelism="${TF_PARALLELISM}" tfplan
  verify_deployment
fi
