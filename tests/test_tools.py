from search_agent.tools import ToolSession, validate


def test_search_catalog_ranks_name_matches_and_colors(catalog, by_name):
    s = ToolSession(catalog)
    out = s.search_catalog(keywords=["dress"], colors=["red"], max_price=80)
    names = [p["name"] for p in out["products"]]
    assert names[0] == "Red Wrap Midi Dress"
    assert all(p["price_usd"] <= 80 for p in out["products"])
    assert by_name["Red Wrap Midi Dress"].id in s.seen_ids


def test_search_catalog_uses_synonyms(catalog):
    out = ToolSession(catalog).search_catalog(keywords=["pants"], colors=[])
    assert "Wide-Leg Linen Trousers" in [p["name"] for p in out["products"]]


def test_get_product_unknown_id(catalog):
    assert "error" in ToolSession(catalog).get_product("NOPE")


def test_validate_drops_made_up_unseen_duplicate_and_over_budget(catalog, by_name):
    red = by_name["Red Wrap Midi Dress"]
    coat = by_name["Wool Winter Coat"]
    unseen = by_name["Mug"]
    kept, dropped = validate(
        [red.id, "INVENTED01", red.id, coat.id, unseen.id],
        catalog,
        seen_ids={red.id, coat.id},
        max_price=80,
    )
    assert [p.id for p in kept] == [red.id]
    assert set(dropped) == {"INVENTED01", red.id, coat.id, unseen.id}
