#!/usr/bin/env python3
"""Relevance evaluation on the 30-query test set.

hit@5 = share of queries where at least one expected product is in the top 5
(for 'unclear' queries, a hit means returning no products).

Usage:
  python eval/run_eval.py --url http://localhost:8080 --version both
  python eval/run_eval.py --url http://localhost:8080 --version v2 --out eval/last_v2.json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

import httpx

HERE = pathlib.Path(__file__).resolve().parent


def score(results: list[dict], q: dict, k: int = 5) -> bool:
    ids = [r["id"] for r in results[:k]]
    if q["expect_empty"]:
        return not ids
    return any(i in q["relevant_ids"] for i in ids)


def evaluate(client: httpx.Client, version: str, queries: list[dict]) -> dict:
    rows = []
    for q in queries:
        r = client.get("/search", params={"q": q["query"], "version": version, "limit": 10},
                       headers={"X-Eval": "1"})
        r.raise_for_status()
        body = r.json()
        rows.append({
            "id": q["id"], "query": q["query"], "has_typo": q["has_typo"], "hit": score(body["results"], q),
            "served_by": body["served_by"], "top": [x["name"] for x in body["results"][:5]],
            "latency_s": body["latency_s"],
        })
    n = len(rows)
    typo = [r for r in rows if r["has_typo"]]
    return {
        "version": version,
        "hit_at_5": round(sum(r["hit"] for r in rows) / n, 3),
        "hit_at_5_typos": round(sum(r["hit"] for r in typo) / len(typo), 3) if typo else None,
        "fallbacks": sum(r["served_by"] != version for r in rows),
        "rows": rows,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--version", choices=["v1", "v2", "both"], default="both")
    ap.add_argument("--queries", default=str(HERE / "queries.json"))
    ap.add_argument("--out")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    queries = json.loads(pathlib.Path(a.queries).read_text())["queries"]
    versions = ["v1", "v2"] if a.version == "both" else [a.version]
    with httpx.Client(base_url=a.url, timeout=30) as client:
        reports = {v: evaluate(client, v, queries) for v in versions}

    if not a.quiet:
        for v, rep in reports.items():
            print(f"\n{v}: hit@5 = {rep['hit_at_5']:.0%}   typos only = {rep['hit_at_5_typos']:.0%}"
                  f"   fallbacks = {rep['fallbacks']}")
            for row in rep["rows"]:
                mark = "hit " if row["hit"] else "MISS"
                print(f"  {mark} {row['id']} {row['query'][:42]:<42} -> {', '.join(row['top'][:3]) or '(none)'}")
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps(reports, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
