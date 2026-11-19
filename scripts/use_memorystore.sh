#!/usr/bin/env bash
# For the final demo: move shopping carts from the in-cluster redis-cart pod to
# Memorystore for Redis (Basic, 1 GB, about $0.049 per hour). Undo with --undo,
# which also deletes the instance so it stops billing.
#
#   export PROJECT_ID=your-project-id
#   ./scripts/use_memorystore.sh          # create + switch
#   ./scripts/use_memorystore.sh --undo   # switch back + delete
set -euo pipefail
PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
: "${PROJECT_ID:?no project selected: run  gcloud config set project YOUR_PROJECT_ID}"
REGION="${REGION:-us-central1}"
NAME="${NAME:-carts}"
gcloud config set project "$PROJECT_ID" >/dev/null

if [ "${1:-}" = "--undo" ]; then
  kubectl set env deployment/cartservice REDIS_ADDR=redis-cart:6379
  kubectl scale deployment/redis-cart --replicas=1
  gcloud redis instances delete "$NAME" --region "$REGION" --quiet
  exit 0
fi

gcloud redis instances describe "$NAME" --region "$REGION" >/dev/null 2>&1 || \
  gcloud redis instances create "$NAME" --region "$REGION" --tier=basic --size=1 --redis-version=redis_7_2
HOST="$(gcloud redis instances describe "$NAME" --region "$REGION" --format='value(host)')"
kubectl set env deployment/cartservice REDIS_ADDR="${HOST}:6379"
kubectl rollout status deployment/cartservice --timeout=180s
kubectl scale deployment/redis-cart --replicas=0
echo "cartservice now uses Memorystore at ${HOST}:6379"
