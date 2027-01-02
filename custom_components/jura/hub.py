"""Joins the machine, the drinks being made and what the bar remembers."""

import asyncio
import logging
import time
import uuid
from collections import deque
from copy import deepcopy
from typing import Callable

from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .core import DOMAIN
from .core.bar import Bar
from .core.brew import Brew, Brewer, RecipeError, limits
from .core.device import Device
from .core.practice import ADDRESS
from .label import find_artist

_LOGGER = logging.getLogger(__name__)

DATA_HUB = f"{DOMAIN}_hub"
WATCH_SECONDS = 5  # how often to look at the machine while a screen shows the bar
DEMO = "demo"  # stands where the id of a config entry does
RESULT_SECONDS = 900  # how long a finished drink stays on the screens


class Hub:
    """One coffee bar for the whole house, whatever the number of screens."""

    def __init__(self, hass: HomeAssistant):
        self.hass = hass
        self.store: Store = Store(hass, 1, "jura.bar")
        self.label_store: Store = Store(hass, 1, "jura.bar_labels")
        self.labels: dict[str, str] = {}  # labels of the bags as base64
        self.bar = Bar()
        self.entry_id: str | None = None
        self.device: Device | None = None
        self.brewer: Brewer | None = None
        self.practice = None
        self.real: tuple | None = None  # the machine that was added: id, device, brewer
        self.make_demo: Callable | None = None
        self._demo_lock = asyncio.Lock()
        self._switch_lock = asyncio.Lock()
        self.scanner: str | None = None  # AI Task that reads the bags
        self.checking: set[str] = set()  # bags that are being looked up
        self.listeners: list[Callable] = []
        self.traces: deque = deque(maxlen=5)
        self._watch: asyncio.Task | None = None
        self._told: dict | None = None

    async def async_load(self) -> None:
        self.bar = Bar(await self.store.async_load())
        self.bar.on_change = self._bar_changed
        self.labels = await self.label_store.async_load() or {}

    @callback
    def keep_label(self, bag: dict, label: str | None) -> None:
        """Store the picture of a bag, and drop those no bag uses any more."""
        if label:
            pic = uuid.uuid4().hex[:8]
            self.labels[pic] = label
            self.bar.set_label(bag, pic)
            self._bar_changed()
        used = self.bar.labels_used()
        if label or len(used) < len(self.labels):
            self.labels = {k: v for k, v in self.labels.items() if k in used}
            self.label_store.async_delay_save(lambda: self.labels, 2)

    # ---- machine ----

    def attach(self, entry_id: str, device: Device, practice=None) -> None:
        """A real machine takes over from the pretend one, the demo from any."""
        if self.real and practice and entry_id != DEMO:
            return
        if self.brewer and self.brewer.task:
            self.brewer.task.cancel()
        brewer = Brewer(device, self.changed, self._brew_ended)
        if not practice:
            self.real = entry_id, device, brewer
        device.hold = lambda: brewer.busy
        device.register_update("connection", self.changed)
        device.register_alert_update(self.changed)
        device.register_statistics_update(lambda: self._counted(device))
        self._use(entry_id, device, brewer, practice)

    def _use(self, entry_id: str, device: Device, brewer: Brewer, practice) -> None:
        self.entry_id, self.device, self.practice = entry_id, device, practice
        self.brewer = brewer
        self.bar.begin(practice is not None)
        self.changed()

    async def detach(self, entry_id: str) -> None:
        if self.real and entry_id == self.real[0]:
            self.real = None
        if entry_id != self.entry_id:
            return
        await self.brewer.async_shutdown()
        self.entry_id = self.device = self.brewer = self.practice = None
        if self.real:  # it was there all along, behind the demo
            self._use(*self.real, None)
            self._counted(self.device)
        self.changed()

    async def switch_demo(self, on: bool) -> None:
        """The switch on the screens. Without a real machine, a practice machine
        that was added in Home Assistant is the demo, so the switch enables or
        disables that."""
        entry = next(
            (
                e
                for e in self.hass.config_entries.async_entries(DOMAIN)
                if e.data["mac"] == ADDRESS
            ),
            None,
        )
        if not entry or self.real or self.entry_id == DEMO:
            await self.set_demo(on)
            return
        async with self._switch_lock:
            await self.hass.config_entries.async_set_disabled_by(
                entry.entry_id, None if on else ConfigEntryDisabler.USER
            )
        if not self.device:
            self.bar.begin(False)

    async def set_demo(self, on: bool) -> None:
        """A pretend machine without adding one in Home Assistant.

        A real machine stays connected meanwhile, but no drink reaches it.
        """
        async with self._demo_lock:
            if on and self.demo()["can"] and not self.practice:
                before = self.device
                device, practice = await self.make_demo()
                if self.device is not before or not self.demo()["can"]:
                    await device.client.async_stop()
                    return
                self.bar.set_demo(True)
                self.attach(DEMO, device, practice)
            elif not on:
                if self.entry_id == DEMO:
                    device = self.device
                    await self.detach(DEMO)
                    await device.client.async_stop()
                    if not self.device:
                        self.bar.begin(False)
                self.bar.set_demo(False)

    def demo(self) -> dict:
        """on: the demo runs. can: it may be switched, so not while a real drink
        is being made."""
        on = self.practice is not None
        return {"on": on, "can": on or not (self.brewer and self.brewer.busy)}

    def _counted(self, device: Device) -> None:
        if device is self.device:
            self.bar.log_counts(device.statistics["product_counts"])

    # ---- making drinks ----

    def make(self, brew_id: str, drink: dict) -> Brew:
        if not self.device:
            raise RecipeError("No coffee machine is set up yet.")
        if not self.device.connected:
            raise RecipeError("The coffee machine is off or out of reach.")
        return self.brewer.start(brew_id, drink, self.bar.data["pace"])

    def _brew_ended(self, brew: Brew) -> None:
        self.traces.append(
            {
                "at": brew.begun,
                "steps": brew.drink["s"],
                "products": [c.name for c in brew.commands],
                "expected": [round(c.seconds, 1) for c in brew.commands],
                "end": brew.phase,
                "text": brew.text,
                "status": brew.trace,
            }
        )
        self.bar.log_brew(brew.id, brew.drink, brew.done, brew.products)
        for kind, factor in brew.paces:
            self.bar.learn_pace(kind, factor)
        self.changed()

    # ---- screens ----

    @callback
    def listen(self, listener: Callable) -> Callable:
        self.listeners.append(listener)
        if not self._watch:
            self._watch = self.hass.async_create_background_task(
                self._look(), "jura bar"
            )

        @callback
        def stop():
            if listener in self.listeners:
                self.listeners.remove(listener)
            if not self.listeners and self._watch:
                self._watch.cancel()
                self._watch = None

        return stop

    async def _look(self) -> None:
        """Fresh status every few seconds, only while somebody is looking."""
        while True:
            device = self.device
            if device and not self.brewer.busy and device.in_range():
                try:
                    await device.read_status()
                    self.changed()
                except Exception as e:
                    _LOGGER.debug("status", exc_info=e)
            await asyncio.sleep(WATCH_SECONDS)

    def machine(self) -> dict:
        if not (device := self.device):
            return {"state": "none"}
        info = {
            "model": device.model,
            "practice": self.practice is not None,
            "can": limits(device.products),
            "total": device.statistics["total_products"],
            "alerts": [
                name
                for name in device.active_alerts.values()
                if name.endswith(" alert") and not name.startswith("Info")
            ],
        }
        if not device.connected:
            return {**info, "state": "off", "alerts": []}
        status = device.status or {}
        if text := status.get("block"):
            return {**info, "state": "block", "text": text}
        if text := status.get("wait"):
            return {**info, "state": "wait", "text": text}
        if status and device.seen_ready and not status["ready"]:
            return {**info, "state": "wait", "text": "The coffee machine is busy"}
        return {**info, "state": "ready"}

    def as_dict(self) -> dict:
        brew = self.brewer.brew if self.brewer else None
        if brew and not brew.active and time.time() - brew.begun > RESULT_SECONDS:
            brew = None
        return {
            "machine": self.machine(),
            "demo": self.demo(),
            "artist": find_artist(self.hass) is not None,
            "brew": brew.as_dict() if brew else None,
            **self.bar.as_dict(),
        }

    @callback
    def changed(self) -> None:
        state = self.as_dict()
        if state == self._told:
            return
        self._told = deepcopy(state)  # the state holds the bar's own lists
        for listener in list(self.listeners):
            listener(state)

    @callback
    def _bar_changed(self) -> None:
        self.store.async_delay_save(lambda: self.bar.data, 2)
        self.changed()


async def async_get_hub(hass: HomeAssistant) -> Hub:
    if DATA_HUB not in hass.data:
        hub = Hub(hass)
        hass.data[DATA_HUB] = hub
        await hub.async_load()
    return hass.data[DATA_HUB]
