#!/usr/bin/env bash
# Save money between work sessions: Autopilot bills for running pods only.
#   ./scripts/scale.sh down    # every deployment to 0 replicas (the 100% budget action)
#   ./scripts/scale.sh up      # back to 1 replica each
set -euo pipefail
case "${1:-}" in
  down) kubectl scale deployment --all --replicas=0 ;;
  up)   kubectl scale deployment --all --replicas=1
        kubectl rollout status deployment/catalog-facade --timeout=300s ;;
  *)    echo "usage: $0 down|up"; exit 1 ;;
esac
