"""Agent context store (the project's NoSQL store).

Every SearchProducts call answered by the v2 agent is saved as one document:
what the shopper typed, how the agent understood it, which tools it called,
which products it returned or dropped, and the model's token usage and cost.
This is the data behind the per-request cost report and lets us audit any answer.

TRACE_STORE=firestore  Google Cloud Firestore (Native mode), collection TRACE_COLLECTION
TRACE_STORE=memory     in-process list (tests, local runs)
TRACE_STORE=none       disabled
"""
from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

log = logging.getLogger("productcatalog-v2")


def trace_document(query: str, result, model_name: str, thinking_level: str) -> dict:
    """The stored shape of one agent run (see docs/architecture.md, Data model)."""
    return {
        "ts": datetime.now(timezone.utc),
        "query": query,
        "understood_as": result.understood_as,
        "tool_calls": [{"tool": c["tool"], "args": c["args"]} for c in result.tool_calls],
        "product_ids": [p.id for p in result.products],
        "dropped_ids": list(result.dropped_ids),
        "error": result.error,
        "model": model_name,
        "thinking_level": thinking_level,
        "model_calls": result.usage.model_calls,
        "input_tokens": result.usage.input_tokens,
        "output_tokens": result.usage.output_tokens,
        "cost_usd": result.usage.cost_usd,
        "latency_s": round(result.latency_s, 3),
    }


class NullTraces:
    def record(self, doc: dict) -> None:
        pass


class MemoryTraces:
    def __init__(self) -> None:
        self.docs: list[dict] = []
        self._lock = threading.Lock()

    def record(self, doc: dict) -> None:
        with self._lock:
            self.docs.append(doc)


class FirestoreTraces:
    """Writes in a background thread so a slow or failing write never delays a search."""

    def __init__(self, collection: str, project: str | None = None, database: str | None = None) -> None:
        from google.cloud import firestore

        kwargs = {"project": project} if project else {}
        if database:
            kwargs["database"] = database
        self._col = firestore.Client(**kwargs).collection(collection)
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="trace")

    def _write(self, doc: dict) -> None:
        try:
            self._col.add(doc)
        except Exception:  # best effort: the search already succeeded
            log.exception("could not store agent trace")

    def record(self, doc: dict) -> None:
        self._pool.submit(self._write, doc)


def make_trace_store():
    kind = os.environ.get("TRACE_STORE", "memory").lower()
    if kind == "firestore":
        return FirestoreTraces(
            os.environ.get("TRACE_COLLECTION", "agent_traces"),
            project=os.environ.get("GOOGLE_CLOUD_PROJECT") or None,
            database=os.environ.get("FIRESTORE_DATABASE") or None,
        )
    if kind == "none":
        return NullTraces()
    return MemoryTraces()
