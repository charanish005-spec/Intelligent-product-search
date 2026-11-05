#!/usr/bin/env python3
"""Compare v2 against v1 on the five canary metrics and decide:
PROMOTE (all pass), HOLD (not enough evidence / soft breach) or ROLLBACK.

Live numbers come from search-api's /stats; relevance comes from running the
30-query test set against both versions.

  kubectl port-forward svc/search-api 8080:8080 &
  python scripts/canary_check.py --url http://localhost:8080            # report only
  python scripts/canary_check.py --url http://localhost:8080 --apply    # also runs canary.sh promote/rollback
  python scripts/canary_check.py --url http://localhost:8080 --apply-file .local/v2_percent   # local stack
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys

import httpx
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval"))
from run_eval import evaluate  # noqa: E402

LABELS = {
    "error_rate": ("Error rate", lambda v: f"{v:.2%}"),
    "p95_latency_s": ("p95 response time", lambda v: f"{v:.2f} s"),
    "relevance_hit_at_5": ("Relevance (hit@5)", lambda v: f"{v:.0%}"),
    "invalid_result_rate": ("Valid product results", lambda v: f"{1 - v:.0%} valid"),
    "cost_per_1000_usd": ("Cost per 1,000 searches", lambda v: f"${v:.2f}"),
}


def check(rule: str | None, v1, v2) -> bool:
    if not rule:
        return False
    return bool(eval(rule, {"__builtins__": {}}, {"v1": v1 if v1 is not None else 0.0, "v2": v2}))  # noqa: S307


def decide(stats: dict, relevance: dict, criteria: dict) -> tuple[str, list[dict]]:
    values = {
        "error_rate": (stats["v1"]["error_rate"], stats["v2"]["error_rate"]),
        "p95_latency_s": (stats["v1"]["p95_latency_s"], stats["v2"]["p95_latency_s"]),
        "relevance_hit_at_5": (relevance["v1"], relevance["v2"]),
        "invalid_result_rate": (stats["v1"]["invalid_result_rate"], stats["v2"]["invalid_result_rate"]),
        "cost_per_1000_usd": (stats["v1"]["cost_per_1000_usd"], stats["v2"]["cost_per_1000_usd"]),
    }
    rows, verdicts = [], []
    for key, rule in criteria["metrics"].items():
        v1, v2 = values[key]
        if v2 is None:
            verdict = "HOLD"
        elif check(rule.get("rollback_if"), v1, v2):
            verdict = "ROLLBACK"
        elif check(rule.get("promote_if"), v1, v2):
            verdict = "PASS"
        else:
            verdict = "HOLD"
        verdicts.append(verdict)
        rows.append({"metric": key, "v1": v1, "v2": v2, "verdict": verdict, "promote_if": rule["promote_if"]})

    n = stats["v2"]["searches"]
    if "ROLLBACK" in verdicts:
        return "ROLLBACK", rows
    if n < criteria["min_v2_searches"]:
        return f"HOLD (only {n} v2 searches; need {criteria['min_v2_searches']})", rows
    return ("PROMOTE" if all(v == "PASS" for v in verdicts) else "HOLD"), rows


def fmt(key, v):
    return "–" if v is None else LABELS[key][1](v)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--criteria", default=str(ROOT / "canary" / "criteria.yaml"))
    ap.add_argument("--apply", action="store_true", help="run scripts/canary.sh promote|rollback")
    ap.add_argument("--apply-file", help="local stack: write the new percent to this file instead")
    a = ap.parse_args(argv)

    criteria = yaml.safe_load(pathlib.Path(a.criteria).read_text())
    queries = json.loads((ROOT / "eval" / "queries.json").read_text())["queries"]
    with httpx.Client(base_url=a.url, timeout=60) as c:
        stats = c.get("/stats").json()
        relevance = {v: evaluate(c, v, queries)["hit_at_5"] for v in ("v1", "v2")}

    decision, rows = decide(stats, relevance, criteria)
    pct = stats.get("canary_percent", 0)
    print(f"\nCanary at {pct:g}% · v2 searches in window: {stats['v2']['searches']} · v1: {stats['v1']['searches']}\n")
    print(f"{'Metric':<26}{'v1':>14}{'v2':>14}   Verdict")
    for r in rows:
        print(f"{LABELS[r['metric']][0]:<26}{fmt(r['metric'], r['v1']):>14}{fmt(r['metric'], r['v2']):>14}   {r['verdict']}")
    print(f"\nDecision: {decision}")

    if decision.startswith(("PROMOTE", "ROLLBACK")) and (a.apply or a.apply_file):
        action = "promote" if decision == "PROMOTE" else "rollback"
        if a.apply_file:
            stages = [0] + criteria["stages"]
            new = next((s for s in stages if s > pct), 100) if action == "promote" else 0
            pathlib.Path(a.apply_file).write_text(f"{new}\n")
            print(f"Applied: v2 share {pct:g}% -> {new}%")
        else:
            subprocess.run([str(ROOT / "scripts" / "canary.sh"), action], check=True)
    return 0 if not decision.startswith("ROLLBACK") else 2


if __name__ == "__main__":
    sys.exit(main())
