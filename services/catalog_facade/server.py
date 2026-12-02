"""Strangler facade for ProductCatalogService.

Kubernetes sends the `productcatalogservice` Service (which every Online Boutique
service already calls on :3550) to this facade. For each request it decides
whether v1 (Online Boutique's productcatalogservice) or v2 (the AI agent) serves
it, using the canary share. It exposes the identical gRPC interface, and it
never tells the caller which version answered.

On every v2 response it checks correctness against v1's catalog (each product id
exists and its name and price match), drops anything that doesn't, and falls back
to v1 if v2 fails. Every request is recorded for the canary criteria.

gRPC on GRPC_PORT (3550); operator HTTP on HTTP_PORT (8080): /stats, /metrics,
/search (operator search with optional forced version), and a console at /.
"""
from __future__ import annotations

import logging
import os
import pathlib
import threading
import time
from concurrent import futures
from dataclasses import dataclass, field

import grpc
from fastapi import FastAPI, Header, Query
from fastapi.responses import FileResponse, Response
from google.protobuf.json_format import MessageToDict
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from ipsearch.catalog import GrpcCatalog
import demo_pb2  # noqa: E402
import demo_pb2_grpc  # noqa: E402

from .routing import CanaryConfig, choose_version, from_env
from .stats import RollingStats

log = logging.getLogger("catalog-facade")
STATIC = pathlib.Path(__file__).parent / "static"

MD_SESSION = "x-session-id"     # sent by our frontend: keeps a shopper on one version
MD_FORCE = "x-force-version"    # operator console / evaluation only
MD_EVAL = "x-eval"              # evaluation runs are kept out of the canary numbers


def _price(m) -> float:
    return round(m.units + m.nanos / 1e9, 2)


@dataclass
class Outcome:
    response: object
    version: str
    served_by: str
    ok: bool
    fallback: bool = False
    error: str | None = None
    latency_s: float = 0.0
    inconsistent_ids: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    understood_as: str = ""


class Facade:
    def __init__(self, v1_addr: str, v2_addr: str, canary: CanaryConfig, stats: RollingStats,
                 v2_timeout_s: float = 8.0, v1_timeout_s: float = 3.0):
        self.v1 = demo_pb2_grpc.ProductCatalogServiceStub(grpc.insecure_channel(v1_addr))
        self.v2 = demo_pb2_grpc.ProductCatalogServiceStub(grpc.insecure_channel(v2_addr))
        self.reference = GrpcCatalog(v1_addr)  # v1's data is the source of truth
        self.canary = canary
        self.stats = stats
        self.v2_timeout_s = v2_timeout_s
        self.v1_timeout_s = v1_timeout_s

    # correctness / data consistency -------------------------------------------
    def _bad_ids(self, products) -> list[str]:
        bad = []
        for p in products:
            ref = self.reference.get(p.id)
            if ref is None or ref.name != p.name or abs(ref.price_usd - _price(p.price_usd)) > 0.005:
                bad.append(p.id or "<empty id>")
        return bad

    def _clean(self, method: str, resp, bad: list[str]):
        if not bad:
            return resp
        if method == "SearchProducts":
            return demo_pb2.SearchProductsResponse(results=[p for p in resp.results if p.id not in bad])
        if method == "ListProducts":
            return demo_pb2.ListProductsResponse(products=[p for p in resp.products if p.id not in bad])
        return None  # GetProduct: replaced by v1's answer

    @staticmethod
    def _products(method: str, resp):
        if method == "SearchProducts":
            return list(resp.results)
        if method == "ListProducts":
            return list(resp.products)
        return [resp]

    # routing ------------------------------------------------------------------
    def handle(self, method: str, request, metadata: dict) -> Outcome:
        percent = self.canary.percent()
        version = choose_version(percent, forced=metadata.get(MD_FORCE), user_id=metadata.get(MD_SESSION))
        started = time.monotonic()
        out = Outcome(None, version, version, ok=True)

        if version == "v2":
            try:
                resp, call = getattr(self.v2, method).with_call(request, timeout=self.v2_timeout_s)
                trailing = dict(call.trailing_metadata() or ())
                out.cost_usd = float(trailing.get("x-model-cost-usd", 0) or 0)
                out.understood_as = trailing.get("x-understood-as", "")
                tokens = (int(trailing.get("x-model-input-tokens", 0) or 0), int(trailing.get("x-model-output-tokens", 0) or 0))
                bad = self._bad_ids(self._products(method, resp))
                out.inconsistent_ids = bad
                out.response = self._clean(method, resp, bad)
            except grpc.RpcError as exc:
                out.ok = False
                out.error = exc.code().name if hasattr(exc, "code") else type(exc).__name__
                tokens = (0, 0)
                if exc.code() == grpc.StatusCode.NOT_FOUND and method == "GetProduct":
                    out.ok = True  # a correct "not found" is not a failure
                    out.error = None
                    raise
                log.warning("v2 %s failed (%s); serving v1", method, out.error)
        else:
            tokens = (0, 0)

        if out.response is None:  # v1 requested, v2 failed, or v2's GetProduct was inconsistent
            out.fallback = version == "v2"
            out.served_by = "v1"
            out.response = getattr(self.v1, method)(request, timeout=self.v1_timeout_s)
        out.latency_s = time.monotonic() - started

        if not metadata.get(MD_EVAL):
            empty = method == "SearchProducts" and not list(out.response.results)
            self.stats.record(version, method, out.ok, out.latency_s, bool(out.inconsistent_ids), empty,
                              out.cost_usd, *tokens)
        return out


class FacadeServicer(demo_pb2_grpc.ProductCatalogServiceServicer):
    def __init__(self, facade: Facade):
        self.facade = facade

    def _serve(self, method, request, context):
        md = {k: v for k, v in (context.invocation_metadata() or ())}
        try:
            return self.facade.handle(method, request, md).response
        except grpc.RpcError as exc:
            context.abort(exc.code(), exc.details() or "")

    def ListProducts(self, request, context):
        return self._serve("ListProducts", request, context)

    def GetProduct(self, request, context):
        return self._serve("GetProduct", request, context)

    def SearchProducts(self, request, context):
        return self._serve("SearchProducts", request, context)


def create_http_app(facade: Facade) -> FastAPI:
    app = FastAPI(title="catalog-facade (operator)")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/stats")
    def stats():
        s = facade.stats.summary()
        s["canary_percent"] = facade.canary.percent()
        return s

    @app.post("/stats/reset")
    def reset():
        facade.stats.reset_window()
        return {"ok": True}

    @app.get("/search")
    def search(q: str = Query(min_length=1, max_length=300), limit: int = Query(10, ge=1, le=25),
               version: str | None = Query(None, pattern="^v[12]$"),
               x_user_id: str | None = Header(None), x_eval: str | None = Header(None)):
        md = {}
        if version:
            md[MD_FORCE] = version
        if x_user_id:
            md[MD_SESSION] = x_user_id
        if x_eval:
            md[MD_EVAL] = "1"
        out = facade.handle("SearchProducts", demo_pb2.SearchProductsRequest(query=q), md)
        results = []
        for p in list(out.response.results)[:limit]:
            d = MessageToDict(p, preserving_proto_field_name=True)
            d["price_usd"] = _price(p.price_usd)
            d.setdefault("categories", [])
            results.append(d)
        return {
            "query": q, "version": out.version, "served_by": out.served_by, "fallback": out.fallback,
            "error": out.error, "canary_percent": facade.canary.percent(),
            "understood_as": out.understood_as or (f"keyword “{q}”" if out.served_by == "v1" else ""),
            "latency_s": round(out.latency_s, 3), "cost_usd": out.cost_usd,
            "invalid_ids": out.inconsistent_ids, "results": results,
        }

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    return app


def build_facade() -> Facade:
    return Facade(
        os.environ.get("V1_ADDR", "productcatalogservice-v1:3550"),
        os.environ.get("V2_ADDR", "productcatalog-v2:3550"),
        from_env(),
        RollingStats(float(os.environ.get("STATS_WINDOW_S", "1800"))),
        v2_timeout_s=float(os.environ.get("V2_TIMEOUT_S", "8")),
    )


def serve_grpc(facade: Facade, port: int, block: bool = True):
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=32))
    demo_pb2_grpc.add_ProductCatalogServiceServicer_to_server(FacadeServicer(facade), server)
    bound = server.add_insecure_port(f"[::]:{port}" if block else f"127.0.0.1:{port}")
    server.start()
    return server, bound


def main():
    import uvicorn

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    facade = build_facade()
    server, port = serve_grpc(facade, int(os.environ.get("GRPC_PORT", "3550")))
    log.info("catalog-facade: gRPC on :%s, v1=%s v2=%s", port, os.environ.get("V1_ADDR"), os.environ.get("V2_ADDR"))
    threading.Thread(target=server.wait_for_termination, daemon=True).start()
    uvicorn.run(create_http_app(facade), host="0.0.0.0", port=int(os.environ.get("HTTP_PORT", "8080")),
                log_level="warning")
    server.stop(5)


if __name__ == "__main__":
    main()
