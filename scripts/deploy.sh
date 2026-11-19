#!/usr/bin/env bash
# Build both images with Cloud Build (no local Docker needed) and deploy
# everything in k8s/ to the cluster. GitHub Actions runs the same steps on
# every push to main; use this for the first deploy or from your laptop.
#
#   ./scripts/deploy.sh            # tag = current git commit (or a timestamp)
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
: "${PROJECT_ID:?no project selected: run  gcloud config set project YOUR_PROJECT_ID}"
REGION="${REGION:-us-central1}"
CLUSTER="${CLUSTER:-boutique}"
REPO="${REPO:-boutique}"
TAG="${TAG:-$(git rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M%S)}"
AR="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}"

gcloud config set project "$PROJECT_ID" >/dev/null
gcloud container clusters get-credentials "$CLUSTER" --region "$REGION" >/dev/null

echo "== building images ${AR}/search-{agent,api}:${TAG}"
gcloud builds submit --config cloudbuild.yaml --substitutions="_AR=${AR},_TAG=${TAG}" .

echo "== applying k8s/"
kubectl kustomize k8s \
  | sed -e "s#image: search-agent\$#image: ${AR}/search-agent:${TAG}#" \
        -e "s#image: search-api\$#image: ${AR}/search-api:${TAG}#" \
  | kubectl apply -f -

kubectl rollout status deployment/search-agent --timeout=180s
kubectl rollout status deployment/search-api --timeout=180s
kubectl rollout status deployment/productcatalogservice --timeout=180s
echo
echo "Deployed ${TAG}."
echo "Shop:   http://$(kubectl get svc frontend-external -o jsonpath='{.status.loadBalancer.ingress[0].ip}')"
echo "Search: kubectl port-forward svc/search-api 8080:8080   then Web Preview > Preview on port 8080"
