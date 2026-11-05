"""Access to Online Boutique's product catalog.

GrpcCatalog talks to productcatalogservice (the real one on GKE, or the fake
server in scripts/fake_catalog_server.py). FileCatalog reads products.json
directly and is used by unit tests. Both expose the same methods.
"""
from __future__ import annotations

import json
import pathlib
import sys
import threading
import time
from dataclasses import asdict, dataclass, field

_GENPROTO = pathlib.Path(__file__).parent / "genproto"
if str(_GENPROTO) not in sys.path:
    sys.path.insert(0, str(_GENPROTO))


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    description: str
    picture: str
    price_usd: float
    categories: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["categories"] = list(self.categories)
        return d


def _money(units: int, nanos: int) -> float:
    return round(units + nanos / 1e9, 2)


def keyword_search(products: list[Product], query: str) -> list[Product]:
    """Same rule as Online Boutique's SearchProducts: case-insensitive substring
    match of the whole query against name or description."""
    q = query.lower()
    return [p for p in products if q in p.name.lower() or q in p.description.lower()]


class _CachedCatalog:
    ttl_s = 60.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._products: list[Product] = []
        self._by_id: dict[str, Product] = {}
        self._loaded_at = 0.0

    def _load(self) -> list[Product]:  # pragma: no cover - implemented by subclasses
        raise NotImplementedError

    def list_products(self) -> list[Product]:
        with self._lock:
            if not self._products or time.monotonic() - self._loaded_at > self.ttl_s:
                self._products = self._load()
                self._by_id = {p.id: p for p in self._products}
                self._loaded_at = time.monotonic()
            return list(self._products)

    def get(self, product_id: str) -> Product | None:
        self.list_products()
        return self._by_id.get(product_id)

    def ids(self) -> set[str]:
        self.list_products()
        return set(self._by_id)


class FileCatalog(_CachedCatalog):
    def __init__(self, path: str | pathlib.Path) -> None:
        super().__init__()
        self.path = pathlib.Path(path)

    def _load(self) -> list[Product]:
        raw = json.loads(self.path.read_text())["products"]
        return [
            Product(
                id=p["id"],
                name=p["name"],
                description=p["description"],
                picture=p.get("picture", ""),
                price_usd=_money(p["priceUsd"].get("units", 0), p["priceUsd"].get("nanos", 0)),
                categories=tuple(p.get("categories", [])),
            )
            for p in raw
        ]

    def search(self, query: str) -> list[Product]:
        return keyword_search(self.list_products(), query)


class GrpcCatalog(_CachedCatalog):
    def __init__(self, address: str, timeout_s: float = 3.0) -> None:
        super().__init__()
        import grpc
        import demo_pb2_grpc

        self.address = address
        self.timeout_s = timeout_s
        self._channel = grpc.insecure_channel(address)
        self._stub = demo_pb2_grpc.ProductCatalogServiceStub(self._channel)

    @staticmethod
    def _from_pb(p) -> Product:
        return Product(
            id=p.id,
            name=p.name,
            description=p.description,
            picture=p.picture,
            price_usd=_money(p.price_usd.units, p.price_usd.nanos),
            categories=tuple(p.categories),
        )

    def _load(self) -> list[Product]:
        import demo_pb2

        resp = self._stub.ListProducts(demo_pb2.Empty(), timeout=self.timeout_s)
        return [self._from_pb(p) for p in resp.products]

    def search(self, query: str) -> list[Product]:
        """v1: Online Boutique's own keyword search (SearchProducts RPC)."""
        import demo_pb2

        resp = self._stub.SearchProducts(demo_pb2.SearchProductsRequest(query=query), timeout=self.timeout_s)
        return [self._from_pb(p) for p in resp.results]


def make_catalog(address: str | None, file_path: str | None):
    if address:
        return GrpcCatalog(address)
    if file_path:
        return FileCatalog(file_path)
    raise ValueError("Set CATALOG_ADDR (gRPC host:port) or CATALOG_FILE (products.json path)")
