#!/usr/bin/env bash
# Build the three images with Cloud Build (no local Docker needed) and deploy
# everything in k8s/ to the cluster. GitHub Actions runs the same steps on every
# push to main; use this for a deploy from Cloud Shell.
#
#   ./scripts/deploy.sh            # tag = current git commit (or a timestamp)
#   TAG=d4 ./scripts/deploy.sh     # pick the tag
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

echo "== building images ${AR}/{catalog-v2,catalog-facade,frontend-search}:${TAG}"
gcloud builds submit --config cloudbuild.yaml --substitutions="_AR=${AR},_TAG=${TAG}" .

echo "== removing the pre-D4 services (search-agent, search-api) if present"
kubectl delete deployment search-agent search-api --ignore-not-found
kubectl delete service search-agent search-api --ignore-not-found
kubectl delete serviceaccount search-agent --ignore-not-found
kubectl delete podmonitoring search-api --ignore-not-found 2>/dev/null || true

echo "== applying k8s/"
kubectl kustomize k8s \
  | sed -e "s#image: catalog-v2\$#image: ${AR}/catalog-v2:${TAG}#" \
        -e "s#image: catalog-facade\$#image: ${AR}/catalog-facade:${TAG}#" \
        -e "s#image: frontend-search\$#image: ${AR}/frontend-search:${TAG}#" \
  | kubectl apply -f -

for d in productcatalogservice productcatalog-v2 catalog-facade frontend; do
  kubectl rollout status "deployment/$d" --timeout=300s
done
echo
echo "Deployed ${TAG}."
echo "Shop (with search box): http://$(kubectl get svc frontend-external -o jsonpath='{.status.loadBalancer.ingress[0].ip}')"
echo "Operator console:       kubectl port-forward svc/catalog-facade 8080:8080   then Web Preview > port 8080"
