# Architecture and data model

## Service

Intelligent Product Search adds natural-language product search to Google's Online Boutique
(Option B). A shopper types what they want the way they would say it, with occasions, budgets
and typos ("red dres for beach weding under $80"), and gets back only products the store sells.

The migrated component is **ProductCatalogService** (`hipstershop.ProductCatalogService` in
`protos/demo.proto`). Its `SearchProducts` operation is rebuilt as an AI agent.

| Version | What it is | How SearchProducts decides |
| --- | --- | --- |
| v1 | Online Boutique's `productcatalogservice` (Go), unchanged | Case-insensitive substring match of the whole query against name and description |
| v2 | `productcatalog-v2` (Python), same gRPC interface | Gemini 3.1 Flash-Lite interprets the query, calls the catalog tools, picks products; a grounding check keeps only real ones |

## Components

```
Shopper ─▶ frontend (Online Boutique + search box) ─┐
recommendationservice, checkoutservice ─────────────┤  gRPC hipstershop.ProductCatalogService
                                                    ▼
                         Service productcatalogservice:3550
                                                    ▼
                         catalog-facade  (strangler facade, canary split, checks, metrics)
                          ├─▶ productcatalogservice-v1:3550  (v1, Online Boutique)
                          └─▶ productcatalog-v2:3550         (v2, AI agent)
                                 ├─▶ Vertex AI: Gemini 3.1 Flash-Lite (function calling)
                                 ├─▶ v1 (ListProducts for the catalog tools; List/Get delegated)
                                 └─▶ Firestore: agent_traces (agent context, tokens, cost)
```

- **Strangler facade** (`services/catalog_facade`). The `productcatalogservice` Service now selects the
  facade's pods, so every caller keeps its address and API. Per request the facade picks v1 or v2 from the
  canary share (ConfigMap `search-canary`), keeping a shopper on one version via the `x-session-id`
  metadata the frontend sends. It checks every v2 response against v1's catalog, falls back to v1 when v2
  fails, and exports the canary metrics. Responses never say which version served them.
- **v2 agent** (`services/catalog_v2`). `SearchProducts`: Gemini gets the query and three tools
  (`search_catalog`, `get_product`, `submit_results`), makes exactly two calls (search once, then answer), and
  `validate()` keeps an id only if it exists in the catalog and a tool returned it in this request, within budget.
  `ListProducts`/`GetProduct` are delegated to v1: only the migrated operation changes.
- **Frontend** (`services/frontend`, Online Boutique v0.10.7 plus `search.go` and `templates/search.html`).
  Adds a search box that calls `SearchProducts` over gRPC.

## Cloud platform features used

| Feature | Use |
| --- | --- |
| GKE Autopilot | Runs all services; billed per pod request; scaled to zero between sessions |
| Vertex AI (Gemini 3.1 Flash-Lite) | v2's model, function calling, called with Workload Identity |
| Firestore (Native mode) | NoSQL agent-context store |
| Workload Identity / Workload Identity Federation | No keys: pods and GitHub Actions get short-lived Google credentials |
| Cloud Build + Artifact Registry | Image builds and storage |
| Managed Service for Prometheus + Cloud Monitoring | Canary metrics and dashboard |
| Cloud Billing budgets + GKE cost allocation | Budget alerts; cost per version by pod label |

## Data model

### Existing Online Boutique data (unchanged)

| Entity | Fields | Stored in |
| --- | --- | --- |
| `Product` | `id`, `name`, `description`, `picture`, `price_usd` (Money), `categories[]` | `products.json` read by productcatalogservice |
| `Money` | `currency_code`, `units`, `nanos` | inside Product, Cart, Order |
| `CartItem` | `product_id`, `quantity`, keyed by `user_id` (session) | Redis (`redis-cart`) via cartservice |
| `OrderResult` | `order_id`, `shipping_tracking_id`, `shipping_cost`, `shipping_address`, `items[]` | not stored (returned by checkoutservice) |

### What we added

| Data | Shape | Stored in | Access |
| --- | --- | --- | --- |
| Expanded catalog | 51 `Product` records (Online Boutique's 9 + 42 boutique items) | ConfigMap `catalog-products`, mounted as v1's `products.json` | v1 reads at start; v2 and the facade read it through v1's gRPC API |
| Product pictures | 42 SVG files | ConfigMap `product-images`, served by the frontend | HTTP `/static/img/products-extra/` |
| Canary share | `v2_percent` (0–100) | ConfigMap `search-canary` | Written by `scripts/canary.sh`; read by the facade every 5 s |
| **Agent context** | one document per v2 search, below | **Firestore** collection `agent_traces` | Written by v2 (async, best effort); read for audits and the cost report |

`agent_traces` document:

| Field | Type | Meaning |
| --- | --- | --- |
| `ts` | timestamp | when the search ran |
| `query` | string | what the shopper typed |
| `understood_as` | string | the agent's reading, e.g. "dress · red · summer wedding · max $80" |
| `tool_calls[]` | array of {`tool`, `args`} | the catalog tools the model called and their arguments |
| `product_ids[]` | array of string | products returned, best first |
| `dropped_ids[]` | array of string | ids the model proposed that failed the grounding check |
| `model`, `thinking_level` | string | model configuration used |
| `model_calls`, `input_tokens`, `output_tokens` | integer | model usage for this request |
| `cost_usd` | number | tokens × price list |
| `latency_s` | number | agent time |
| `error` | string or null | why the agent did not answer |

### API contract

Both versions and the facade implement `hipstershop.ProductCatalogService` from `protos/demo.proto`
(`ListProducts`, `GetProduct`, `SearchProducts`). Two optional request metadata keys are read by the
facade and ignored by v1/v2: `x-session-id` (sticky routing) and, for operators only, `x-force-version`
and `x-eval`. v2 returns usage in gRPC trailing metadata (`x-model-cost-usd`, `x-model-input-tokens`,
`x-model-output-tokens`, `x-understood-as`), which the facade consumes and does not pass on.
