#!/usr/bin/env bash
# Inject a fault into v2 for the rollback demo, and remove it afterwards.
#   ./scripts/inject_fault.sh errors 0.5   # half of v2's searches fail (gRPC UNAVAILABLE)
#   ./scripts/inject_fault.sh delay 5      # every v2 search takes 5 s longer
#   ./scripts/inject_fault.sh off
set -euo pipefail
case "${1:-}" in
  errors) kubectl set env deployment/productcatalog-v2 FAULT_ERROR_RATE="${2:-0.5}" FAULT_DELAY_S=0 ;;
  delay)  kubectl set env deployment/productcatalog-v2 FAULT_DELAY_S="${2:-5}" FAULT_ERROR_RATE=0 ;;
  off)    kubectl set env deployment/productcatalog-v2 FAULT_ERROR_RATE=0 FAULT_DELAY_S=0 ;;
  *)      echo "usage: $0 errors RATE | delay SECONDS | off"; exit 1 ;;
esac
kubectl rollout status deployment/productcatalog-v2 --timeout=180s
