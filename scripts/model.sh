#!/usr/bin/env bash
# Choose the model behind v2's agent.
#   bash scripts/model.sh gemini    # Gemini 3.1 Flash-Lite on Vertex AI (the product)
#   bash scripts/model.sh offline   # built-in rule-based test model: no Vertex AI calls, no model cost.
#                                     Used for the canary promotion demo because the free-trial
#                                     account refuses most Gemini calls (403). Say so when you use it.
#   bash scripts/model.sh status
set -euo pipefail
case "${1:-status}" in
  gemini)  kubectl set env deployment/productcatalog-v2 MODEL_PROVIDER=gemini >/dev/null ;;
  offline) kubectl set env deployment/productcatalog-v2 MODEL_PROVIDER=fake >/dev/null ;;
  status)  v="$(kubectl get deployment productcatalog-v2 -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="MODEL_PROVIDER")].value}')"
           echo "v2 model: ${v:-gemini}"; exit 0 ;;
  *)       echo "usage: $0 gemini | offline | status"; exit 1 ;;
esac
kubectl rollout status deployment/productcatalog-v2 --timeout=300s
echo "v2 model: $1"
