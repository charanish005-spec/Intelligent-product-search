#!/usr/bin/env python3
"""Cost per request and total cost of v1 and v2 (project requirement 5).

- Model cost: measured. v2 counts the input/output tokens of every Gemini call
  and prices them; the facade adds them up per version (also stored per request
  in Firestore, collection agent_traces).
- Compute cost: estimated from each version's pod resource requests and the
  GKE Autopilot list price. The billed amounts per version come from Cloud
  Billing with GKE cost allocation on (filter by label version=v1 / v2 / facade).

  kubectl port-forward svc/catalog-facade 8080:8080 &
  python3 scripts/cost_report.py --hours 24
"""
from __future__ import annotations

import argparse

import httpx

# GKE Autopilot general-purpose pods, us-central1, USD (list price; check the pricing page).
VCPU_HOUR = 0.0445
GIB_HOUR = 0.0049225
# Pod resource requests from k8s/ (Autopilot bills what is requested).
PODS = {
    "v1 (productcatalogservice)": (0.1, 64 / 1024),
    "v2 (productcatalog-v2)": (0.25, 0.5),
    "facade (catalog-facade)": (0.25, 0.25),
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--hours", type=float, default=24, help="hours of running time to price the pods for")
    a = ap.parse_args()

    stats = httpx.get(f"{a.url}/stats", timeout=20).json()
    totals = stats["totals"]
    print("Model usage (measured, since the facade started)")
    print(f"{'':<6}{'requests':>10}{'searches':>10}{'input tok':>12}{'output tok':>12}{'model USD':>12}{'USD/search':>12}")
    for v in ("v1", "v2"):
        t = totals[v]
        per = t["model_cost_per_search_usd"]
        print(f"{v:<6}{t['requests']:>10}{t['searches']:>10}{t['input_tokens']:>12}{t['output_tokens']:>12}"
              f"{t['model_cost_usd']:>12.5f}{(per if per is not None else 0):>12.6f}")

    print(f"\nCompute (estimated, {a.hours:g} h of running pods at Autopilot list price)")
    for name, (cpu, gib) in PODS.items():
        hourly = cpu * VCPU_HOUR + gib * GIB_HOUR
        print(f"  {name:<30} ${hourly:.4f}/h   ${hourly * a.hours:.2f}")
    print("\nBilled cost per version: Cloud Billing > Reports, group by label 'version' (GKE cost allocation).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
