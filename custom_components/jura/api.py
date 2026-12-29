"""Websocket commands for the coffee bar on the dashboard."""

import base64
import binascii
import time
from datetime import date

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .core.bar import COFFEE, DATES
from .core.brew import MAX_STEPS, RecipeError, check_steps
from .hub import DATA_HUB
from .label import draw
from .scan import ScanError, check_bag, read_bag, typed

NAME = vol.All(str, vol.Strip, vol.Length(min=1, max=40))
STEP = vol.Schema(
    {
        vol.Required("k"): vol.In(["espresso", "coffee", "water", "foam"]),
        vol.Required("amt"): vol.All(int, vol.Range(min=1, max=450)),
        vol.Optional("str"): vol.All(int, vol.Range(min=1, max=10)),
        vol.Optional("tmp"): vol.All(int, vol.Range(min=0, max=2)),
        vol.Optional("brk"): vol.All(int, vol.Range(min=0, max=60)),
    }
)
STEPS = vol.All([STEP], vol.Length(min=1, max=MAX_STEPS))
DRINK = {
    vol.Required("id"): vol.All(str, vol.Length(min=1, max=40)),
    vol.Required("n"): NAME,
    vol.Required("glass"): vol.All(str, vol.Length(max=20)),
    vol.Required("s"): STEPS,
}
SAVED = {
    **DRINK,
    vol.Optional("s0"): STEPS,
    vol.Optional("note"): vol.All(str, vol.Length(max=200)),
    vol.Optional("away"): bool,
    vol.Optional("gone"): bool,
}


def _label(value) -> str:
    """A small JPEG as base64."""
    if not isinstance(value, str) or len(value) > 450_000:
        raise vol.Invalid("too big")
    try:
        photo = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as e:
        raise vol.Invalid("no picture") from e
    if not photo.startswith(b"\xff\xd8"):
        raise vol.Invalid("no picture")
    return value


def _day(value) -> str:
    """A date printed on a bag, or empty."""
    if value == "":
        return value
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as e:
        raise vol.Invalid("no date") from e


# 0 takes the date away
MOMENT = vol.All(int, vol.Any(0, vol.Range(min=1_000_000_000)))


@callback
def async_setup(hass: HomeAssistant) -> None:
    for command in (
        ws_subscribe,
        ws_brew,
        ws_stop,
        ws_go_on,
        ws_cups,
        ws_rate,
        ws_drinks,
        ws_scan,
        ws_typed,
        ws_check,
        ws_label,
        ws_draw,
        ws_bag,
        ws_demo,
        ws_practice,
    ):
        websocket_api.async_register_command(hass, command)


def _fail(connection, msg, error: Exception) -> None:
    connection.send_error(msg["id"], "coffee", str(error))


@websocket_api.websocket_command({vol.Required("type"): "jura/bar/subscribe"})
@callback
def ws_subscribe(hass, connection, msg):
    hub = hass.data[DATA_HUB]

    @callback
    def send(state):
        connection.send_event(msg["id"], state)

    connection.subscriptions[msg["id"]] = hub.listen(send)
    connection.send_result(msg["id"])
    send(hub.as_dict())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/brew",
        vol.Required("key"): vol.All(str, vol.Length(min=6, max=40)),
        vol.Required("drink"): DRINK,
    }
)
@callback
def ws_brew(hass, connection, msg):
    hub = hass.data[DATA_HUB]
    brew = hub.brewer.brew if hub.brewer else None
    try:
        # the same order sent twice makes one drink
        if not (brew and brew.id == msg["key"]):
            hub.make(msg["key"], msg["drink"])
    except RecipeError as e:
        return _fail(connection, msg, e)
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "jura/bar/stop"})
@callback
def ws_stop(hass, connection, msg):
    if brewer := hass.data[DATA_HUB].brewer:
        brewer.stop()
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "jura/bar/go_on"})
@callback
def ws_go_on(hass, connection, msg):
    if brewer := hass.data[DATA_HUB].brewer:
        brewer.go_on()
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "jura/bar/cups"})
@callback
def ws_cups(hass, connection, msg):
    bar = hass.data[DATA_HUB].bar
    connection.send_result(msg["id"], {"cups": bar.data["cups"]})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/rate",
        vol.Required("key"): vol.All(str, vol.Length(max=40)),
        vol.Required("verdict"): vol.In(["right", "sour", "bitter", "weak"]),
    }
)
@callback
def ws_rate(hass, connection, msg):
    hass.data[DATA_HUB].bar.rate(msg["key"], msg["verdict"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/drinks",
        vol.Required("rev"): int,
        vol.Required("edits"): vol.All({str: vol.Schema(SAVED)}, vol.Length(max=60)),
        vol.Required("own"): [vol.Schema(SAVED)],
        vol.Optional("order"): vol.All(
            [vol.All(str, vol.Length(max=40))], vol.Length(max=150), vol.Unique()
        ),
    }
)
@callback
def ws_drinks(hass, connection, msg):
    hub = hass.data[DATA_HUB]
    try:
        if hub.device:
            for drink in [*msg["edits"].values(), *msg["own"]]:
                check_steps(hub.device.products, drink["s"])
        saved = hub.bar.save_drinks(
            msg["rev"], msg["edits"], msg["own"], msg.get("order")
        )
    except ValueError as e:
        return _fail(connection, msg, e)
    connection.send_result(msg["id"], {"saved": saved, **hub.bar.data["drinks"]})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/scan",
        vol.Required("image"): vol.All(str, vol.Length(max=3_900_000)),
    }
)
@websocket_api.async_response
async def ws_scan(hass, connection, msg):
    hub = hass.data[DATA_HUB]
    try:
        bag = await read_bag(hass, msg["image"], hub.scanner)
    except ScanError as e:
        return _fail(connection, msg, e)
    connection.send_result(msg["id"], {"bag": hub.bar.draft(bag)})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/typed",
        vol.Required("n"): NAME,
        vol.Optional("by", default=""): vol.All(str, vol.Strip, vol.Length(max=40)),
    }
)
@callback
def ws_typed(hass, connection, msg):
    """A bag without a photo. Like a scan, it waits for a yes."""
    bag = hass.data[DATA_HUB].bar.draft(typed(msg["n"], msg["by"]))
    connection.send_result(msg["id"], {"bag": bag})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/draw",
        vol.Required("step"): vol.In(["marks", "recipe", "check"]),
        vol.Required("images"): vol.All(
            [vol.All(str, vol.Length(max=1_900_000))], vol.Length(min=1, max=2)
        ),
        vol.Optional("height"): vol.All(int, vol.Range(min=300, max=2000)),
        vol.Optional("recipe"): dict,
    }
)
@websocket_api.async_response
async def ws_draw(hass, connection, msg):
    """One step of redrawing a label. The screen has the photo and does the rest."""
    try:
        found = await draw(hass, msg["step"], msg["images"], msg)
    except ScanError as e:
        return _fail(connection, msg, e)
    connection.send_result(msg["id"], found)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/label",
        vol.Required("pic"): vol.All(str, vol.Length(max=20)),
    }
)
@callback
def ws_label(hass, connection, msg):
    labels = hass.data[DATA_HUB].labels
    connection.send_result(msg["id"], {"label": labels.get(msg["pic"])})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/check",
        vol.Required("id_bag"): vol.All(str, vol.Length(max=20)),
    }
)
@websocket_api.async_response
async def ws_check(hass, connection, msg):
    """Look the coffee up once more: its details and what people say about it."""
    hub = hass.data[DATA_HUB]
    if not (bag := hub.bar.find_bag(msg["id_bag"])):
        return _fail(connection, msg, ValueError("That bag is not here any more."))
    if bag["id"] in hub.checking:
        return _fail(connection, msg, ValueError("Already looking it up."))
    hub.checking.add(bag["id"])
    try:
        hub.bar.checked(bag, await check_bag(hass, bag, hub.scanner))
    except ScanError as e:
        return _fail(connection, msg, e)
    finally:
        hub.checking.discard(bag["id"])
    connection.send_result(msg["id"], {"bag": bag})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/bag",
        vol.Required("id_bag"): vol.All(str, vol.Length(max=20)),
        vol.Required("do"): vol.In(
            [
                "add",
                "replace",
                "plain",
                "use",
                "pantry",
                "finish",
                "again",
                "remove",
                "change",
                "recipe",
                "forget",
                "taste",
            ]
        ),
        vol.Optional("roast"): vol.All(int, vol.Range(min=0, max=4)),
        vol.Optional("n"): NAME,
        vol.Optional("by"): vol.All(str, vol.Strip, vol.Length(max=40)),
        vol.Optional("form"): vol.In(["", "beans", "ground"]),
        vol.Optional("decaf"): bool,
        vol.Optional("flavored"): bool,
        vol.Optional("from"): vol.All(str, vol.Strip, vol.Length(max=80)),
        vol.Optional("notes"): vol.All(str, vol.Strip, vol.Length(max=120)),
        vol.Optional("bought"): MOMENT,
        vol.Optional("opened"): MOMENT,
        vol.Optional("ended"): MOMENT,
        vol.Optional("roasted"): _day,
        vol.Optional("best"): _day,
        vol.Optional("pantry"): bool,
        vol.Optional("recipe"): vol.Schema(
            {**DRINK, vol.Optional("note"): vol.All(str, vol.Length(max=200))}
        ),
        vol.Optional("drink"): vol.All(str, vol.Length(max=40)),
        vol.Optional("stars"): vol.All(int, vol.Range(min=0, max=5)),
        vol.Optional("note"): vol.All(str, vol.Strip, vol.Length(max=120)),
        vol.Optional("old"): vol.All(str, vol.Length(max=20)),
        vol.Optional("label"): _label,
    }
)
@callback
def ws_bag(hass, connection, msg):
    hub = hass.data[DATA_HUB]
    bar = hub.bar
    try:
        if any(msg.get(k, 0) > time.time() + 86400 for k in ("bought", "opened", "ended")):
            raise ValueError("That day is still to come.")
        pantry = msg.get("pantry", False)
        if msg["do"] == "add":
            hub.keep_label(bar.shelve(msg["id_bag"], pantry), msg.get("label"))
        elif msg["do"] == "replace":
            hub.keep_label(bar.replace(msg["id_bag"], msg.get("old")), msg.get("label"))
        elif msg["do"] == "finish":
            bar.finish(msg["id_bag"])
        elif msg["do"] == "again":
            bar.again(msg["id_bag"], pantry)
        elif msg["do"] == "pantry":
            bar.to_pantry(msg["id_bag"])
        elif msg["do"] == "recipe":
            if not (recipe := msg.get("recipe")):
                raise ValueError("There is no recipe to keep.")
            bar.save_recipe(msg["id_bag"], recipe)
        elif msg["do"] == "forget":
            bar.drop_recipe(msg["id_bag"], msg.get("drink", ""))
        elif msg["do"] == "taste":
            bar.taste(msg["id_bag"], msg.get("drink", ""), msg.get("stars", 0))
        elif msg["do"] == "use":
            bar.use_bag(msg["id_bag"])
        elif msg["do"] == "plain":
            bar.plain_label(msg["id_bag"])
            hub.keep_label({}, None)
        elif msg["do"] == "remove":
            bar.remove_bag(msg["id_bag"])
            hub.keep_label({}, None)
        else:
            keys = ("stars", "note", *COFFEE, *DATES)
            bar.change_bag(msg["id_bag"], {k: msg[k] for k in keys if k in msg})
            if msg.get("label"):
                hub.keep_label(bar.find_bag(msg["id_bag"]), msg["label"])
    except ValueError as e:
        return _fail(connection, msg, e)
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {vol.Required("type"): "jura/bar/demo", vol.Required("on"): bool}
)
@websocket_api.async_response
async def ws_demo(hass, connection, msg):
    hub = hass.data[DATA_HUB]
    if msg["on"] and not hub.demo()["can"]:
        return _fail(connection, msg, ValueError("A coffee machine is connected."))
    await hub.switch_demo(msg["on"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/practice",
        vol.Optional("tank"): bool,
        vol.Optional("signals"): bool,
        vol.Optional("on"): bool,
        vol.Optional("press"): int,
    }
)
@callback
def ws_practice(hass, connection, msg):
    """Turn the knobs of the pretend machine. Does nothing to a real one."""
    hub = hass.data[DATA_HUB]
    if not (machine := hub.practice):
        return _fail(connection, msg, ValueError("This is a real machine."))
    if "tank" in msg:
        machine.tank = msg["tank"]
    if "signals" in msg:
        machine.signals = msg["signals"]
        hub.device.seen_ready = False  # as if it had never told
    if "on" in msg:
        machine.switched(msg["on"])
    if "press" in msg:
        machine.press(msg["press"])
    connection.send_result(msg["id"])
