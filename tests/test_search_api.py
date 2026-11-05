import random

from fastapi.testclient import TestClient

from search_agent.agent import SearchAgent
from search_agent.llm import FakeModel
from search_agent.main import create_app as create_agent_app
from search_api.main import create_app as create_api_app
from search_api.routing import CanaryConfig, choose_version
from search_api.stats import RollingStats


def make_api(catalog, percent, v2_app=None):
    v2_app = v2_app or create_agent_app(SearchAgent(FakeModel(catalog), catalog))
    v2_client = TestClient(v2_app)  # an httpx.Client that calls the agent app in-process
    canary = CanaryConfig(None, default_percent=percent)
    return TestClient(create_api_app(catalog=catalog, v2_client=v2_client, canary=canary, stats=RollingStats()))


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


def test_v1_is_keyword_search(catalog):
    api = make_api(catalog, 0)
    body = api.get("/search", params={"q": "sandals"}).json()
    assert body["served_by"] == "v1"
    assert {r["name"] for r in body["results"]} == {"Strappy Flat Sandals", "Block Heel Sandals"}
    assert api.get("/search", params={"q": "lether crossbody bag"}).json()["results"] == []


def test_v2_understands_typos(catalog):
    api = make_api(catalog, 100)
    body = api.get("/search", params={"q": "lether crossbody bag"}).json()
    assert body["served_by"] == "v2"
    assert body["results"][0]["name"] in {"Leather Crossbody Bag", "Black Mini Crossbody"}


def test_v2_failure_falls_back_to_v1_and_counts_as_error(catalog):
    from fastapi import FastAPI, HTTPException

    broken = FastAPI()

    @broken.post("/search")
    def boom():
        raise HTTPException(status_code=502, detail="model unavailable")

    api = make_api(catalog, 100, v2_app=broken)
    body = api.get("/search", params={"q": "sandals"}).json()
    assert body["fallback"] is True and body["served_by"] == "v1" and body["results"]
    assert api.get("/stats").json()["v2"]["error_rate"] == 1.0


def test_non_catalog_results_are_removed_and_counted(catalog):
    from fastapi import FastAPI

    liar = FastAPI()

    @liar.post("/search")
    def lie():
        return {"results": [{"id": "FAKE000000", "name": "Invented"}], "understood_as": "x", "cost_usd": 0.004}

    api = make_api(catalog, 100, v2_app=liar)
    body = api.get("/search", params={"q": "anything"}).json()
    assert body["results"] == []
    stats = api.get("/stats").json()["v2"]
    assert stats["invalid_result_rate"] == 1.0
    assert stats["cost_per_1000_usd"] == 4.0


def test_metrics_endpoint(catalog):
    api = make_api(catalog, 0)
    api.get("/search", params={"q": "mug"})
    r = api.get("/metrics")
    assert r.status_code == 200 and "search_requests_total" in r.text
