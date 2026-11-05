#!/usr/bin/env bash
# Run the whole search stack on your laptop:
#   fake productcatalogservice (gRPC :3550) -> search-agent (:8081) -> search-api (:8080)
#
#   MODEL_PROVIDER=fake ./scripts/run_local.sh      # no cloud needed (rule-based test model)
#   ./scripts/run_local.sh                          # real Gemini: needs `gcloud auth application-default login`
#                                                   # and GOOGLE_CLOUD_PROJECT set
# Then open http://localhost:8080 . Ctrl+C stops everything.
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

python scripts/fake_catalog_server.py --port 3550 & pids+=($!)
sleep 1
CATALOG_ADDR=localhost:3550 uvicorn search_agent.main:create_app --factory --port 8081 --log-level warning & pids+=($!)
CATALOG_ADDR=localhost:3550 V2_URL=http://localhost:8081 CANARY_FILE=.local/v2_percent \
  uvicorn search_api.main:create_app --factory --port 8080 --log-level warning & pids+=($!)

echo "search-api on http://localhost:8080 (model: $MODEL_PROVIDER, v2 share: $(cat .local/v2_percent)%)"
echo "change the split live with: echo 25 > .local/v2_percent"
wait
