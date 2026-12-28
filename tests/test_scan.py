from types import SimpleNamespace

import pytest

from custom_components.jura import scan
from custom_components.jura.scan import ScanError, clean, find_json, pick_ai

BAG = {
    "is_coffee": True,
    "name": "Guji Natural",
    "roaster": "Example Roasters",
    "roast": "light",
    "places": [{"name": "Guji", "country": "Ethiopia", "lat": 5.8, "lon": 39}],
    "found_online": True,
    "source_url": "https://www.example.com/guji",
    "guessed": "roast, notes",
}


def test_clean():
    bag = clean(BAG)
    assert (bag["n"], bag["roast"], bag["found"]) == ("Guji Natural", 0, True)
    assert bag["guessed"] == ["roast", "notes"]
    assert bag["places"][0]["lat"] == 5.8


def test_clean_drops_what_it_cannot_trust():
    bag = clean(
        BAG
        | {
            "source_url": "javascript:alert(1)",
            "roast": "burnt",
            "bag_color": "red;}",
            "roasted_on": "last week",
            "places": [{"name": "Nowhere", "lat": 0, "lon": 0}, "x"],
        }
    )
    assert (bag["url"], bag["found"], bag["roast"]) == ("", False, 2)
    assert (bag["bag"], bag["roasted"], bag["places"]) == ("#2f4a47", "", [])


@pytest.mark.parametrize("data", [{}, None, {"is_coffee": False, "name": "Cat"}])
def test_not_a_bag(data):
    with pytest.raises(ScanError):
        clean(data)


def ai_hass(default, **features):
    states = [
        SimpleNamespace(
            entity_id=f"ai_task.{name}",
            state="unknown",
            attributes={"supported_features": value},
        )
        for name, value in features.items()
    ]
    return SimpleNamespace(
        states=SimpleNamespace(async_all=lambda domain: states),
        data={"ai_task_preferences": SimpleNamespace(gen_data_entity_id=default)},
    )


def test_find_json():
    assert find_json({"a": 1}) == {"a": 1}
    assert find_json('Let me look {that} up.\n```json\n{"a": {"b": 2}}\n```') == {"a": {"b": 2}}
    assert find_json('{"a": 1} Better: {"a": 2}') == {"a": 2}
    for nothing in ("I can't", "", None, "{"):
        with pytest.raises(ValueError):
            find_json(nothing)


def test_claude_takes_the_form():
    """Claude refuses a form with more than 24 optional fields."""

    def fields(form):
        for field in form.values():
            yield field
            yield from fields(field["selector"].get("object", {}).get("fields", {}))

    assert all(field["required"] for field in fields(scan.STRUCTURE))
    words = scan._in_words()
    assert all(f"- {key}: " in words for key in scan.STRUCTURE)


def test_what_harms_the_grinder():
    bag = clean(BAG | {"form": "ground", "flavored": True, "decaf": True})
    assert (bag["form"], bag["flavored"], bag["decaf"]) == ("ground", True, True)
    bag = clean(BAG | {"form": "unclear", "flavored": "no"})
    assert (bag["form"], bag["flavored"], bag["decaf"]) == ("", False, False)


def test_an_ai_that_searches_comes_first(monkeypatch):
    monkeypatch.setattr(scan, "searches", lambda hass, entity_id: entity_id[-1] == "c")
    assert pick_ai(ai_hass(None, a=3, b=3, c=3)) == "ai_task.c"
    assert pick_ai(ai_hass("ai_task.a", a=3, b=3, c=3)) == "ai_task.c"
    assert pick_ai(ai_hass("ai_task.a", a=3, c=1)) == "ai_task.a"


def test_pick_ai(monkeypatch):
    monkeypatch.setattr(scan, "searches", lambda hass, entity_id: False)
    assert pick_ai(ai_hass(None, b=3, a=3)) == "ai_task.a"
    assert pick_ai(ai_hass("ai_task.b", b=3, a=3)) == "ai_task.b"
    # the default can't look at pictures
    assert pick_ai(ai_hass("ai_task.b", b=1, a=3)) == "ai_task.a"
    assert pick_ai(ai_hass(None, a=1)) is None


def test_searches(monkeypatch):
    entities = {"ai_task.a": SimpleNamespace(config_entry_id="e", config_subentry_id="s")}
    entry = SimpleNamespace(subentries={"s": SimpleNamespace(data={"web_search": True})})
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_get_entry={"e": entry}.get)
    )
    registry = SimpleNamespace(async_get=entities.get)
    monkeypatch.setattr(scan.er, "async_get", lambda hass: registry)
    assert scan.searches(hass, "ai_task.a")
    assert not scan.searches(hass, "ai_task.b")
    entry.subentries["s"].data = {}
    assert not scan.searches(hass, "ai_task.a")
    entities["ai_task.a"].config_entry_id = None
    assert not scan.searches(hass, "ai_task.a")
