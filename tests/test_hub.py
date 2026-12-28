from types import SimpleNamespace

from custom_components.jura.core.bar import Bar
from custom_components.jura.hub import Hub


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
