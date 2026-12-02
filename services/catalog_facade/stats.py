"""Canary measurements: rolling per-version, per-method numbers for the criteria,
cumulative totals for the cost report, and Prometheus metrics for the Cloud
Monitoring dashboard (scraped by Managed Service for Prometheus)."""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass

from prometheus_client import Counter, Histogram

REQUESTS = Counter("catalog_requests_total", "Catalog requests by version, method and outcome",
                   ["version", "method", "outcome"])
LATENCY = Histogram("catalog_latency_seconds", "Catalog request latency", ["version", "method"],
                    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 1.5, 2, 2.5, 3, 4, 6, 10))
INCONSISTENT = Counter("catalog_inconsistent_responses_total",
                       "Responses whose products do not match the v1 catalog", ["version", "method"])
EMPTY = Counter("catalog_empty_search_results_total", "Searches with no results", ["version"])
COST = Counter("catalog_model_cost_usd_total", "Model cost in USD", ["version"])
TOKENS = Counter("catalog_model_tokens_total", "Model tokens", ["version", "kind"])

METHODS = ("SearchProducts", "ListProducts", "GetProduct")


@dataclass
class Event:
    ts: float
    version: str
    method: str
    ok: bool
    latency_s: float
    inconsistent: bool
    empty: bool
    cost_usd: float


class RollingStats:
    def __init__(self, window_s: float = 1800.0, max_events: int = 100000):
        self.window_s = window_s
        self._events: deque[Event] = deque(maxlen=max_events)
        self._lock = threading.Lock()
        self._totals = {v: {"requests": 0, "searches": 0, "errors": 0, "model_cost_usd": 0.0,
                            "input_tokens": 0, "output_tokens": 0} for v in ("v1", "v2")}
        self._since = time.time()

    def record(self, version: str, method: str, ok: bool, latency_s: float, inconsistent: bool = False,
               empty: bool = False, cost_usd: float = 0.0, input_tokens: int = 0, output_tokens: int = 0) -> None:
        REQUESTS.labels(version, method, "ok" if ok else "error").inc()
        LATENCY.labels(version, method).observe(latency_s)
        if inconsistent:
            INCONSISTENT.labels(version, method).inc()
        if method == "SearchProducts" and ok and empty:
            EMPTY.labels(version).inc()
        if cost_usd:
            COST.labels(version).inc(cost_usd)
        if input_tokens:
            TOKENS.labels(version, "input").inc(input_tokens)
        if output_tokens:
            TOKENS.labels(version, "output").inc(output_tokens)
        with self._lock:
            self._events.append(Event(time.time(), version, method, ok, latency_s, inconsistent, empty, cost_usd))
            t = self._totals[version]
            t["requests"] += 1
            t["searches"] += method == "SearchProducts"
            t["errors"] += not ok
            t["model_cost_usd"] += cost_usd
            t["input_tokens"] += input_tokens
            t["output_tokens"] += output_tokens

    def reset_window(self) -> None:
        with self._lock:
            self._events.clear()

    @staticmethod
    def _summary(ev: list[Event]) -> dict:
        n = len(ev)
        if not n:
            return {"requests": 0, "error_rate": None, "p95_latency_s": None, "consistent_rate": None,
                    "empty_rate": None, "cost_per_request_usd": None}
        lat = sorted(e.latency_s for e in ev)
        ok = [e for e in ev if e.ok]
        return {
            "requests": n,
            "error_rate": round(sum(not e.ok for e in ev) / n, 4),
            "p95_latency_s": round(lat[min(n - 1, math.ceil(0.95 * n) - 1)], 3),
            "consistent_rate": round(1 - sum(e.inconsistent for e in ok) / len(ok), 4) if ok else None,
            "empty_rate": round(sum(e.empty for e in ok) / len(ok), 4) if ok else None,
            "cost_per_request_usd": round(sum(e.cost_usd for e in ev) / n, 6),
        }

    def summary(self) -> dict:
        cutoff = time.time() - self.window_s
        with self._lock:
            events = [e for e in self._events if e.ts >= cutoff]
            totals = {v: dict(t) for v, t in self._totals.items()}
        out = {"window_s": self.window_s, "methods": {}, "all": {}, "totals": totals,
               "totals_since": self._since}
        for m in METHODS:
            out["methods"][m] = {v: self._summary([e for e in events if e.version == v and e.method == m])
                                 for v in ("v1", "v2")}
        out["all"] = {v: self._summary([e for e in events if e.version == v]) for v in ("v1", "v2")}
        for v, t in totals.items():
            t["model_cost_per_search_usd"] = round(t["model_cost_usd"] / t["searches"], 6) if t["searches"] else None
            t["model_cost_usd"] = round(t["model_cost_usd"], 6)
        return out
