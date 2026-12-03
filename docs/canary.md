# Canary release

## Criteria (defined before the canary starts)

Measured by the strangler facade on the migrated operation, `SearchProducts`, comparing v2 with v1
under the same load. Source of truth: `canary/criteria.yaml`.

| Metric | How it is measured | Threshold to promote | Action when violated |
| --- | --- | --- | --- |
| Availability | v2 error rate in the step: non-OK gRPC status or timeout (8 s), counted at the facade | ≤ 1% and ≤ v1 + 0.5 pt | Over 2%: route all traffic back to v1 |
| Latency | p95 of v2 response time at the facade in the step | ≤ 2.5 s | Over 2.5 s: hold at this step; over 6 s: roll back |
| Correctness and data consistency | Share of v2 responses whose every product exists in v1's catalog with the same name and price | 100% | Any inconsistent product: roll back |
| Relevance | hit@5 on the 30-query test set (10 with typos), v2 vs v1, at each step | ≥ 80% and ≥ v1 + 15 pt | Below v1: roll back; below 80%: hold |
| Cost | Model cost per v2 search from token counts, vs v1 ($0) and the budget | ≤ $0.005 | Over $0.005: hold; over $0.02: roll back |

A step also needs at least 20 v2 searches; fewer means hold.

## Steps and load

Steps: **10% → 25% → 50% → 100%**. At every step `scripts/traffic.py` applies the same load for the same
time: 5 shopper actions per second for 120 s through the shop (70% searches, 30% browsing), with 200
shoppers each keeping its own session, so each shopper stays on one version. (With 40 shoppers, a 10% step
on Dec 3 sent only 5 searches to v2: too few sessions land in the v2 buckets for a stable split.)

```bash
kubectl port-forward svc/catalog-facade 8080:8080 &      # operator console + stats
./scripts/canary_run.sh                                  # all steps, stops at the first hold or rollback
STEPS="10" ./scripts/canary_run.sh                       # one step
```

Each step's evidence (stats, relevance, verdict per metric, decision) is saved to `canary/results/step-N.json`.

## Demo: one promotion and one rollback

1. `bash scripts/canary.sh set 0` and `bash scripts/inject_fault.sh off` (clean start).
2. **Promotion:** `STEPS="10" ./scripts/canary_run.sh` → all criteria pass → `PROMOTE` → share becomes 25%.
3. **Rollback:** `bash scripts/inject_fault.sh errors 0.5` (half of v2's searches fail), then
   `STEPS="25" ./scripts/canary_run.sh` → availability over 2% → `ROLLBACK` → share 0%. Shoppers keep getting
   results through the v1 fallback during the fault.
4. `bash scripts/inject_fault.sh off`.

The dashboard (`monitoring/dashboard.json`, created with
`gcloud monitoring dashboards create --config-from-file=monitoring/dashboard.json`) shows the split, error
rate, p95, inconsistent responses and cost per search for v1 and v2 during both steps.

## Free-trial caveat

On our free-trial billing account, Vertex AI refused about 1 in 4 Gemini requests with
`403 PERMISSION_DENIED … requires an eligible paid billing account`. Those count as v2 errors, so the
availability criterion fails and the canary rolls back by itself. `scripts/check_gemini.sh` measures the
refusal rate per endpoint location. Promotion needs either a location without refusals or a paid
billing account; the criteria are not relaxed to hide it.

## Results on GKE, Dec 3

| Step | v2 model | Fault | v2 searches | v2 errors | v2 p95 | hit@5 v1 / v2 | Decision |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 10% | Gemini 3.1 Flash-Lite | none | 5 | 40.0% | 1.92 s | 20% / 23% | ROLLBACK |
| 10% | offline test model | none | 38 | 0.0% | 0.02 s | 20% / 100% | PROMOTE → 25% |
| 25% | offline test model | 50% errors | 112 | 50.0% | 0.01 s | 20% / 83% | ROLLBACK → 0% |

v1 had 0% errors and every v2 product matched the catalog in all steps. The Gemini refusal check sent 20
requests per endpoint: `global` refused 17 (all 20 in a second check that day) with 403; `us-central1` does not
serve the model (404). The promotion was therefore shown with the offline test model (`scripts/model.sh offline`),
which exercises the same facade, criteria and canary runner without calling Vertex AI. Evidence:
`canary/results/2026-12-03-gemini/` and `canary/results/2026-12-03-offline/`.
