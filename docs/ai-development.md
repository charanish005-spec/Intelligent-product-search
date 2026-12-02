# AI-augmented development ("vibe coding") record

The project description asks for AI-assisted development to be documented with reproducible, traceable
artifacts. This file records which AI tools were used, for what, with which prompts, and how the output
was checked.

## Tools and configuration

| Use | Tool / model | Vendor | Configuration |
| --- | --- | --- | --- |
| Writing code, scripts, manifests, docs and slides | Claude (model: Claude Opus 5.5), in the Claude app (claude.ai) with a code-execution workspace | Anthropic | Default settings; the workspace ran Python 3.13, Go 1.24 (formatting only), kustomize 5.7 |
| Runtime model of v2 (part of the product) | Gemini 3.1 Flash-Lite (`gemini-3.1-flash-lite`) via Vertex AI, `global` endpoint | Google Cloud | `thinking_level=MINIMAL`, function calling mode `ANY`, at most 3 calls per search, retries on 429/5xx only; prices $0.25 / $1.50 per million input / output tokens |
| Earlier runtime model (replaced) | Gemini 3.7 Flash (`gemini-3.7-flash`) | Google Cloud | `thinking_level=LOW`; dropped because a call took about 4 s on our project |

v2's prompt is in `services/catalog_v2/agent.py` (`SYSTEM_PROMPT`) and its tool definitions in
`services/catalog_v2/tools.py` (`DECLARATIONS`); both are versioned with the code.

## Prompts and what they produced

Prompts are given as typed (lightly trimmed). Git history (`git log`) holds the resulting changes.

| Date | Prompt to Claude | Result |
| --- | --- | --- |
| 2026-11-05 | "here is our project and i want a progress report" (with the proposal deck and the D3.1 list) | D3.1 progress-report deck |
| 2026-11-05 | "start working on this project" | First version: v2 agent, search API with canary split, catalog (51 products), 30-query test set, Kubernetes manifests, CI/CD, setup scripts, tests |
| 2026-11-19 | "get it running" | Cloud Shell deployment run together; fixes for Dockerfile dependencies, budget currency (CAD), Cloud Build permissions |
| 2026-11-19 | (speed and errors found while testing) | One catalog search per query, then answer; switch to Gemini 3.1 Flash-Lite after measuring each model's latency on the project |
| 2026-11-19 | "i wanna run a demo to show it to the professor" | Demo cheat sheet |
| 2026-12-02 | "complete the whole project now" + the project description PDF | Rework to the Option B rules: v2 as ProductCatalogService with the same gRPC API, strangler facade, shop search box, Firestore agent context, cost labels, 4-column criteria, fixed-load canary runner, fault injection, dashboard, docs, final deck and report |

## How AI output was checked

- **Tests:** 17 automated tests (`tests/`), including gRPC end-to-end tests that start v1, v2 and the
  facade: same interface, routing by share, fallback, inconsistent answers, operator endpoints. They run in
  CI on every push.
- **Local runs:** the stack with the offline test model: a canary step that promotes, and an injected fault
  that rolls back.
- **Cloud runs:** deployed and exercised on GKE by the team from Cloud Shell; measured results are in
  `docs/canary.md` and the report.
- **Limits noted:** the Go frontend change could not be compiled in the AI workspace (no access to the Go
  module proxy); it is compiled by Cloud Build and by CI.

## Secrets

No keys are stored anywhere. Pods use Workload Identity; GitHub Actions uses Workload Identity Federation.
