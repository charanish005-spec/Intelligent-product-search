#!/usr/bin/env bash
# Run the catalog stack on your laptop or in Cloud Shell, no cluster needed:
#   v1  fake productcatalogservice (gRPC :3551, serves k8s/catalog/products.json)
#   v2  productcatalog-v2          (gRPC :3552)
#   facade                          (gRPC :3550, operator console http://localhost:8080)
#
#   MODEL_PROVIDER=fake ./scripts/run_local.sh     # no cloud (rule-based test stand-in for Gemini)
#   ./scripts/run_local.sh                         # real Gemini: gcloud auth application-default login,
#                                                  # and GOOGLE_CLOUD_PROJECT set
# Change the split live: echo 25 > .local/v2_percent      Ctrl+C stops everything.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD:$PWD/services"
export MODEL_PROVIDER="${MODEL_PROVIDER:-gemini}"
[ -f ipsearch/genproto/demo_pb2.py ] || bash scripts/gen_proto.sh

mkdir -p .local
echo "${V2_PERCENT:-50}" > .local/v2_percent

pids=()
cleanup() { kill "${pids[@]}" 2>/dev/null || true; }
trap cleanup EXIT INT TERM

python scripts/fake_catalog_server.py --port 3551 & pids+=($!)
sleep 1
PORT=3552 V1_ADDR=localhost:3551 TRACE_STORE="${TRACE_STORE:-memory}" python -m catalog_v2.server & pids+=($!)
GRPC_PORT=3550 HTTP_PORT=8080 V1_ADDR=localhost:3551 V2_ADDR=localhost:3552 CANARY_FILE=.local/v2_percent \
  python -m catalog_facade.server & pids+=($!)

echo "facade on :3550 (gRPC) and http://localhost:8080 (console); model: $MODEL_PROVIDER; v2 share: $(cat .local/v2_percent)%"
wait
