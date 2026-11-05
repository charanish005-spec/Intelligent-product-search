import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "services"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from ipsearch.catalog import FileCatalog  # noqa: E402

CATALOG_PATH = ROOT / "k8s" / "catalog" / "products.json"


@pytest.fixture(scope="session")
def catalog():
    return FileCatalog(CATALOG_PATH)


@pytest.fixture(scope="session")
def by_name(catalog):
    return {p.name: p for p in catalog.list_products()}
