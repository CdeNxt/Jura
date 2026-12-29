import asyncio
from types import SimpleNamespace

import pytest

from custom_components.jura.core.bar import Bar
from custom_components.jura.hub import Hub


@pytest.fixture(autouse=True)
def no_artist(monkeypatch):
    monkeypatch.setattr("custom_components.jura.hub.find_artist", lambda hass: None)


def test_screens_hear_of_changes_inside_a_bag(monkeypatch):
    monkeypatch.setattr("custom_components.jura.hub.Store", lambda *args: None)
    hub = Hub(SimpleNamespace())
    hub.store = SimpleNamespace(async_delay_save=lambda *args: None)
    hub.bar = Bar(None)
    hub.bar.on_change = hub._bar_changed
    told = []
    hub.listeners.append(lambda state: told.append(state))

    bag = hub.bar.add_bag({"n": "Guji", "roast": 0})
    seen = len(told)
    hub.bar.change_bag(bag["id"], {"roast": 2})
    assert len(told) == seen + 1

    hub.changed()  # nothing new, nobody is told
    assert len(told) == seen + 1


def test_demo(monkeypatch):
    monkeypatch.setattr("custom_components.jura.hub.Store", lambda *args: None)
    monkeypatch.setattr("custom_components.jura.hub.limits", lambda products: {})
    stopped = []

    def fake_device(name):
        async def stop():
            stopped.append(name)

        return SimpleNamespace(
            products=[],
            model=name,
            connected=True,
            active_alerts={},
            seen_ready=False,
            status={"block": None, "wait": None, "ready": True},
            statistics={"total_products": None, "product_counts": {}},
            client=SimpleNamespace(async_stop=stop),
            register_update=lambda *args: None,
            register_alert_update=lambda *args: None,
            register_statistics_update=lambda *args: None,
        )

    async def make_demo():
        return fake_device("demo"), object()

    async def run():
        hub = Hub(SimpleNamespace())
        hub.store = SimpleNamespace(async_delay_save=lambda *args: None)
        hub.make_demo = make_demo
        assert hub.demo() == {"on": False, "can": True}

        await hub.set_demo(True)
        assert hub.demo() == {"on": True, "can": True}
        assert hub.bar.data["demo"] and hub.machine()["practice"]
        hub.bar.data["cups"].append({"t": 1})

        await hub.set_demo(False)
        assert hub.machine() == {"state": "none"}
        assert not hub.bar.data["demo"] and not hub.bar.data["cups"]
        assert stopped == ["demo"]

        # never instead of a machine that was added
        hub.attach("entry", fake_device("real"))
        assert hub.demo() == {"on": False, "can": False}
        await hub.set_demo(True)
        await hub.set_demo(False)
        assert hub.device.model == "real" and stopped == ["demo"]

    asyncio.run(run())


def test_labels_go_with_their_bags(monkeypatch):
    monkeypatch.setattr("custom_components.jura.hub.Store", lambda *args: None)
    hub = Hub(SimpleNamespace())
    hub.store = hub.label_store = SimpleNamespace(async_delay_save=lambda *args: None)
    bag = hub.bar.add_bag({"n": "Joe"})
    hub.keep_label(bag, "abc")
    more = hub.bar.again(bag["id"])
    hub.bar.remove_bag(bag["id"])
    old = more["pic"]
    hub.keep_label(more, "new")
    assert more["pic"] != old and hub.labels[more["pic"]] == "new"
    more["pic"], hub.labels = old, {old: "abc"}
    hub.keep_label({}, None)
    assert hub.labels == {more["pic"]: "abc"}
    hub.bar.remove_bag(more["id"])
    hub.keep_label({}, None)
    assert hub.labels == {}
