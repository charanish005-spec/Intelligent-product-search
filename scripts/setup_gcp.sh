#!/usr/bin/env bash
# One-time Google Cloud setup for the project. Safe to re-run: steps that
# already exist are skipped.
#
# In Cloud Shell, with your project selected, this is enough:
#   ./scripts/setup_gcp.sh
# Optional:
#   export PROJECT_ID=...        # default: the project selected in gcloud / Cloud Shell
#   export BILLING_ACCOUNT=...   # default: the project's billing account
#   export GITHUB_REPO=owner/name               # also set up GitHub Actions deploys
#   export TEAM_EMAILS="a@x.com,b@y.com"        # extra people who get budget alerts
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
: "${PROJECT_ID:?no project selected: run  gcloud config set project YOUR_PROJECT_ID}"
REGION="${REGION:-us-central1}"
CLUSTER="${CLUSTER:-boutique}"
REPO="${REPO:-boutique}"
BUDGET_USD="${BUDGET_USD:-100}"   # in the billing account's own currency

step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
exists() { "$@" >/dev/null 2>&1; }

gcloud config set project "$PROJECT_ID" >/dev/null
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
BILLING_ACCOUNT="${BILLING_ACCOUNT:-$(gcloud billing projects describe "$PROJECT_ID" --format='value(billingAccountName)' | sed 's#billingAccounts/##')}"
: "${BILLING_ACCOUNT:?this project has no billing account: link it in Console > Billing}"
echo "Project: $PROJECT_ID   Billing account: $BILLING_ACCOUNT   Region: $REGION"

step "1/7 Enable APIs"
gcloud services enable container.googleapis.com artifactregistry.googleapis.com aiplatform.googleapis.com \
  monitoring.googleapis.com logging.googleapis.com billingbudgets.googleapis.com cloudbuild.googleapis.com \
  iamcredentials.googleapis.com sts.googleapis.com cloudresourcemanager.googleapis.com redis.googleapis.com

step "2/7 GKE Autopilot cluster '$CLUSTER' in $REGION (takes ~10 min the first time)"
if ! exists gcloud container clusters describe "$CLUSTER" --region "$REGION"; then
  gcloud container clusters create-auto "$CLUSTER" --region "$REGION"
fi
gcloud container clusters get-credentials "$CLUSTER" --region "$REGION"

step "3/7 Artifact Registry repository '$REPO'"
if ! exists gcloud artifacts repositories describe "$REPO" --location "$REGION"; then
  gcloud artifacts repositories create "$REPO" --repository-format=docker --location="$REGION" \
    --description="Intelligent Product Search images"
fi

step "4/7 Let the search-agent pod call Vertex AI (Workload Identity, no keys)"
gcloud projects add-iam-policy-binding "$PROJECT_ID" --condition=None --quiet \
  --role=roles/aiplatform.user \
  --member="principal://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${PROJECT_ID}.svc.id.goog/subject/ns/default/sa/search-agent" >/dev/null

# Cloud Build and GKE nodes run as the Compute Engine default service account on
# newer projects; make sure it can read the build source, push/pull images and log.
COMPUTE_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
for role in roles/artifactregistry.writer roles/storage.objectViewer roles/logging.logWriter; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --condition=None --quiet \
    --member="serviceAccount:${COMPUTE_SA}" --role="$role" >/dev/null
done

step "5/7 GitHub Actions deploy identity (Workload Identity Federation, no keys)"
SA="github-deployer@${PROJECT_ID}.iam.gserviceaccount.com"
if [ -z "${GITHUB_REPO:-}" ]; then
  echo "GITHUB_REPO not set: skipping (deploy with ./scripts/deploy.sh; re-run later with GITHUB_REPO=owner/name)"
else
exists gcloud iam service-accounts describe "$SA" || \
  gcloud iam service-accounts create github-deployer --display-name="GitHub Actions deployer"
for role in roles/artifactregistry.writer roles/container.developer; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --condition=None --quiet \
    --member="serviceAccount:${SA}" --role="$role" >/dev/null
done
exists gcloud iam workload-identity-pools describe github --location=global || \
  gcloud iam workload-identity-pools create github --location=global --display-name="GitHub Actions"
exists gcloud iam workload-identity-pools providers describe github --location=global --workload-identity-pool=github || \
  gcloud iam workload-identity-pools providers create-oidc github --location=global --workload-identity-pool=github \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" \
    --attribute-condition="assertion.repository=='${GITHUB_REPO}'"
gcloud iam service-accounts add-iam-policy-binding "$SA" --quiet --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/attribute.repository/${GITHUB_REPO}" >/dev/null
fi

CURRENCY="$(gcloud billing accounts describe "$BILLING_ACCOUNT" --format='value(currencyCode)')"
step "6/7 Budget ${BUDGET_USD} ${CURRENCY} with alerts at 50%, 75%, 90%, 100% and 100% forecast"
CHANNEL_ARGS=()
if [ -n "${TEAM_EMAILS:-}" ]; then
  channels=()
  IFS=',' read -ra emails <<< "$TEAM_EMAILS"
  for e in "${emails[@]}"; do
    e="$(echo "$e" | xargs)"
    id="$(gcloud beta monitoring channels list --filter="labels.email_address=\"$e\"" --format='value(name)' | head -1)"
    [ -n "$id" ] || id="$(gcloud beta monitoring channels create --type=email --display-name="$e" \
      --channel-labels=email_address="$e" --format='value(name)')"
    channels+=("$id")
  done
  CHANNEL_ARGS=(--notifications-rule-monitoring-notification-channels="$(IFS=,; echo "${channels[*]}")")
fi
if ! gcloud billing budgets list --billing-account="$BILLING_ACCOUNT" --format='value(displayName)' | grep -qx "ips-${PROJECT_ID}"; then
  gcloud billing budgets create --billing-account="$BILLING_ACCOUNT" --display-name="ips-${PROJECT_ID}" \
    --budget-amount="${BUDGET_USD}${CURRENCY}" --filter-projects="projects/${PROJECT_ID}" \
    --threshold-rule=percent=0.5 --threshold-rule=percent=0.75 --threshold-rule=percent=0.9 \
    --threshold-rule=percent=1.0 --threshold-rule=percent=1.0,basis=forecasted-spend \
    "${CHANNEL_ARGS[@]}"
fi

step "7/7 Values for GitHub → Settings → Secrets and variables → Actions"
[ -n "${GITHUB_REPO:-}" ] && cat <<EOF
  GCP_PROJECT_ID   = ${PROJECT_ID}
  GCP_REGION       = ${REGION}
  WIF_PROVIDER     = projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/providers/github
  WIF_SERVICE_ACCOUNT = ${SA}
EOF
echo
echo "Done. Next: ./scripts/deploy.sh"
