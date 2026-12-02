"""productcatalog-v2: the AI agent version of Online Boutique's ProductCatalogService.

It serves exactly the same gRPC interface as v1 (hipstershop.ProductCatalogService
in protos/demo.proto), so callers cannot tell the versions apart:

- SearchProducts is decided by the agent: Gemini interprets the query, calls the
  catalog tools, picks the products, and the grounding check keeps only real ones.
- ListProducts and GetProduct are delegated to v1's catalog. Only the migrated
  operation changes (strangler pattern).

Run: python -m catalog_v2.server   (gRPC on PORT, default 3550)
"""
from __future__ import annotations

import logging
import os
import random
import signal
import time
from concurrent import futures

import grpc

from ipsearch.catalog import make_catalog
import demo_pb2  # noqa: E402  (ipsearch.catalog puts the generated code on sys.path)
import demo_pb2_grpc  # noqa: E402

from .agent import SearchAgent
from .llm import make_model
from .traces import make_trace_store, trace_document

log = logging.getLogger("productcatalog-v2")

# Trailing metadata the facade reads to account model usage. It is not part of
# the protobuf response, and the facade does not pass it on to callers.
MD_COST = "x-model-cost-usd"
MD_IN = "x-model-input-tokens"
MD_OUT = "x-model-output-tokens"
MD_UNDERSTOOD = "x-understood-as"


def to_pb(p) -> "demo_pb2.Product":
    units = int(p.price_usd)
    return demo_pb2.Product(
        id=p.id, name=p.name, description=p.description, picture=p.picture,
        price_usd=demo_pb2.Money(currency_code="USD", units=units, nanos=int(round((p.price_usd - units) * 1e9))),
        categories=list(p.categories),
    )


class CatalogV2(demo_pb2_grpc.ProductCatalogServiceServicer):
    def __init__(self, agent: SearchAgent, catalog, traces, limit: int = 10, rng: random.Random | None = None):
        self.agent = agent
        self.catalog = catalog
        self.traces = traces
        self.limit = limit
        self.rng = rng or random.Random()
        # Fault injection for the rollback demo (kubectl set env ... FAULT_ERROR_RATE=0.5).
        self.fault_error_rate = float(os.environ.get("FAULT_ERROR_RATE", "0"))
        self.fault_delay_s = float(os.environ.get("FAULT_DELAY_S", "0"))

    # Delegated operations ------------------------------------------------------
    def ListProducts(self, request, context):
        return demo_pb2.ListProductsResponse(products=[to_pb(p) for p in self.catalog.list_products()])

    def GetProduct(self, request, context):
        p = self.catalog.get(request.id)
        if not p:
            context.abort(grpc.StatusCode.NOT_FOUND, f"no product with ID {request.id}")
        return to_pb(p)

    # Migrated operation --------------------------------------------------------
    def SearchProducts(self, request, context):
        if self.fault_delay_s:
            time.sleep(self.fault_delay_s)
        if self.fault_error_rate and self.rng.random() < self.fault_error_rate:
            context.abort(grpc.StatusCode.UNAVAILABLE, "injected fault (FAULT_ERROR_RATE)")
        query = (request.query or "").strip()[:300]
        if not query:
            return demo_pb2.SearchProductsResponse(results=[])
        try:
            result = self.agent.run(query, self.limit)
        except Exception as exc:  # model refused or failed: let the facade fall back to v1
            log.warning("agent failed for %r: %s", query, exc)
            context.abort(grpc.StatusCode.UNAVAILABLE, f"agent error: {type(exc).__name__}")
        self.traces.record(trace_document(query, result, getattr(self.agent.model, "name", "unknown"),
                                          os.environ.get("THINKING_LEVEL", "MINIMAL")))
        context.set_trailing_metadata((
            (MD_COST, f"{result.usage.cost_usd:.6f}"),
            (MD_IN, str(result.usage.input_tokens)),
            (MD_OUT, str(result.usage.output_tokens)),
            (MD_UNDERSTOOD, result.understood_as.encode("ascii", "replace").decode()[:200]),
        ))
        if result.error:
            context.abort(grpc.StatusCode.INTERNAL, result.error)
        return demo_pb2.SearchProductsResponse(results=[to_pb(p) for p in result.products])


def build(catalog=None, model=None, traces=None) -> CatalogV2:
    catalog = catalog or make_catalog(os.environ.get("V1_ADDR"), os.environ.get("CATALOG_FILE"))
    model = model or make_model(catalog)
    return CatalogV2(SearchAgent(model, catalog), catalog, traces or make_trace_store())


def serve(port: int, servicer: CatalogV2, block: bool = True):
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=16))
    demo_pb2_grpc.add_ProductCatalogServiceServicer_to_server(servicer, server)
    bound = server.add_insecure_port(f"[::]:{port}" if block else f"127.0.0.1:{port}")
    server.start()
    if block:
        log.info("productcatalog-v2 listening on :%s (model %s)", bound, getattr(servicer.agent.model, "name", "?"))
        signal.signal(signal.SIGTERM, lambda *_: server.stop(5))
        server.wait_for_termination()
    return server, bound


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    serve(int(os.environ.get("PORT", "3550")), build())


if __name__ == "__main__":
    main()
