#!/usr/bin/env bash
# Run the whole canary: 10% -> 25% -> 50% -> 100%. At each step: set the share,
# wait until the facade uses it, reset the step window, apply the same load for
# a fixed time through the shop, then evaluate the criteria and promote or roll
# back. Stops at the first HOLD or ROLLBACK. Evidence goes to canary/results/.
#
#   ./scripts/canary_run.sh              # all steps
#   STEPS="10" ./scripts/canary_run.sh   # one step (e.g. for the demo)
set -euo pipefail
cd "$(dirname "$0")/.."

STEPS="${STEPS:-10 25 50 100}"
CONSOLE="${CONSOLE:-http://127.0.0.1:8080}"
SHOP="${SHOP:-http://$(kubectl get svc frontend-external -o jsonpath='{.status.loadBalancer.ingress[0].ip}')}"
mkdir -p canary/results

if ! curl -sf "$CONSOLE/healthz" >/dev/null; then
  echo "Starting a port-forward to the facade console on $CONSOLE"
  kubectl port-forward svc/catalog-facade 8080:8080 >/dev/null 2>&1 &
  PF=$!; trap 'kill $PF 2>/dev/null || true' EXIT
  for _ in $(seq 1 20); do curl -sf "$CONSOLE/healthz" >/dev/null && break; sleep 1; done
fi

for step in $STEPS; do
  echo; echo "================ canary step ${step}% ================"
  bash scripts/canary.sh set "$step"
  echo -n "waiting for the facade to pick up ${step}%"
  for _ in $(seq 1 40); do
    cur="$(curl -s "$CONSOLE/stats" | python3 -c 'import json,sys; print(json.load(sys.stdin)["canary_percent"])' 2>/dev/null || echo)"
    [ "${cur%.*}" = "$step" ] && break; echo -n "."; sleep 5
  done; echo
  curl -s -X POST "$CONSOLE/stats/reset" >/dev/null
  python3 scripts/traffic.py --url "$SHOP"
  set +e
  python3 scripts/canary_check.py --url "$CONSOLE" --apply --out "canary/results/step-${step}.json"
  rc=$?
  set -e
  decision="$(python3 -c "import json; print(json.load(open('canary/results/step-${step}.json'))['decision'])")"
  if [ $rc -eq 2 ]; then echo "Rolled back at ${step}%."; exit 2; fi
  case "$decision" in PROMOTE*) ;; *) echo "Holding at ${step}%: $decision"; exit 0;; esac
done
echo; echo "Done: every step in [$STEPS] passed. v2 share now: $(kubectl get configmap search-canary -o jsonpath='{.data.v2_percent}')%."
