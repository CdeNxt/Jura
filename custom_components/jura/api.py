"""Websocket commands for the coffee bar on the dashboard."""

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .core.brew import MAX_STEPS, RecipeError, check_steps
from .hub import DATA_HUB
from .scan import ScanError, read_bag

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
    }
)
@callback
def ws_drinks(hass, connection, msg):
    hub = hass.data[DATA_HUB]
    try:
        if hub.device:
            for drink in [*msg["edits"].values(), *msg["own"]]:
                check_steps(hub.device.products, drink["s"])
        saved = hub.bar.save_drinks(msg["rev"], msg["edits"], msg["own"])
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
    connection.send_result(msg["id"], {"bag": hub.bar.add_bag(bag)})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "jura/bar/bag",
        vol.Required("id_bag"): vol.All(str, vol.Length(max=20)),
        vol.Required("do"): vol.In(["use", "remove", "change"]),
        vol.Optional("roast"): vol.All(int, vol.Range(min=0, max=4)),
        vol.Optional("n"): NAME,
    }
)
@callback
def ws_bag(hass, connection, msg):
    bar = hass.data[DATA_HUB].bar
    try:
        if msg["do"] == "use":
            bar.use_bag(msg["id_bag"])
        elif msg["do"] == "remove":
            bar.remove_bag(msg["id_bag"])
        else:
            bar.change_bag(msg["id_bag"], {k: msg[k] for k in ("roast", "n") if k in msg})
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
