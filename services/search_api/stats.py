"""Rolling per-version numbers for the canary criteria, plus Prometheus metrics
(scraped by Google Cloud Managed Service for Prometheus via PodMonitoring)."""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass

from prometheus_client import Counter, Histogram

REQUESTS = Counter("search_requests_total", "Searches by version and outcome", ["version", "outcome"])
LATENCY = Histogram("search_latency_seconds", "Search latency by version", ["version"],
                    buckets=(0.05, 0.1, 0.25, 0.5, 1, 1.5, 2, 2.5, 3, 4, 6, 10))
INVALID = Counter("search_invalid_results_total", "Searches that returned a non-catalog product", ["version"])
EMPTY = Counter("search_empty_results_total", "Searches with no results", ["version"])
COST = Counter("search_model_cost_usd_total", "Estimated model cost in USD", ["version"])


@dataclass
class Event:
    ts: float
    version: str
    ok: bool
    latency_s: float
    invalid: bool
    empty: bool
    cost_usd: float


class RollingStats:
    def __init__(self, window_s: float = 1800.0, max_events: int = 50000):
        self.window_s = window_s
        self._events: deque[Event] = deque(maxlen=max_events)
        self._lock = threading.Lock()

    def record(self, version: str, ok: bool, latency_s: float, invalid: bool, empty: bool, cost_usd: float) -> None:
        REQUESTS.labels(version, "ok" if ok else "error").inc()
        LATENCY.labels(version).observe(latency_s)
        if invalid:
            INVALID.labels(version).inc()
        if empty and ok:
            EMPTY.labels(version).inc()
        if cost_usd:
            COST.labels(version).inc(cost_usd)
        with self._lock:
            self._events.append(Event(time.time(), version, ok, latency_s, invalid, empty, cost_usd))

    def reset(self) -> None:
        with self._lock:
            self._events.clear()

    def summary(self) -> dict:
        cutoff = time.time() - self.window_s
        with self._lock:
            events = [e for e in self._events if e.ts >= cutoff]
        out = {"window_s": self.window_s}
        for v in ("v1", "v2"):
            ev = [e for e in events if e.version == v]
            n = len(ev)
            lat = sorted(e.latency_s for e in ev)
            out[v] = {
                "searches": n,
                "error_rate": round(sum(not e.ok for e in ev) / n, 4) if n else None,
                "p95_latency_s": round(lat[min(n - 1, math.ceil(0.95 * n) - 1)], 3) if n else None,
                "invalid_result_rate": round(sum(e.invalid for e in ev) / n, 4) if n else None,
                "empty_rate": round(sum(e.empty for e in ev if e.ok) / max(1, sum(e.ok for e in ev)), 4) if n else None,
                "cost_per_1000_usd": round(sum(e.cost_usd for e in ev) / n * 1000, 3) if n else None,
            }
        return out
