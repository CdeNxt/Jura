from types import SimpleNamespace

import pytest

from custom_components.jura.scan import ScanError, clean, pick_ai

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


def test_pick_ai():
    assert pick_ai(ai_hass(None, b=3, a=3)) == "ai_task.a"
    assert pick_ai(ai_hass("ai_task.b", b=3, a=3)) == "ai_task.b"
    # the default can't look at pictures
    assert pick_ai(ai_hass("ai_task.b", b=1, a=3)) == "ai_task.a"
    assert pick_ai(ai_hass(None, a=1)) is None
