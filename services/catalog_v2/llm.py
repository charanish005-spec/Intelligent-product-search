"""Model back-ends for the v2 agent (productcatalog-v2).

GeminiModel calls Gemini on Vertex AI (or with an AI Studio key for local
testing). FakeModel is a small rule-based stand-in used only by tests, CI and
offline demos: it follows the same tool-calling protocol so the whole agent
loop can run without cloud access. It is not the AI component.
"""
from __future__ import annotations

import difflib
import itertools
import os
import re

from google.genai import types

from ipsearch.textmatch import norm, tokens


class GeminiModel:
    def __init__(self, model: str, project: str | None, location: str, api_key: str | None = None):
        from google import genai

        self.name = model
        # Retry rate limits and server errors once, quickly. 403 refusals are not
        # retried: they are a billing/eligibility decision, and the canary must see them.
        http_options = types.HttpOptions(retry_options=types.HttpRetryOptions(
            attempts=2, initial_delay=0.3, max_delay=1.0, http_status_codes=[429, 500, 502, 503, 504]))
        if api_key and not project:
            self.client = genai.Client(api_key=api_key, http_options=http_options)
        else:
            self.client = genai.Client(vertexai=True, project=project, location=location, http_options=http_options)

    def generate(self, contents, config):
        return self.client.models.generate_content(model=self.name, contents=contents, config=config)


# ---------------------------------------------------------------- fake model

STOPWORDS = set(
    "a an and the to for of in on with at by from my me i im want need looking look some something "
    "anything thing nice good wear wearing day essential outfit please show find get buy new"
    " before after this that it is are be".split()
)
COLORS = set(
    "red black white navy green emerald cream grey gray camel burgundy ivory pink beige yellow charcoal "
    "tan gold silver blue coral brown".split()
)
HINTS = {
    "wedding": ["dress", "sandal", "clutch", "necklace"],
    "beach": ["beach", "sundress", "swimsuit", "hat", "sandal"],
    "office": ["blazer", "blouse", "sweater"],
    "party": ["party", "dress", "clutch", "sequin"],
    "winter": ["winter", "coat", "boot", "wool"],
    "cold": ["wool", "winter", "warm"],
    "sleep": ["pajama"],
    "comfy": ["soft", "cozy"],
    "gift": ["necklace", "scarf", "clutch"],
    "summer": ["summer", "linen"],
}
CHEAP = re.compile(r"\b(not too expensive|cheap|affordable|budget|inexpensive)\b")
UNDER = re.compile(r"\b(?:under|below|less than|max|up to)\s*\$?\s*(\d+(?:\.\d+)?)")

_ids = itertools.count(1)


def _usage(prompt_chars: int, out_chars: int) -> types.GenerateContentResponseUsageMetadata:
    return types.GenerateContentResponseUsageMetadata(
        prompt_token_count=max(1, prompt_chars // 4), candidates_token_count=max(1, out_chars // 4)
    )


def _call(name: str, args: dict, prompt_chars: int) -> types.GenerateContentResponse:
    part = types.Part(function_call=types.FunctionCall(id=f"fake-{next(_ids)}", name=name, args=args))
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))],
        usage_metadata=_usage(prompt_chars, len(str(args))),
    )


class FakeModel:
    name = "fake-rule-based"

    def __init__(self, catalog):
        vocab = set()
        for p in catalog.list_products():
            vocab.update(tokens(p.name + " " + p.description + " " + " ".join(p.categories)))
        vocab.update(norm(w) for w in HINTS)
        vocab.update(["jewelry", "swimsuit", "sneaker", "weather", "pant", "jacket"])
        self.vocab = sorted(vocab)

    def _fix(self, word: str) -> str:
        if word in self.vocab or len(word) < 4:
            return word
        match = difflib.get_close_matches(word, self.vocab, n=1, cutoff=0.75)
        return match[0] if match else word

    def interpret(self, query: str) -> dict:
        q = query.lower()
        max_price = None
        m = UNDER.search(q)
        if m:
            max_price = float(m.group(1))
            q = UNDER.sub(" ", q)
        elif CHEAP.search(q):
            max_price = 60.0
            q = CHEAP.sub(" ", q)
        keywords: list[str] = []
        colors: list[str] = []
        for raw in tokens(q):
            if raw in STOPWORDS or raw.isdigit():
                continue
            w = self._fix(raw)
            if w in COLORS:
                colors.append(w)
                continue
            if w in HINTS:
                keywords.extend(HINTS[w])
            if w in self.vocab:
                keywords.append(w)
        keywords = list(dict.fromkeys(keywords))
        return {"keywords": keywords, "colors": colors, "max_price": max_price}

    def generate(self, contents, config):
        query = contents[0].parts[0].text.split(":", 1)[-1].strip()
        prompt_chars = sum(len(str(c)) for c in contents)
        last = contents[-1]
        responses = [p.function_response for p in (last.parts or []) if p.function_response]
        intent = self.interpret(query)
        understood = " · ".join(intent["keywords"][:4] + intent["colors"]) or "unclear"
        if intent["max_price"]:
            understood += f" · max ${intent['max_price']:g}"

        if responses:
            products = []
            for r in responses:
                products.extend((r.response or {}).get("result", {}).get("products", []))
            ids = [p["id"] for p in products[:5]]
            return _call("submit_results", {"product_ids": ids, "understood_as": understood,
                                            **({"max_price": intent["max_price"]} if intent["max_price"] else {})},
                         prompt_chars)
        if not intent["keywords"] and not intent["colors"]:
            return _call("submit_results", {"product_ids": [], "understood_as": "unclear"}, prompt_chars)
        args = {"keywords": intent["keywords"], "colors": intent["colors"]}
        if intent["max_price"]:
            args["max_price"] = intent["max_price"]
        return _call("search_catalog", args, prompt_chars)


def make_model(catalog):
    provider = os.environ.get("MODEL_PROVIDER", "gemini").lower()
    if provider == "fake":
        return FakeModel(catalog)
    return GeminiModel(
        model=os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        project=os.environ.get("GOOGLE_CLOUD_PROJECT"),
        location=os.environ.get("GOOGLE_CLOUD_LOCATION", "global"),
        api_key=os.environ.get("GEMINI_API_KEY"),
    )
