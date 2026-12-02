#!/usr/bin/env bash
# How often does Gemini refuse or fail on this project? Sends N small requests
# per location and counts the HTTP status codes. On our free-trial project the
# `global` endpoint refused about 1 in 4 requests with 403 ("requires an eligible
# paid billing account"), which fails the canary's availability criterion.
#
#   ./scripts/check_gemini.sh                       # 20 requests each to global and us-central1
#   N=40 LOCATIONS="global us-east4" MODEL=gemini-3.1-flash-lite ./scripts/check_gemini.sh
# Then use the best location:  kubectl set env deployment/productcatalog-v2 GOOGLE_CLOUD_LOCATION=<location>
set -euo pipefail
P="$(gcloud config get-value project 2>/dev/null)"
T="$(gcloud auth print-access-token)"
MODEL="${MODEL:-gemini-3.1-flash-lite}"
N="${N:-20}"
for loc in ${LOCATIONS:-global us-central1}; do
  host="aiplatform.googleapis.com"; [ "$loc" != "global" ] && host="${loc}-aiplatform.googleapis.com"
  codes=()
  for _ in $(seq 1 "$N"); do
    codes+=("$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
      "https://${host}/v1/projects/${P}/locations/${loc}/publishers/google/models/${MODEL}:generateContent" \
      -d '{"contents":[{"role":"user","parts":[{"text":"Say OK"}]}]}')")
  done
  printf '%-14s %s\n' "$loc" "$(printf '%s\n' "${codes[@]}" | sort | uniq -c | tr -s ' ' | tr '\n' ' ')"
done
