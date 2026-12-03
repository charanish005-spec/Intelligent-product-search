#!/usr/bin/env bash
# Everything D4 needs from Google Cloud, in one run from Cloud Shell:
#   1. setup (idempotent: skips what already exists)   2. build and deploy
#   3. Gemini refusal check, picks the best endpoint     4. canary demo:
#      one step with no fault (promotion) and one step with an injected fault (rollback)
#   5. cost report        6. evidence bundle ~/d4-results.tgz     7. scale to zero
#
#   bash scripts/d4_run.sh                 # full run (~25 min, more if the cluster is new)
#   KEEP_RUNNING=1 bash scripts/d4_run.sh  # leave the pods running afterwards (live demo)
#   SKIP_SETUP=1 SKIP_DEPLOY=1 bash scripts/d4_run.sh   # only the canary demo and the report
#   SKIP_SETUP=1 SKIP_DEPLOY=1 DEMO_MODEL=offline OUT_DIR=d4-results-offline bash scripts/d4_run.sh
#       # canary demo with v2 on the offline test model (free-trial accounts refuse most Gemini calls)
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
OUT_DIR="${OUT_DIR:-d4-results}"
OUT="$ROOT/$OUT_DIR"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/run.log") 2>&1

say() { printf '\n\033[1;35m==== %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mSTOPPED: %s\033[0m\nSend me d4-results/run.log (or a screenshot of this).\n' "$*"; exit 1; }

PROJECT_ID="$(gcloud config get-value project 2>/dev/null)"
[ -n "$PROJECT_ID" ] || die "no project selected: run  gcloud config set project YOUR_PROJECT_ID"
export GITHUB_REPO="${GITHUB_REPO:-charanish005-spec/Intelligent-product-search}"
echo "Project: $PROJECT_ID    started: $(date)"

say "0/7 Python packages for the load generator and the checks"
pip3 install --user -q httpx==0.28.1 pyyaml >/dev/null || die "pip install failed"

if [ -z "${SKIP_SETUP:-}" ]; then
  say "1/7 Setup (APIs, cluster, registry, Firestore, IAM, GitHub identity, budget)"
  bash scripts/setup_gcp.sh | tee "$OUT/setup.txt" || die "setup_gcp.sh failed"
fi
gcloud container clusters get-credentials boutique --region us-central1 >/dev/null || die "cluster not reachable"

if [ -z "${SKIP_DEPLOY:-}" ]; then
  say "2/7 Build the 3 images with Cloud Build and deploy (~10 min)"
  bash scripts/deploy.sh || die "deploy failed"
fi
say "2b/7 Make sure every deployment has a running pod"
kubectl scale deployment --all --replicas=1 >/dev/null
for d in productcatalogservice productcatalog-v2 catalog-facade frontend; do
  kubectl rollout status "deployment/$d" --timeout=600s || die "deployment $d did not become ready"
done

say "3/7 How often does Gemini refuse? (20 calls each: global, us-central1)"
bash scripts/check_gemini.sh | tee "$OUT/gemini_check.txt"
best="$(awk '{ ok=0; for(i=2;i<=NF;i+=2) if ($(i+1)=="200") ok=$i; print ok, $1 }' "$OUT/gemini_check.txt" | sort -rn | head -1 | cut -d' ' -f2)"
if [ -n "$best" ]; then
  echo "Using endpoint: $best"
  kubectl set env deployment/productcatalog-v2 GOOGLE_CLOUD_LOCATION="$best" >/dev/null
  kubectl rollout status deployment/productcatalog-v2 --timeout=300s
fi

say "4/7 Shop address"
for _ in $(seq 1 60); do
  IP="$(kubectl get svc frontend-external -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null)"
  [ -n "$IP" ] && break; sleep 5
done
[ -n "$IP" ] || die "the shop has no external IP yet"
echo "Shop: http://$IP" | tee "$OUT/shop_url.txt"
curl -s -o /dev/null -w "shop search page: HTTP %{http_code}\n" "http://$IP/search?q=sunglases" | tee -a "$OUT/shop_url.txt"

say "4b/7 Dashboard in Cloud Monitoring"
if ! gcloud monitoring dashboards list --format='value(displayName)' 2>/dev/null | grep -q 'Intelligent Product Search'; then
  gcloud monitoring dashboards create --config-from-file=monitoring/dashboard.json >/dev/null && echo "created" || echo "could not create the dashboard (not fatal)"
else
  echo "already exists"
fi

kubectl port-forward svc/catalog-facade 8080:8080 >/dev/null 2>&1 &
PF=$!; trap 'kill $PF 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do curl -sf http://127.0.0.1:8080/healthz >/dev/null && break; sleep 1; done
export CONSOLE=http://127.0.0.1:8080 SHOP="http://$IP"

say "5/7 Canary demo, part 1: step 10% with no fault (expected: PROMOTE to 25%)"
bash scripts/inject_fault.sh off >/dev/null
if [ "${DEMO_MODEL:-}" = "offline" ]; then bash scripts/model.sh offline; else bash scripts/model.sh gemini; fi
bash scripts/model.sh status | tee "$OUT/model.txt"
bash scripts/canary.sh set 0
STEPS="10" bash scripts/canary_run.sh; echo "exit code: $?" | tee "$OUT/step10_exit.txt"

say "5/7 Canary demo, part 2: half of v2's searches fail, step 25% (expected: ROLLBACK to 0%)"
bash scripts/inject_fault.sh errors 0.5
STEPS="25" bash scripts/canary_run.sh; echo "exit code: $?" | tee "$OUT/step25_exit.txt"
bash scripts/inject_fault.sh off
bash scripts/canary.sh status | tee "$OUT/canary_final.txt"
[ "${DEMO_MODEL:-}" = "offline" ] && bash scripts/model.sh gemini

say "6/7 Cost report"
python3 scripts/cost_report.py --url "$CONSOLE" --hours 1 | tee "$OUT/cost_report.txt"
curl -s "$CONSOLE/stats" > "$OUT/facade_stats.json"

say "7/7 Evidence bundle"
cp canary/results/step-*.json "$OUT/" 2>/dev/null
kubectl get pods,svc -o wide > "$OUT/cluster.txt" 2>&1
kubectl logs deployment/productcatalog-v2 --tail=200 > "$OUT/v2_logs.txt" 2>&1
kubectl logs deployment/catalog-facade --tail=200 > "$OUT/facade_logs.txt" 2>&1
grep -A5 'Values for GitHub' "$OUT/setup.txt" > "$OUT/github_values.txt" 2>/dev/null
tar -czf ~/"$OUT_DIR".tgz -C "$ROOT" "$OUT_DIR"
echo "Saved ~/$OUT_DIR.tgz"

if [ -z "${KEEP_RUNNING:-}" ]; then
  echo "Scaling every deployment to 0 to stop pod charges (KEEP_RUNNING=1 to skip; bash scripts/scale.sh up to restart)."
  kubectl scale deployment --all --replicas=0 >/dev/null
fi
say "Done: $(date). Download ~/$OUT_DIR.tgz and send it to Claude."
