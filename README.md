# Intelligent Product Search for Online Boutiques

Project Option B. Shoppers type the way they talk — occasions, budgets, typos — and get back only
products the store really sells.

- **v1** is the keyword search already inside Google's Online Boutique (`productcatalogservice`).
- **v2** is an AI agent: Gemini 3.7 Flash on Vertex AI interprets the query, calls catalog tools,
  picks the best matches, and every result is checked against the catalog.
- **search-api** is the one stable endpoint. It sends a set share of searches to v2 (the canary),
  falls back to v1 if v2 fails, and records the five canary metrics.

Everything runs on a GKE Autopilot cluster in `us-central1`.

```
Shopper ─▶ search-api ─┬─▶ v1: productcatalogservice.SearchProducts (keyword)
                       └─▶ v2: search-agent ─▶ Gemini (Vertex AI)
                                      └─────▶ productcatalogservice (tools)
```

## What's in the repo

| Path | What it is |
| --- | --- |
| `services/search_agent/` | v2 agent: prompt, tool loop, catalog tools, grounding check (`agent.py`, `tools.py`, `llm.py`) |
| `services/search_api/` | Search endpoint, canary split, `/stats`, `/metrics`, demo page at `/` |
| `ipsearch/` | Shared catalog client (gRPC) and text helpers |
| `k8s/` | Kustomize: Online Boutique v0.10.7 + our services, catalog and pictures as ConfigMaps |
| `k8s/catalog/products.json` | 51 products: Online Boutique's 9 + 42 boutique items |
| `eval/queries.json` | 30 test queries with expected products (10 with typos, 2 deliberately unclear) |
| `canary/criteria.yaml` | The canary table from the progress report: thresholds and actions |
| `scripts/` | Setup, deploy, canary control, traffic, cost control, local run |
| `monitoring/dashboard.json` | Cloud Monitoring dashboard for the canary metrics |
| `.github/workflows/` | `ci.yml` (tests + test-set run on every push), `deploy.yml` (build, push, roll out) |

## Run it on your laptop (no cloud needed)

1. **Install dependencies.** Python 3.12+:
   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements-dev.txt
   bash scripts/gen_proto.sh
   ```
2. **Run the tests.** `python -m pytest -q` (16 tests).
3. **Start the stack with the offline test model.**
   ```bash
   MODEL_PROVIDER=fake ./scripts/run_local.sh
   ```
   This starts a local copy of the catalog service, the agent and search-api. Open <http://localhost:8080>.
   The `fake` model is a rule-based stand-in so tests and CI can run without cloud access; it is not
   the AI component and its relevance score means nothing.
4. **Use real Gemini locally (optional).** Run `gcloud auth application-default login`, set
   `GOOGLE_CLOUD_PROJECT=<your project>`, then `./scripts/run_local.sh` without `MODEL_PROVIDER`.
5. **Compare v1 and v2.** In a second terminal: `python eval/run_eval.py --version both`.

## Deploy from Google Cloud Shell (easiest)

Cloud Shell is a free terminal in the browser with `gcloud`, `kubectl` and `git` already installed and signed in.

1. Open <https://shell.cloud.google.com>, pick your project, and authorize Cloud Shell.
2. Upload `intelligent-product-search.zip` (⋮ menu → **Upload**), then:
   ```bash
   unzip -q intelligent-product-search.zip && cd intelligent-product-search
   ./scripts/setup_gcp.sh      # ~10-15 min: cluster, registry, AI permission, $100 budget alerts
   ./scripts/deploy.sh         # ~10 min: builds images with Cloud Build, deploys everything
   ./scripts/canary.sh set 10  # start the canary: 10% of searches to v2
   ```
3. Try it: `kubectl port-forward svc/search-api 8080:8080`, then **Web Preview → Preview on port 8080**.
4. Score v1 vs v2 with real Gemini (second Cloud Shell tab, port-forward still running):
   `pip install --user -q httpx pyyaml && python3 eval/run_eval.py --version both`
5. Stop paying when you're done for the day: `./scripts/scale.sh down` (and `up` to resume).

## Deploy to Google Cloud (from your own computer)

You need `gcloud`, `kubectl` (`gcloud components install kubectl gke-gcloud-auth-plugin`), a project
with billing on (the $300 free trial works), and this code in a GitHub repository.

1. **One-time setup.** Creates the Autopilot cluster, Artifact Registry, the Vertex AI permission for
   the agent, the GitHub deploy identity, and the $100 budget with alerts at 50/75/90/100% and 100% forecast.
   ```bash
   export PROJECT_ID=your-project-id
   export BILLING_ACCOUNT=$(gcloud billing accounts list --format='value(name)' --limit=1)
   export GITHUB_REPO=your-user/your-repo
   export TEAM_EMAILS="you@example.com,teammate@example.com"
   ./scripts/setup_gcp.sh
   ```
   The cluster takes about 10 minutes. The script ends by printing four values.
2. **Add the GitHub secrets.** In GitHub → Settings → Secrets and variables → Actions, add the four
   values the script printed: `GCP_PROJECT_ID`, `GCP_REGION`, `WIF_PROVIDER`, `WIF_SERVICE_ACCOUNT`.
3. **First deploy.** `./scripts/deploy.sh` builds both images with Cloud Build and applies `k8s/`.
   After this, every push to `main` that passes CI deploys automatically.
4. **Open the shop and the search page.**
   ```bash
   kubectl get svc frontend-external        # EXTERNAL-IP = the boutique
   kubectl port-forward svc/search-api 8080:8080
   ```
   Then open <http://localhost:8080>. To show product pictures on the search page:
   `kubectl set env deployment/search-api FRONTEND_URL=http://<EXTERNAL-IP>`.
5. **Add the dashboard.**
   `gcloud monitoring dashboards create --config-from-file=monitoring/dashboard.json`
6. **Measure real relevance.** With the port-forward open:
   `python eval/run_eval.py --version both --out eval/last_both.json`. These are the numbers to report.

## Run the canary

Stages are 10% → 25% → 50% → 100%. Each stage needs at least 200 v2 searches, and all five metrics
must pass before promotion (see `canary/criteria.yaml`).

1. `./scripts/canary.sh set 10` — start the canary. search-api picks it up within about a minute.
2. `python scripts/traffic.py --searches 2500` — simulated shoppers (each sticks to one version).
3. `python scripts/canary_check.py` — prints the v1 vs v2 table and PROMOTE, HOLD or ROLLBACK.
   Add `--apply` to carry out the decision.
4. Repeat until 100%. `./scripts/canary.sh rollback` sends everything back to v1 at any time.

**Rollback demo.** Scale the agent down while traffic runs (`kubectl scale deployment/search-agent
--replicas=0`). v2 searches fall back to v1, the error rate goes over 2%, and `canary_check.py --apply`
rolls back. Scale it back up afterwards.

## Keep costs down

- `./scripts/scale.sh down` when nobody is working (Autopilot bills only for running pods);
  `./scripts/scale.sh up` to resume.
- The GKE management fee for one Autopilot cluster is covered by the free tier.
- Carts use the in-cluster Redis during development. For the final demo, `./scripts/use_memorystore.sh`
  moves them to Memorystore (about $36/month if left on); `--undo` switches back and deletes it.
- One v2 search costs about $0.004 at Gemini 3.7 Flash prices of $0.75 / $3.75 per million input /
  output tokens; the estimate is in every v2 response as `cost_usd`.

## How v2 stays honest

- The model can only finish by calling `submit_results`; on its last allowed step it is forced to.
- `validate()` in `tools.py` keeps an id only if it exists in the catalog **and** a tool returned it
  during this search, and drops anything over the shopper's budget.
- search-api checks every result against the catalog again, removes unknown ids, and counts them in
  `search_invalid_results_total`. Any invalid result in a canary stage means rollback.

Online Boutique's manifests (`k8s/boutique/`) and `protos/demo.proto` are © Google LLC under the
Apache License 2.0.
