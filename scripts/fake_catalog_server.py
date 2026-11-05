#!/usr/bin/env python3
"""A local stand-in for Online Boutique's productcatalogservice (gRPC on :3550),
serving k8s/catalog/products.json with the same SearchProducts rule.
For local development and tests only; on GKE the real service is used.

Usage: python scripts/fake_catalog_server.py [--port 3550] [--file k8s/catalog/products.json]
"""
from __future__ import annotations

import argparse
import pathlib
import sys
from concurrent import futures

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import grpc  # noqa: E402

from ipsearch.catalog import FileCatalog  # noqa: E402  (also puts genproto on sys.path)
import demo_pb2  # noqa: E402
import demo_pb2_grpc  # noqa: E402


def _to_pb(p) -> "demo_pb2.Product":
    units = int(p.price_usd)
    return demo_pb2.Product(
        id=p.id, name=p.name, description=p.description, picture=p.picture,
        price_usd=demo_pb2.Money(currency_code="USD", units=units, nanos=int(round((p.price_usd - units) * 1e9))),
        categories=list(p.categories),
    )


class Servicer(demo_pb2_grpc.ProductCatalogServiceServicer):
    def __init__(self, catalog: FileCatalog):
        self.catalog = catalog

    def ListProducts(self, request, context):
        return demo_pb2.ListProductsResponse(products=[_to_pb(p) for p in self.catalog.list_products()])

    def GetProduct(self, request, context):
        p = self.catalog.get(request.id)
        if not p:
            context.abort(grpc.StatusCode.NOT_FOUND, f"no product with ID {request.id}")
        return _to_pb(p)

    def SearchProducts(self, request, context):
        return demo_pb2.SearchProductsResponse(results=[_to_pb(p) for p in self.catalog.search(request.query)])


def serve(port: int, path: str, block: bool = True):
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=8))
    demo_pb2_grpc.add_ProductCatalogServiceServicer_to_server(Servicer(FileCatalog(path)), server)
    bound = server.add_insecure_port(f"127.0.0.1:{port}" if not block else f"[::]:{port}")
    server.start()
    if block:
        print(f"fake productcatalogservice on :{bound}", flush=True)
        server.wait_for_termination()
    return server, bound


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=3550)
    ap.add_argument("--file", default=str(ROOT / "k8s" / "catalog" / "products.json"))
    a = ap.parse_args()
    serve(a.port, a.file)
