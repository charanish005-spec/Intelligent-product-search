import itertools

from google.genai import types

from search_agent.agent import SearchAgent
from search_agent.llm import FakeModel


def test_fake_model_handles_typos_and_budget(catalog, by_name):
    agent = SearchAgent(FakeModel(catalog), catalog)
    res = agent.run("red dres for beach weding under $80")
    assert res.error is None
    assert res.products and res.products[0].name == "Red Wrap Midi Dress"
    assert all(p.price_usd <= 80 for p in res.products)
    assert res.usage.model_calls == 2


def test_unclear_query_returns_no_matches(catalog):
    res = SearchAgent(FakeModel(catalog), catalog).run("asdfghjkl")
    assert res.products == [] and res.error is None


class ScriptedModel:
    """Plays back a fixed sequence of tool calls, like a misbehaving model would."""
    name = "scripted"

    def __init__(self, calls):
        self.calls = iter(calls)
        self.ids = itertools.count()
        self.seen_configs = []

    def generate(self, contents, config):
        self.seen_configs.append(config)
        name, args = next(self.calls)
        part = types.Part(function_call=types.FunctionCall(id=f"c{next(self.ids)}", name=name, args=args))
        return types.GenerateContentResponse(
            candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))],
            usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=1000, candidates_token_count=100),
        )


def test_hallucinated_ids_are_dropped(catalog, by_name):
    sandals = by_name["Strappy Flat Sandals"]
    model = ScriptedModel([
        ("search_catalog", {"keywords": ["sandal"]}),
        ("submit_results", {"product_ids": ["MADEUP1234", sandals.id], "understood_as": "sandals"}),
    ])
    res = SearchAgent(model, catalog).run("sandals")
    assert [p.id for p in res.products] == [sandals.id]
    assert res.dropped_ids == ["MADEUP1234"]
    # 2 calls x (1000 in, 100 out) at $0.25 / $1.50 per million tokens
    assert abs(res.usage.cost_usd - (2000 * 0.25 + 200 * 1.50) / 1e6) < 1e-9


def test_one_search_round_then_submit_is_forced(catalog):
    model = ScriptedModel([("search_catalog", {"keywords": ["bag"]}),
                           ("submit_results", {"product_ids": [], "understood_as": "bag"})])
    SearchAgent(model, catalog).run("bag")
    first, second = [c.tool_config.function_calling_config for c in model.seen_configs]
    assert first.allowed_function_names is None
    assert second.allowed_function_names == ["submit_results"]


def test_last_step_forces_submit(catalog):
    model = ScriptedModel([("search_catalog", {"keywords": ["bag"]})] * 4)
    res = SearchAgent(model, catalog).run("bag")
    assert res.error == "model did not submit results"
    last = model.seen_configs[-1].tool_config.function_calling_config
    assert last.allowed_function_names == ["submit_results"]
