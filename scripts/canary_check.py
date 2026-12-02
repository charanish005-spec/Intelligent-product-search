#!/usr/bin/env python3
"""Evaluate one canary step against canary/criteria.yaml and decide:
PROMOTE (every criterion passes), HOLD (not enough evidence or a soft breach)
or ROLLBACK (any rollback threshold crossed).

Live numbers come from the facade's /stats (SearchProducts, this step's window);
relevance comes from running the 30-query test set against both versions.

  kubectl port-forward svc/catalog-facade 8080:8080 &
  python3 scripts/canary_check.py                       # report only
  python3 scripts/canary_check.py --apply               # also runs canary.sh promote / rollback
  python3 scripts/canary_check.py --apply-file .local/v2_percent   # local stack
  python3 scripts/canary_check.py --out step-10.json    # save the evidence for the report
Exit code: 0 promote/hold, 2 rollback.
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

FORMAT = {
    "availability": ("Availability (error rate)", lambda v: f"{v:.1%}"),
    "latency": ("Latency (p95)", lambda v: f"{v:.2f} s"),
    "correctness": ("Correctness (consistent)", lambda v: f"{v:.0%}"),
    "relevance": ("Relevance (hit@5)", lambda v: f"{v:.0%}"),
    "cost": ("Cost per search", lambda v: f"${v:.5f}"),
}


def check(rule: str | None, v1, v2) -> bool:
    if not rule or v2 is None:
        return False
    env = {"v1": v1 if v1 is not None else 0.0, "v2": v2}
    return bool(eval(rule, {"__builtins__": {}}, env))  # noqa: S307  (rules come from our own criteria.yaml)


def decide(stats: dict, relevance: dict, criteria: dict) -> tuple[str, list[dict]]:
    search = stats["methods"]["SearchProducts"]
    rows, verdicts = [], []
    for key, rule in criteria["metrics"].items():
        if rule["value"] == "hit_at_5":
            v1, v2 = relevance["v1"], relevance["v2"]
        else:
            v1, v2 = search["v1"][rule["value"]], search["v2"][rule["value"]]
        if v2 is None:
            verdict = "HOLD"
        elif check(rule.get("rollback_if"), v1, v2):
            verdict = "ROLLBACK"
        elif check(rule.get("promote_if"), v1, v2):
            verdict = "PASS"
        else:
            verdict = "HOLD"
        verdicts.append(verdict)
        rows.append({"metric": key, "v1": v1, "v2": v2, "verdict": verdict,
                     "threshold": rule["promote_if"], "action": rule["action"]})
    n = search["v2"]["requests"]
    if "ROLLBACK" in verdicts:
        return "ROLLBACK", rows
    if n < criteria["min_v2_searches"]:
        return f"HOLD (only {n} v2 searches; need {criteria['min_v2_searches']})", rows
    return ("PROMOTE" if all(v == "PASS" for v in verdicts) else "HOLD"), rows


def fmt(key, v):
    return "–" if v is None else FORMAT[key][1](v)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080", help="facade operator console")
    ap.add_argument("--criteria", default=str(ROOT / "canary" / "criteria.yaml"))
    ap.add_argument("--apply", action="store_true", help="run scripts/canary.sh promote|rollback")
    ap.add_argument("--apply-file", help="local stack: write the new percent to this file instead")
    ap.add_argument("--out", help="save stats, relevance, rows and decision as JSON")
    a = ap.parse_args(argv)

    criteria = yaml.safe_load(pathlib.Path(a.criteria).read_text())
    queries = json.loads((ROOT / "eval" / "queries.json").read_text())["queries"]
    with httpx.Client(base_url=a.url, timeout=60) as c:
        stats = c.get("/stats").json()
        relevance = {v: evaluate(c, v, queries)["hit_at_5"] for v in ("v1", "v2")}

    decision, rows = decide(stats, relevance, criteria)
    pct = stats.get("canary_percent", 0)
    s = stats["methods"]["SearchProducts"]
    print(f"\nCanary step {pct:g}% · SearchProducts in window: v2 {s['v2']['requests']}, v1 {s['v1']['requests']}\n")
    print(f"{'Metric':<28}{'v1':>12}{'v2':>12}   Verdict")
    for r in rows:
        print(f"{FORMAT[r['metric']][0]:<28}{fmt(r['metric'], r['v1']):>12}{fmt(r['metric'], r['v2']):>12}   {r['verdict']}")
    print(f"\nDecision: {decision}")

    if a.out:
        pathlib.Path(a.out).write_text(json.dumps(
            {"canary_percent": pct, "decision": decision, "rows": rows, "relevance": relevance, "stats": stats},
            indent=2, default=str))

    if decision.startswith(("PROMOTE", "ROLLBACK")) and (a.apply or a.apply_file):
        action = "promote" if decision == "PROMOTE" else "rollback"
        if a.apply_file:
            stages = [0] + criteria["stages"]
            new = next((x for x in stages if x > pct), 100) if action == "promote" else 0
            pathlib.Path(a.apply_file).write_text(f"{new}\n")
            print(f"Applied: v2 share {pct:g}% -> {new}%")
        else:
            subprocess.run(["bash", str(ROOT / "scripts" / "canary.sh"), action], check=True)
    return 2 if decision.startswith("ROLLBACK") else 0


if __name__ == "__main__":
    sys.exit(main())
