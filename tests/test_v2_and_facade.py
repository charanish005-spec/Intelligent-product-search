"""End-to-end over real gRPC: fake v1 catalog <- v2 agent server <- strangler facade."""
import importlib.util
import pathlib
import random

import grpc
import pytest
from fastapi.testclient import TestClient

from conftest import CATALOG_PATH
from ipsearch.catalog import GrpcCatalog
import demo_pb2
import demo_pb2_grpc

from catalog_facade.routing import CanaryConfig, choose_version
from catalog_facade.server import Facade, create_http_app, serve_grpc
from catalog_facade.stats import RollingStats
from catalog_v2.agent import SearchAgent
from catalog_v2.llm import FakeModel
from catalog_v2.server import CatalogV2, serve as serve_v2
from catalog_v2.traces import MemoryTraces

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load_fake_v1():
    spec = importlib.util.spec_from_file_location("fake_catalog_server", ROOT / "scripts" / "fake_catalog_server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def v1_addr():
    server, port = _load_fake_v1().serve(0, str(CATALOG_PATH), block=False)
    yield f"127.0.0.1:{port}"
    server.stop(0)


def start_v2(v1_addr, fault_error_rate=0.0, servicer=None):
    if servicer is None:
        catalog = GrpcCatalog(v1_addr)
        servicer = CatalogV2(SearchAgent(FakeModel(catalog), catalog), catalog, MemoryTraces(), rng=random.Random(0))
        servicer.fault_error_rate = fault_error_rate
    server, port = serve_v2(0, servicer, block=False)
    return server, f"127.0.0.1:{port}", servicer


def start_facade(v1_addr, v2_addr, percent):
    facade = Facade(v1_addr, v2_addr, CanaryConfig(None, default_percent=percent), RollingStats())
    server, port = serve_grpc(facade, 0, block=False)
    stub = demo_pb2_grpc.ProductCatalogServiceStub(grpc.insecure_channel(f"127.0.0.1:{port}"))
    return server, stub, facade


def names(resp):
    return [p.name for p in resp.results]


def test_v2_has_the_same_interface_as_v1(v1_addr):
    v2_server, v2_addr, servicer = start_v2(v1_addr)
    try:
        v1 = demo_pb2_grpc.ProductCatalogServiceStub(grpc.insecure_channel(v1_addr))
        v2 = demo_pb2_grpc.ProductCatalogServiceStub(grpc.insecure_channel(v2_addr))
        assert len(v2.ListProducts(demo_pb2.Empty()).products) == len(v1.ListProducts(demo_pb2.Empty()).products)
        pid = v1.ListProducts(demo_pb2.Empty()).products[0].id
        assert v2.GetProduct(demo_pb2.GetProductRequest(id=pid)) == v1.GetProduct(demo_pb2.GetProductRequest(id=pid))
        with pytest.raises(grpc.RpcError) as e:
            v2.GetProduct(demo_pb2.GetProductRequest(id="NOPE"))
        assert e.value.code() == grpc.StatusCode.NOT_FOUND
        resp, call = v2.SearchProducts.with_call(demo_pb2.SearchProductsRequest(query="lether crossbody bag"))
        assert names(resp)[0] in {"Leather Crossbody Bag", "Black Mini Crossbody"}
        assert float(dict(call.trailing_metadata())["x-model-cost-usd"]) > 0
        doc = servicer.traces.docs[-1]
        assert doc["query"] == "lether crossbody bag" and doc["input_tokens"] > 0 and doc["product_ids"]
    finally:
        v2_server.stop(0)


def test_facade_routes_by_canary_share(v1_addr):
    v2_server, v2_addr, _ = start_v2(v1_addr)
    try:
        f0, stub0, facade0 = start_facade(v1_addr, v2_addr, 0)
        f100, stub100, facade100 = start_facade(v1_addr, v2_addr, 100)
        q = demo_pb2.SearchProductsRequest(query="lether crossbody bag")
        assert names(stub0.SearchProducts(q)) == []          # v1: exact words only
        assert names(stub100.SearchProducts(q))              # v2: understands the typo
        assert facade0.stats.summary()["methods"]["SearchProducts"]["v1"]["requests"] == 1
        s = facade100.stats.summary()["methods"]["SearchProducts"]["v2"]
        assert s["requests"] == 1 and s["error_rate"] == 0 and s["consistent_rate"] == 1.0
        assert s["cost_per_request_usd"] > 0
        # the other operations still work through the facade, from either version
        assert len(stub100.ListProducts(demo_pb2.Empty()).products) == 51
        f0.stop(0)
        f100.stop(0)
    finally:
        v2_server.stop(0)


def test_failed_v2_falls_back_to_v1_and_counts_as_error(v1_addr):
    v2_server, v2_addr, _ = start_v2(v1_addr, fault_error_rate=1.0)
    try:
        f, stub, facade = start_facade(v1_addr, v2_addr, 100)
        resp = stub.SearchProducts(demo_pb2.SearchProductsRequest(query="sandals"))
        assert set(names(resp)) == {"Strappy Flat Sandals", "Block Heel Sandals"}  # v1 answered
        assert facade.stats.summary()["methods"]["SearchProducts"]["v2"]["error_rate"] == 1.0
        f.stop(0)
    finally:
        v2_server.stop(0)


class LyingV2(demo_pb2_grpc.ProductCatalogServiceServicer):
    """Returns a real id with a wrong price, plus an invented product."""

    def __init__(self, real):
        self.real = real

    def SearchProducts(self, request, context):
        wrong = demo_pb2.Product(id=self.real.id, name=self.real.name,
                                 price_usd=demo_pb2.Money(currency_code="USD", units=1))
        fake = demo_pb2.Product(id="INVENTED01", name="Invented")
        return demo_pb2.SearchProductsResponse(results=[wrong, fake])


def test_inconsistent_v2_answers_are_removed_and_counted(v1_addr):
    real = demo_pb2_grpc.ProductCatalogServiceStub(grpc.insecure_channel(v1_addr)).ListProducts(demo_pb2.Empty()).products[0]
    v2_server, v2_addr, _ = start_v2(v1_addr, servicer=LyingV2(real))
    try:
        f, stub, facade = start_facade(v1_addr, v2_addr, 100)
        assert names(stub.SearchProducts(demo_pb2.SearchProductsRequest(query="anything"))) == []
        assert facade.stats.summary()["methods"]["SearchProducts"]["v2"]["consistent_rate"] == 0.0
        f.stop(0)
    finally:
        v2_server.stop(0)


def test_operator_http_endpoints(v1_addr):
    v2_server, v2_addr, _ = start_v2(v1_addr)
    try:
        f, stub, facade = start_facade(v1_addr, v2_addr, 10)
        http = TestClient(create_http_app(facade))
        body = http.get("/search", params={"q": "swimsute", "version": "v2"}, headers={"X-Eval": "1"}).json()
        assert body["served_by"] == "v2" and body["results"] and body["results"][0]["price_usd"] > 0
        stats = http.get("/stats").json()
        assert stats["canary_percent"] == 10
        assert stats["methods"]["SearchProducts"]["v2"]["requests"] == 0  # eval traffic is excluded
        http.get("/search", params={"q": "mug", "version": "v1"})
        assert "catalog_requests_total" in http.get("/metrics").text
        assert http.post("/stats/reset").json()["ok"]
        assert http.get("/stats").json()["methods"]["SearchProducts"]["v1"]["requests"] == 0
        f.stop(0)
    finally:
        v2_server.stop(0)


def test_choose_version_rules():
    assert choose_version(0) == "v1"
    assert choose_version(100) == "v2"
    assert choose_version(0, forced="v2") == "v2"
    assert choose_version(50, user_id="alice") == choose_version(50, user_id="alice")
    rng = random.Random(1)
    share = sum(choose_version(10, rng=rng) == "v2" for _ in range(5000)) / 5000
    assert 0.08 < share < 0.12


def test_canary_file_is_reread(tmp_path):
    f = tmp_path / "v2_percent"
    f.write_text("10")
    c = CanaryConfig(str(f), refresh_s=0)
    assert c.percent() == 10
    f.write_text("0")
    assert c.percent() == 0
    f.write_text("garbage")
    assert c.percent() == 0
