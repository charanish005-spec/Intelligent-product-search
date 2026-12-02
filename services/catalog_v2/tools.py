"""Catalog tools the v2 agent can call, and the check that keeps answers grounded."""
from __future__ import annotations

from dataclasses import dataclass, field

from ipsearch.catalog import Product
from ipsearch.textmatch import expand, tokens

MAX_CANDIDATES = 15

# JSON-schema style declarations handed to Gemini.
DECLARATIONS = [
    {
        "name": "search_catalog",
        "description": (
            "Search the store's product catalog. Use plain, correctly spelled shopping words. "
            "Returns up to 15 matching products, best first, with id, name, description, price and categories."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Product types, materials or styles, e.g. ['dress', 'linen']. Include likely product types for an occasion.",
                },
                "colors": {"type": "array", "items": {"type": "string"}, "description": "Colors the shopper asked for."},
                "max_price": {"type": "number", "description": "Highest acceptable price in USD."},
                "min_price": {"type": "number", "description": "Lowest acceptable price in USD."},
            },
            "required": ["keywords"],
        },
    },
    {
        "name": "get_product",
        "description": "Look up one product by its id to read its full details.",
        "parameters": {
            "type": "object",
            "properties": {"product_id": {"type": "string"}},
            "required": ["product_id"],
        },
    },
    {
        "name": "submit_results",
        "description": (
            "Finish the search. Give the ids of the products that best match what the shopper meant, best first. "
            "Only use ids returned by search_catalog or get_product. Give an empty list if the request is too unclear "
            "or nothing in the catalog fits."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "product_ids": {"type": "array", "items": {"type": "string"}},
                "understood_as": {
                    "type": "string",
                    "description": "Short summary of how the query was understood, e.g. 'dresses · red · summer wedding · max $80'.",
                },
                "max_price": {"type": "number", "description": "Budget limit the shopper gave, if any."},
            },
            "required": ["product_ids", "understood_as"],
        },
    },
]


def _summary(p: Product) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "price_usd": p.price_usd,
        "categories": list(p.categories),
    }


@dataclass
class ToolSession:
    """Runs tool calls for one search and remembers which ids the model has seen."""

    catalog: object
    seen_ids: set[str] = field(default_factory=set)
    calls: list[dict] = field(default_factory=list)

    def run(self, name: str, args: dict) -> dict:
        args = dict(args or {})
        if name == "search_catalog":
            out = self.search_catalog(
                keywords=args.get("keywords") or [],
                colors=args.get("colors") or [],
                max_price=args.get("max_price"),
                min_price=args.get("min_price"),
            )
        elif name == "get_product":
            out = self.get_product(str(args.get("product_id", "")))
        else:
            out = {"error": f"unknown tool {name}"}
        self.calls.append({"tool": name, "args": args})
        return out

    def search_catalog(self, keywords, colors, max_price=None, min_price=None) -> dict:
        products = self.catalog.list_products()
        if max_price is not None:
            products = [p for p in products if p.price_usd <= float(max_price)]
        if min_price is not None:
            products = [p for p in products if p.price_usd >= float(min_price)]

        term_sets = [expand(k) for k in keywords if str(k).strip()]
        color_sets = [expand(c) for c in colors if str(c).strip()]
        scored = []
        for p in products:
            name_t = set(tokens(p.name))
            cat_t = set(tokens(" ".join(p.categories)))
            desc_t = set(tokens(p.description))
            score = 0.0
            for terms in term_sets:
                if terms & name_t:
                    score += 3
                elif terms & cat_t:
                    score += 2
                elif terms & desc_t:
                    score += 1
            for terms in color_sets:
                if terms & name_t:
                    score += 3
                elif terms & desc_t:
                    score += 1
            if score > 0 or not (term_sets or color_sets):
                scored.append((score, -p.price_usd, p))
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        top = [p for _, _, p in scored[:MAX_CANDIDATES]]
        self.seen_ids.update(p.id for p in top)
        return {"count": len(top), "products": [_summary(p) for p in top]}

    def get_product(self, product_id: str) -> dict:
        p = self.catalog.get(product_id)
        if not p:
            return {"error": f"no product with id {product_id}"}
        self.seen_ids.add(p.id)
        return {"product": _summary(p)}


def validate(product_ids, catalog, seen_ids: set[str], max_price=None, limit: int = 10):
    """Keep only ids that exist in the catalog AND that a tool actually returned in
    this search, within budget, without duplicates. Returns (kept, dropped)."""
    kept: list[Product] = []
    dropped: list[str] = []
    used: set[str] = set()
    for pid in product_ids or []:
        pid = str(pid)
        p = catalog.get(pid)
        ok = p is not None and pid in seen_ids and pid not in used
        if ok and max_price is not None and p.price_usd > float(max_price) + 1e-9:
            ok = False
        if ok and len(kept) < limit:
            kept.append(p)
            used.add(pid)
        elif not ok:
            dropped.append(pid)
    return kept, dropped
