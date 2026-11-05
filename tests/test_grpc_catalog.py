from ipsearch.catalog import GrpcCatalog


def test_grpc_client_against_fake_catalog_server(catalog):
    from conftest import CATALOG_PATH
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "fake_catalog_server.py"
    spec = importlib.util.spec_from_file_location("fake_catalog_server", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    server, port = mod.serve(0, str(CATALOG_PATH), block=False)
    try:
        client = GrpcCatalog(f"127.0.0.1:{port}")
        assert len(client.list_products()) == len(catalog.list_products())
        assert [p.name for p in client.search("mug")] == ["Mug"]
        p = client.get(catalog.list_products()[0].id)
        assert p is not None and p.price_usd > 0
    finally:
        server.stop(0)
