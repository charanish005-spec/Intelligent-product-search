#!/usr/bin/env python3
"""Apply the same shopper load for a fixed time (one canary step).

Simulated shoppers use the real shop: each has its own session cookie, browses
the home and product pages, and types searches into the search box. Every
search goes frontend -> productcatalogservice (the facade) -> v1 or v2, and the
session keeps a shopper on one version.

  python3 scripts/traffic.py --url http://SHOP_IP                     # 120 s at 3 actions/s
  python3 scripts/traffic.py --url http://SHOP_IP --duration 60 --rate 2
  python3 scripts/traffic.py --console http://127.0.0.1:8080          # without the shop (local stack)
"""
from __future__ import annotations

import argparse
import collections
import json
import pathlib
import random
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXTRA = [
    "dress for a summer party", "black boots", "something warm", "bag for work", "earrings", "linen",
    "outfit for a date night", "comfortable shoes", "blue scarf", "winter hat", "swim", "gift under $40",
]


def main() -> int:
    load = yaml.safe_load((ROOT / "canary" / "criteria.yaml").read_text())["load"]
    ap = argparse.ArgumentParser()
    target = ap.add_mutually_exclusive_group(required=True)
    target.add_argument("--url", help="the shop, e.g. http://34.1.2.3")
    target.add_argument("--console", help="facade operator console instead of the shop")
    ap.add_argument("--duration", type=float, default=load["duration_s"])
    ap.add_argument("--rate", type=float, default=load["rate_per_s"], help="actions per second")
    ap.add_argument("--search-share", type=float, default=load["search_share"])
    ap.add_argument("--shoppers", type=int, default=200)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()

    rng = random.Random(a.seed)
    queries = [q["query"] for q in json.loads((ROOT / "eval" / "queries.json").read_text())["queries"]] + EXTRA
    ids = [p["id"] for p in json.loads((ROOT / "k8s" / "catalog" / "products.json").read_text())["products"]]
    base = a.url or a.console
    shoppers = [httpx.Client(base_url=base, timeout=20, follow_redirects=True) for _ in range(a.shoppers)]
    user_ids = [str(uuid.uuid4()) for _ in shoppers]
    counts = collections.Counter()
    lock = threading.Lock()

    def act(i: int):
        c = shoppers[i % len(shoppers)]
        searching = rng.random() < a.search_share
        try:
            if a.console:
                r = c.get("/search", params={"q": rng.choice(queries)}, headers={"X-User-Id": user_ids[i % len(shoppers)]})
            elif searching:
                r = c.get("/search", params={"q": rng.choice(queries)})
            elif rng.random() < 0.5:
                r = c.get("/")
            else:
                r = c.get(f"/product/{rng.choice(ids)}")
            key = ("search " if searching or a.console else "browse ") + ("ok" if r.status_code < 400 else f"HTTP {r.status_code}")
        except httpx.HTTPError as exc:
            key = f"{'search' if searching else 'browse'} {type(exc).__name__}"
        with lock:
            counts[key] += 1

    total = int(a.duration * a.rate)
    print(f"Sending {total} actions over {a.duration:g} s ({a.rate:g}/s, {a.search_share:.0%} searches) to {base}")
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=16) as pool:
        for i in range(total):
            delay = start + i / a.rate - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            pool.submit(act, i)
    print("done:", dict(sorted(counts.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
