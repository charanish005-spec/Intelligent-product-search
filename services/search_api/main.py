"""search-api: the stable search endpoint. Sends each search to v1 (Online
Boutique keyword search) or v2 (AI agent) according to the canary share,
checks every result against the catalog, and records the canary metrics."""
from __future__ import annotations

import logging
import os
import pathlib
import time

import httpx
from fastapi import FastAPI, Header, Query
from fastapi.responses import FileResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from ipsearch.catalog import make_catalog

from .routing import CanaryConfig, choose_version, from_env
from .stats import RollingStats

log = logging.getLogger("search-api")
STATIC = pathlib.Path(__file__).parent / "static"


def create_app(catalog=None, v2_client: httpx.Client | None = None, canary: CanaryConfig | None = None,
               stats: RollingStats | None = None) -> FastAPI:
    app = FastAPI(title="search-api")
    catalog = catalog or make_catalog(os.environ.get("CATALOG_ADDR"), os.environ.get("CATALOG_FILE"))
    v2_url = os.environ.get("V2_URL", "http://search-agent:8080")
    v2_client = v2_client or httpx.Client(base_url=v2_url, timeout=float(os.environ.get("V2_TIMEOUT_S", "8")))
    canary = canary or from_env()
    stats = stats or RollingStats(float(os.environ.get("STATS_WINDOW_S", "1800")))
    frontend_url = os.environ.get("FRONTEND_URL", "").rstrip("/")
    app.state.stats = stats

    def run_v1(q: str, limit: int) -> dict:
        return {"results": [p.to_dict() for p in catalog.search(q)[:limit]], "understood_as": f"keyword “{q}”",
                "cost_usd": 0.0}

    def run_v2(q: str, limit: int) -> dict:
        r = v2_client.post("/search", json={"query": q, "limit": limit})
        r.raise_for_status()
        return r.json()

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/search")
    def search(
        q: str = Query(min_length=1, max_length=300),
        limit: int = Query(10, ge=1, le=25),
        version: str | None = Query(None, pattern="^v[12]$"),
        x_search_version: str | None = Header(None),
        x_user_id: str | None = Header(None),
        x_eval: str | None = Header(None),
    ):
        percent = canary.percent()
        chosen = choose_version(percent, forced=version or x_search_version, user_id=x_user_id)
        started = time.monotonic()
        fallback = False
        error = None
        try:
            body = run_v2(q, limit) if chosen == "v2" else run_v1(q, limit)
            ok = True
        except Exception as exc:  # v2 down or slow: shopper still gets v1 results
            ok = False
            error = f"{type(exc).__name__}"
            log.warning("%s failed (%s); falling back to v1", chosen, error)
            body = run_v1(q, limit)
            fallback = True
        latency = time.monotonic() - started

        known = catalog.ids()
        results = body.get("results", [])
        invalid = [r.get("id") for r in results if r.get("id") not in known]
        results = [r for r in results if r.get("id") in known]  # never show a product we don't sell
        if frontend_url:
            for r in results:
                if r.get("picture", "").startswith("/"):
                    r["picture"] = frontend_url + r["picture"]
        if not x_eval:  # offline evaluation runs are kept out of the live canary numbers
            stats.record(chosen, ok, latency, bool(invalid), not results, float(body.get("cost_usd") or 0))
        return {
            "query": q,
            "version": chosen,
            "served_by": "v1" if fallback else chosen,
            "fallback": fallback,
            "error": error,
            "canary_percent": percent,
            "understood_as": body.get("understood_as", ""),
            "latency_s": round(latency, 3),
            "cost_usd": body.get("cost_usd", 0.0),
            "results": results,
        }

    @app.get("/stats")
    def get_stats():
        s = stats.summary()
        s["canary_percent"] = canary.percent()
        return s

    @app.post("/stats/reset")
    def reset_stats():
        stats.reset()
        return {"ok": True}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    return app


logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
# Run with: uvicorn search_api.main:create_app --factory
