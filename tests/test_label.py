import asyncio
import base64
import json
from types import SimpleNamespace

import pytest

from custom_components.jura import label
from custom_components.jura.core.bar import Bar
from custom_components.jura.label import (
    clean_check,
    clean_marks,
    clean_recipe,
    draw,
    view,
)
from custom_components.jura.scan import ScanError

SIDE = [[10, 10], [90, 12]]
MARKS = {
    "sides": {"top": SIDE, "right": SIDE, "bottom": SIDE, "left": SIDE},
    "lines": [
        {"d": "h", "p": SIDE},
        {"d": "x", "p": SIDE},
        {"d": "v", "p": [[1, 2]]},
        3,
    ],
    "covered": [[[1, 1], [2, 2], [3, 1]], [[1, 1]]],
}
RECIPE = {
    "inks": {"black": "#231F20", "cream": "#f7f2e8", "bad": "red", "x;y": "#000000"},
    "view": [40, -158, 500, 9],
    "fix": [[1, 2, 3, 4], [1, 2], ["a", 1, 2, 3]],
    "svg": "<rect width='600' height='1317' fill='#f7f2e8'/>",
}
PHOTO = base64.b64encode(b"\xff\xd8photo").decode()


def test_marks():
    marks = clean_marks(MARKS)
    assert marks["lines"] == [{"d": "h", "p": SIDE}] and len(marks["covered"]) == 1
    with pytest.raises(ValueError):
        clean_marks({"sides": {**MARKS["sides"], "left": [[1, 200], [2, 2]]}})
    with pytest.raises(ValueError):
        clean_marks({"sides": "none"})


def test_view():
    assert view(1317) == [0, 0, 600, 1317]
    assert view(1000) == [0, -158, 600, 1317]
    assert view(1393) == [-18, 0, 635, 1393]


def test_recipe():
    recipe = clean_recipe(RECIPE)
    assert recipe["inks"] == {"black": "#231f20", "cream": "#f7f2e8"}
    assert recipe["view"] == [0, 0, 600, 1317] and recipe["fix"] == [[1, 2, 3, 4]]
    for bad in ({"inks": {}}, {"svg": ""}, {"svg": "x" * 30_000}, {"svg": 5}):
        with pytest.raises(ValueError):
            clean_recipe(RECIPE | bad)
    assert clean_check({"good": True, "recipe": None}) == {"good": True}
    assert clean_check({"good": False, "recipe": RECIPE})["recipe"] == recipe
    with pytest.raises(ValueError):
        clean_check({"good": False, "recipe": None})


def test_draw(monkeypatch, tmp_path):
    answers, asked = [], []

    async def call(domain, service, data, **kwargs):
        files = list(tmp_path.iterdir())
        asked.append((data["instructions"], len(files)))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"data": "Here it is:\n" + json.dumps(answer)}

    async def job(f):
        f()

    hass = SimpleNamespace(
        services=SimpleNamespace(async_call=call),
        config=SimpleNamespace(media_dirs={"local": str(tmp_path)}),
        async_add_executor_job=job,
    )
    monkeypatch.setattr(label, "find_artist", lambda hass: "ai_task.label_artist")
    label._steps.clear()

    async def run():
        answers[:] = [MARKS, RECIPE, {"good": True}, TimeoutError()]
        assert (await draw(hass, "marks", [PHOTO], {}))["sides"]["top"] == SIDE
        recipe = await draw(hass, "recipe", [PHOTO, PHOTO], {"height": 979})
        assert await draw(hass, "check", [PHOTO, PHOTO], {"recipe": recipe}) == {
            "good": True
        }
        assert [n for _, n in asked] == [1, 2, 2]
        assert "height here is 979" in asked[1][0] and "#231f20" in asked[2][0]
        with pytest.raises(ScanError):  # and it isn't tried again by itself
            await draw(hass, "marks", [PHOTO], {})
        with pytest.raises(ScanError):
            await draw(hass, "recipe", [PHOTO], {})
        with pytest.raises(ScanError):
            await draw(hass, "marks", ["AAAA"], {})
        assert len(asked) == 4 and not list(tmp_path.iterdir())
        answers[:] = [MARKS] * 40
        with pytest.raises(ScanError, match="hour"):
            for _ in range(40):
                await draw(hass, "marks", [PHOTO], {})
        assert len(asked) == label.MAX_STEPS
        monkeypatch.setattr(label, "find_artist", lambda hass: None)
        with pytest.raises(ScanError, match="No AI"):
            await draw(hass, "marks", [PHOTO], {})

    asyncio.run(run())
    label._steps.clear()


def test_a_label_is_drawn_once_per_coffee():
    bar = Bar(None)
    old = bar.add_bag({"n": "Joe", "by": "Example", "pic": "photo"})
    bag = bar.add_bag({"n": "Joe", "by": "Example"})
    other = bar.add_bag({"n": "Guji", "by": "Example"})
    bar.set_label(bag, "a")
    assert old["pic"] == bag["pic"] == "a" and "pic" not in other
    bar.set_label(bag, "b")  # only this bag gets another one
    assert (old["pic"], bag["pic"]) == ("a", "b")
    new = bar.add_bag({"n": "Joe", "by": "Example"})
    assert new["pic"] == "b" and new["printed"]


def test_plain_label():
    bar = Bar(None)
    bag = bar.add_bag({"n": "Guji", "by": "Example"})
    bar.set_label(bag, "a")
    second = bar.again(bag["id"])
    assert second["printed"] and second["pic"] == "a"
    bar.plain_label(second["id"])
    assert not any(b.get("pic") or b.get("printed") for b in bar.data["bags"])
