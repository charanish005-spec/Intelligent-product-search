"""The v2 agent loop behind SearchProducts: interpret → call catalog tools → select → check."""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field

from google.genai import types

from .tools import DECLARATIONS, ToolSession, validate

SYSTEM_PROMPT = """You are the product search engine for an online fashion boutique.
A shopper typed a search query. It may be vague, describe an occasion or a budget, or contain typos.

1. Work out what the shopper means: fix typos, and identify product types, colors, occasion and budget.
   For an occasion, think of the product types that suit it (e.g. "beach wedding" -> dress, sandals).
2. Call search_catalog ONCE with correctly spelled keywords (include every product type that could fit),
   colors, and a max_price if a budget was given.
3. Then call submit_results with the ids of the products that best fit, best first (at most {limit}).
   Only use ids that a tool returned. Respect the budget.
   If the query is too unclear to act on, or nothing fits, submit an empty list. Never guess unrelated products.
"""

log = logging.getLogger("productcatalog-v2")

MAX_MODEL_CALLS = int(os.environ.get("MAX_MODEL_CALLS", "3"))
# How many rounds of catalog tool calls the model gets before it must submit.
# 1 means: one search, then answer, so a normal search costs exactly 2 model calls.
SEARCH_ROUNDS = int(os.environ.get("SEARCH_ROUNDS", "1"))
PRICE_IN_PER_M = float(os.environ.get("PRICE_INPUT_PER_M", "0.25"))
PRICE_OUT_PER_M = float(os.environ.get("PRICE_OUTPUT_PER_M", "1.50"))


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    model_calls: int = 0

    def add(self, meta) -> None:
        self.model_calls += 1
        if not meta:
            return
        self.input_tokens += (meta.prompt_token_count or 0) + (meta.tool_use_prompt_token_count or 0)
        self.output_tokens += (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)

    @property
    def cost_usd(self) -> float:
        return round(self.input_tokens / 1e6 * PRICE_IN_PER_M + self.output_tokens / 1e6 * PRICE_OUT_PER_M, 6)


@dataclass
class AgentResult:
    products: list
    understood_as: str
    dropped_ids: list[str]
    usage: Usage
    tool_calls: list[dict] = field(default_factory=list)
    error: str | None = None
    latency_s: float = 0.0

    def to_dict(self) -> dict:
        return {
            "results": [p.to_dict() for p in self.products],
            "understood_as": self.understood_as,
            "dropped_ids": self.dropped_ids,
            "tool_calls": self.tool_calls,
            "usage": {
                "input_tokens": self.usage.input_tokens,
                "output_tokens": self.usage.output_tokens,
                "model_calls": self.usage.model_calls,
            },
            "cost_usd": self.usage.cost_usd,
            "error": self.error,
            "latency_s": round(self.latency_s, 3),
        }


class SearchAgent:
    def __init__(self, model, catalog):
        self.model = model
        self.catalog = catalog
        self.tool = types.Tool(function_declarations=[types.FunctionDeclaration(**d) for d in DECLARATIONS])

    def _config(self, limit: int, final_step: bool) -> types.GenerateContentConfig:
        allowed = ["submit_results"] if final_step else None
        return types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT.format(limit=limit),
            tools=[self.tool],
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="ANY", allowed_function_names=allowed)
            ),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=types.ThinkingConfig(thinking_level=os.environ.get("THINKING_LEVEL", "MINIMAL")),
        )

    def run(self, query: str, limit: int = 10) -> AgentResult:
        started = time.monotonic()
        session = ToolSession(self.catalog)
        usage = Usage()
        contents = [types.Content(role="user", parts=[types.Part(text=f"Shopper query: {query}")])]
        final_args = None

        for step in range(MAX_MODEL_CALLS):
            must_submit = step >= SEARCH_ROUNDS or step == MAX_MODEL_CALLS - 1
            t0 = time.monotonic()
            resp = self.model.generate(contents, self._config(limit, final_step=must_submit))
            usage.add(resp.usage_metadata)
            log.info("model call %d took %.2fs (must_submit=%s, calls=%s)", step + 1, time.monotonic() - t0,
                     must_submit, [c.name for c in (resp.function_calls or [])])
            calls = resp.function_calls or []
            if not calls:
                break
            # Keep the model turn exactly as returned (it may carry thought signatures).
            contents.append(resp.candidates[0].content)
            parts = []
            for call in calls:
                if call.name == "submit_results":
                    final_args = dict(call.args or {})
                    continue
                result = session.run(call.name, dict(call.args or {}))
                parts.append(types.Part(function_response=types.FunctionResponse(
                    id=call.id, name=call.name, response={"result": result})))
            if final_args is not None:
                break
            contents.append(types.Content(role="user", parts=parts))

        if final_args is None:
            return AgentResult([], "", [], usage, session.calls, error="model did not submit results",
                               latency_s=time.monotonic() - started)

        kept, dropped = validate(
            final_args.get("product_ids", []),
            self.catalog,
            session.seen_ids,
            max_price=final_args.get("max_price"),
            limit=limit,
        )
        return AgentResult(kept, str(final_args.get("understood_as", "")), dropped, usage, session.calls,
                           latency_s=time.monotonic() - started)
