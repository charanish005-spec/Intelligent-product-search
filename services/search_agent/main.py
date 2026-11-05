"""search-agent: the v2 AI search service (FastAPI)."""
from __future__ import annotations

import logging
import os

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from ipsearch.catalog import make_catalog

from .agent import SearchAgent
from .llm import make_model

log = logging.getLogger("search-agent")


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=10, ge=1, le=25)


def create_app(agent: SearchAgent | None = None) -> FastAPI:
    app = FastAPI(title="search-agent (v2)")

    if agent is None:
        catalog = make_catalog(os.environ.get("CATALOG_ADDR"), os.environ.get("CATALOG_FILE"))
        agent = SearchAgent(make_model(catalog), catalog)
    app.state.agent = agent

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "model": getattr(app.state.agent.model, "name", "unknown")}

    @app.post("/search")
    def search(req: SearchRequest):
        try:
            result = app.state.agent.run(req.query.strip(), req.limit)
        except Exception as exc:  # model or catalog failure: let search-api fall back to v1
            log.exception("agent failed")
            raise HTTPException(status_code=502, detail=f"agent error: {type(exc).__name__}") from exc
        body = result.to_dict()
        body["model"] = getattr(app.state.agent.model, "name", "unknown")
        if result.dropped_ids:
            log.warning("dropped ids not grounded in catalog: %s", result.dropped_ids)
        return body

    return app


logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
# Run with: uvicorn search_agent.main:create_app --factory
