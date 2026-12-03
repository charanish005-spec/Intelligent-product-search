# Intelligent Product Search for Online Boutiques

COEN 424 / COEN 6313 Programming on Cloud, Fall 2026 · **Option B** (Online Boutique).

Shoppers search the way they talk (occasions, budgets, typos) and get back only products the store sells.
We migrate Online Boutique's **ProductCatalogService** from a microservice (v1) to an AI agent (v2) behind a
**strangler facade**, canary the traffic between them, and monitor the cost.

```
Shopper ─▶ frontend (+ search box) ─▶ productcatalogservice ═▶ catalog-facade ─┬─▶ v1  productcatalogservice (keyword)
                                       (same gRPC API, unchanged address)       └─▶ v2  productcatalog-v2 (AI agent)
                                                                                         ├─▶ Gemini 3.1 Flash-Lite (Vertex AI)
                                                                                         └─▶ Firestore: agent_traces
```

## Requirements → where they are met

| Requirement | Where |
| --- | --- |
| 1. Cloud platform + platform features | GKE Autopilot, Vertex AI, Firestore, Cloud Build, Artifact Registry, Managed Prometheus, Workload Identity ([architecture](docs/architecture.md)) |
| 2. Data model | [docs/architecture.md › Data model](docs/architecture.md#data-model) |
| 3. NoSQL store | Firestore collection `agent_traces`: the v2 agent's context and usage per request |
| 4. v1 microservice + v2 AI agent, same API, strangler canary | `services/catalog_v2` (same `hipstershop.ProductCatalogService`), `services/catalog_facade`, `k8s/` |
| 5. Cost monitoring | Budget with alerts (`scripts/setup_gcp.sh`), pod labels `version: v1/v2/facade` + GKE cost allocation, tokens and cost per request (facade metrics, Firestore), `scripts/cost_report.py` |
| 6. GitHub | This repository; no keys anywhere (Workload Identity) |
| Canary criteria, ≥3 steps, fixed load, dashboard, promote + rollback | [docs/canary.md](docs/canary.md), `canary/criteria.yaml`, `scripts/canary_run.sh`, `scripts/inject_fault.sh`, `monitoring/dashboard.json` |
| Extra feature: Docker + DevOps CI/CD | Dockerfiles, `cloudbuild.yaml`, `.github/workflows/ci.yml` and `deploy.yml` |
| Vibe coding record | [docs/ai-development.md](docs/ai-development.md) |

## Presentation and report

- Slides: [`presentation/D4-presentation.pdf`](presentation/D4-presentation.pdf), speaker notes in [`presentation/speaker-notes.md`](presentation/speaker-notes.md)
- Report (IEEE): [`report/D4-report.pdf`](report/D4-report.pdf), LaTeX source beside it

## Repository

| Path | What it is |
| --- | --- |
| `services/catalog_v2/` | v2: gRPC ProductCatalogService; `agent.py` (loop + prompt), `tools.py` (catalog tools + grounding check), `llm.py` (Gemini + offline test model), `traces.py` (Firestore) |
| `services/catalog_facade/` | Strangler facade: routing, consistency check, fallback, `/stats`, `/metrics`, operator console |
| `services/frontend/` | Online Boutique v0.10.7 frontend + `search.go`, `templates/search.html` |
| `ipsearch/` | Shared gRPC catalog client and text helpers |
| `protos/demo.proto` | Online Boutique's API (unchanged) |
| `k8s/` | Kustomize: Online Boutique v0.10.7 + facade, v2, catalog and pictures |
| `canary/criteria.yaml` | Canary criteria table |
| `eval/` | 30-query relevance test set and runner |
| `scripts/` | Setup, deploy, canary, load, fault injection, cost report, local run |
| `tests/` | 17 tests, incl. gRPC end-to-end through the facade |

## Run locally (no cloud)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt && bash scripts/gen_proto.sh
python -m pytest -q
MODEL_PROVIDER=fake ./scripts/run_local.sh          # console at http://localhost:8080
```

`MODEL_PROVIDER=fake` is a rule-based stand-in for Gemini used by tests and CI; it is not the AI component.

## Deploy (Google Cloud Shell)

```bash
gcloud config set project YOUR_PROJECT_ID
./scripts/setup_gcp.sh     # APIs, Autopilot cluster, registry, Firestore, Workload Identity, cost allocation, budget alerts
./scripts/deploy.sh        # Cloud Build builds 3 images; applies k8s/
gcloud monitoring dashboards create --config-from-file=monitoring/dashboard.json
```

Or all of D4 in one run (setup, deploy, Gemini check, one canary promotion and one rollback, cost
report, evidence in `~/d4-results.tgz`, then scale to zero):

```bash
git clone https://github.com/charanish005-spec/Intelligent-product-search && cd Intelligent-product-search
bash scripts/d4_run.sh
```

The shop's address is printed at the end; its header has the search box. Operator console:
`kubectl port-forward svc/catalog-facade 8080:8080`, then Web Preview on port 8080.

## Canary, demo and cost

- Full canary: `./scripts/canary_run.sh` (see [docs/canary.md](docs/canary.md)).
- Demo: one promotion (`STEPS="10" ./scripts/canary_run.sh`) and one rollback
  (`bash scripts/inject_fault.sh errors 0.5`, then `STEPS="25" ./scripts/canary_run.sh`).
- Relevance: `python3 eval/run_eval.py --url http://127.0.0.1:8080 --version both`.
- Cost: `python3 scripts/cost_report.py`; billed cost per version in Cloud Billing, grouped by label `version`.
- Between sessions: `bash scripts/scale.sh down` (and `up`).

## Licences

Online Boutique (`k8s/boutique/`, `services/frontend/`, `protos/demo.proto`) is © Google LLC, Apache License 2.0;
our changes to the frontend are marked in `search.go`, `templates/search.html`, `main.go`, `handlers.go` and
`templates/header.html`.
