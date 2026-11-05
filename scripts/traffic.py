#!/usr/bin/env python3
"""Send shopper-like search traffic to search-api so the canary has numbers.
Each simulated shopper has a user id, so the split is sticky per shopper.

  python scripts/traffic.py --url http://localhost:8080 --searches 300
"""
from __future__ import annotations

import argparse
import collections
import json
import pathlib
import random
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXTRA = [
    "dress for a summer party", "black boots", "something warm", "bag for work", "earrings", "linen",
    "outfit for a date night", "comfortable shoes", "blue scarf", "winter hat", "swim", "gift under $40",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--searches", type=int, default=300)
    ap.add_argument("--shoppers", type=int, default=60)
    ap.add_argument("--concurrency", type=int, default=4)
    a = ap.parse_args()

    queries = [q["query"] for q in json.loads((ROOT / "eval" / "queries.json").read_text())["queries"]] + EXTRA
    shoppers = [str(uuid.uuid4()) for _ in range(a.shoppers)]
    served = collections.Counter()

    def one(_):
        with httpx.Client(base_url=a.url, timeout=30) as c:
            r = c.get("/search", params={"q": random.choice(queries)}, headers={"X-User-Id": random.choice(shoppers)})
            return r.json().get("version", "error") if r.status_code == 200 else f"http {r.status_code}"

    with ThreadPoolExecutor(a.concurrency) as pool:
        for v in pool.map(one, range(a.searches)):
            served[v] += 1
    print("searches sent:", dict(served))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
