from types import SimpleNamespace

import pytest

from custom_components.jura import scan
from custom_components.jura.core.bar import Bar
from custom_components.jura.scan import ScanError, clean, find_json, pick_ai

BAG = {
    "is_coffee": True,
    "name": "Guji Natural",
    "roaster": "Example Roasters",
    "roast": "light",
    "origin": "Guji",
    "origin_words": "Grown in Guji, Ethiopia",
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


FOUND = {
    "origin": "South America",
    "origin_words": "from South America",
    "places": [{"name": "South America", "country": "Brazil", "lat": -15, "lon": -60}],
    "notes": "Almond, caramel",
    "roaster_text": "A grocery chain.",
    "page_url": "https://www.example.com/joe",
    "stars": 4.26,
    "stars_count": 12,
    "stars_url": "https://shop.example.com/joe",
    "reviews": [
        {"site": "A", "url": "https://a.example.com", "score": "2 of 8", "says": "Good"},
        {"site": "B", "url": "javascript:x", "score": "", "says": ""},
        "nonsense",
    ],
    "summary": "They like it.",
}


def test_clean_check():
    found = scan.clean_check(FOUND)
    assert found["places"][0]["wide"] and found["places"][0]["c"] == ""
    assert found["reviews"]["stars"] == 4.3 and found["reviews"]["count"] == 12
    assert [r["site"] for r in found["reviews"]["list"]] == ["A"]
    # a rating without a page or a count is no rating, a summary without reviews no summary
    for change in ({"stars_url": ""}, {"stars_count": 0}, {"stars": 80}, {"stars": "x"}):
        assert scan.clean_check(FOUND | change)["reviews"]["stars"] == 0
    assert scan.clean_check(FOUND | {"reviews": None})["reviews"]["text"] == ""
    assert scan.clean_check({})["from"] == ""


def test_only_wide_areas_are_wide():
    def wide(name):
        return "wide" in scan._places([{"name": name, "lat": 1, "lon": 1}])[0]

    assert wide("Central and South America") and wide("East Africa")
    assert not wide("Guji") and not wide("South Minas") and not wide("South Sudan")


def test_second_look_keeps_the_label():
    bar = Bar()
    label = clean(BAG | {"notes": "Peach", "origin": "Guji", "guessed": ""})
    bag = bar.shelve(bar.draft(label)["id"])
    bar.checked(bag, scan.clean_check(FOUND))
    assert (bag["from"], bag["notes"]) == ("Guji", "Peach")
    guess = clean(BAG | {"notes": "Citrus", "origin": "", "places": [], "guessed": "notes"})
    bag = bar.draft(guess)
    bar.checked(bag, scan.clean_check(FOUND))
    assert (bag["from"], bag["notes"], bag["guessed"]) == ("South America", "Almond, caramel", [])
    assert bag["url"] == "https://www.example.com/joe" and bag["checked"]
    assert len(bar.data["bags"]) == 1  # looking it up does not put it on the shelf


def test_claude_takes_the_second_form():
    fields = [*scan.CHECKED.values()]
    fields += scan.CHECKED["reviews"]["selector"]["object"]["fields"].values()
    assert all(field["required"] for field in fields)
    assert "- reviews: " in scan._in_words(scan.CHECKED)


def test_corners():
    assert scan._corners("20,10 80,12 78,95 22,94") == [20, 10, 80, 12, 78, 95, 22, 94]
    assert scan._corners("0.2,0.1 0.8,0.1 0.8,0.9 0.2,0.9")[0] == 20
    for bad in ("", "1,2,3", "80,10 20,10 20,90 80,90", "1,1 5,1 5,5 1,5", "9,9 9,9 9,9 900,9"):
        assert scan._corners(bad) is None


def test_an_address_is_no_origin():
    lion = BAG | {
        "name": "Vanilla Macadamia",
        "origin": "Hawaii",
        "places": [{"name": "Hawaii", "country": "United States", "lat": 20, "lon": -156}],
    }
    for words in ("", "Hawaii Coffee Company, Honolulu, Hawaii 96817"):
        bag = clean(lion | {"origin_words": words})
        assert (bag["from"], bag["places"]) == ("", [])
        found = scan.clean_check(lion | {"origin_words": words})
        assert (found["from"], found["places"]) == ("", [])
    assert clean(lion | {"origin_words": "100% Kona coffee"})["from"] == "Hawaii"


@pytest.mark.parametrize(
    ("name", "roast"),
    [
        ("Joe Medium Roast", 2),
        ("Light Medium Roast", 1),
        ("House Medium-Dark Roast", 3),
        ("Dark Roast", 4),
    ],
)
def test_roast_in_the_name_is_no_guess(name, roast):
    bag = clean(BAG | {"name": name})
    assert (bag["roast"], bag["guessed"]) == (roast, ["notes"])


def test_sentences_about_the_page_go():
    text = "Its product page describes it as festive. It tastes of cinnamon. Fun!"
    assert clean(BAG | {"about": text})["about"] == "It tastes of cinnamon. Fun!"
    assert len(scan._prose("Many words here. " * 80)) <= 600


def test_dates_on_the_bag():
    bag = clean(BAG | {"roasted_on": "2026-12-01", "best_by": "2027-13-01"})
    assert (bag["roasted"], bag["best"]) == ("2026-12-01", "")


def test_typed_bag_learns_its_facts():
    bar = Bar()
    bag = bar.draft(scan.typed("Feliz Navidad", "Santa Cruz Coffee"))
    more = {
        "roast": "dark",
        "flavored": True,
        "about": "A holiday blend.",
        "roaster_city": "Santa Cruz",
        "roaster_lat": 36.97,
        "roaster_lon": -122.03,
    }
    bar.checked(bag, scan.clean_check(FOUND | more | {"page_url": ""}))
    assert (bag["roast"], bag["flavored"]) == (2, False)  # no page, no facts
    bar.checked(bag, scan.clean_check(FOUND | more))
    assert (bag["roast"], bag["flavored"], bag["guessed"]) == (4, True, [])
    assert bag["about"] == "A holiday blend." and bag["maker"]["at"]["lat"] == 36.97
    assert scan.typed("Joe Dark Roast", "")["guessed"] == ["flavored", "decaf"]
