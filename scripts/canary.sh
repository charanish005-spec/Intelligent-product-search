#!/usr/bin/env bash
# Change the share of searches that go to v2. the catalog facade picks the new value up
# within about a minute (the time Kubernetes takes to refresh a mounted ConfigMap).
#
#   ./scripts/canary.sh status
#   ./scripts/canary.sh set 10        # stages: 10 -> 25 -> 50 -> 100
#   ./scripts/canary.sh promote       # next stage
#   ./scripts/canary.sh rollback      # all searches back to v1
set -euo pipefail
STAGES=(0 10 25 50 100)

current() {
  kubectl get configmap search-canary -o jsonpath='{.data.v2_percent}' 2>/dev/null || true
}

set_percent() {
  kubectl create configmap search-canary --from-literal=v2_percent="$1" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  echo "v2 now gets $1% of searches (takes effect within ~60 s)"
}

case "${1:-status}" in
  status)   echo "v2 share: $(current || echo 0)%";;
  set)      [[ "${2:-}" =~ ^([0-9]|[1-9][0-9]|100)$ ]] || { echo "usage: $0 set 0-100"; exit 1; }
            set_percent "$2";;
  promote)  cur="$(current)"; cur="${cur:-0}"
            for s in "${STAGES[@]}"; do if (( s > cur )); then set_percent "$s"; exit 0; fi; done
            echo "already at 100%";;
  rollback) set_percent 0;;
  *)        echo "usage: $0 status | set N | promote | rollback"; exit 1;;
esac
