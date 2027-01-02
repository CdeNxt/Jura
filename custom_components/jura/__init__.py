import logging

from bleak import BLEDevice
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from . import api
from .core import DOMAIN
from .core.device import Device, EmptyModel, UnsupportedModel, get_machine
from .core.practice import ADDRESS, ADVERTISEMENT, PracticeMachine
from .hub import DATA_HUB, async_get_hub

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["binary_sensor", "button", "number", "select", "switch", "sensor"]


# "jura:" in configuration.yaml loads the coffee bar before any machine is added
CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    hub = await async_get_hub(hass)
    hub.make_demo = lambda: _make_practice(hass, "Demo")
    api.async_setup(hass)
    if hub.bar.data["demo"]:
        await hub.set_demo(True)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    devices = hass.data.setdefault(DOMAIN, {})
    hub = hass.data[DATA_HUB]

    practice = None
    if entry.data["mac"] == ADDRESS:
        device, practice = await _make_practice(hass, entry.title)
    else:
        device = await _find_machine(hass, entry, devices)

    await hub.set_demo(False)  # a machine of its own ends the demo
    devices[entry.entry_id] = device
    hub.scanner = entry.options.get("scanner") or hub.scanner
    entry.async_on_unload(entry.add_update_listener(_options_changed))
    hub.attach(entry.entry_id, device, practice)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def _options_changed(hass: HomeAssistant, entry: ConfigEntry):
    hass.data[DATA_HUB].scanner = entry.options.get("scanner")


async def _make_practice(
    hass: HomeAssistant, name: str
) -> tuple[Device, PracticeMachine]:
    practice = PracticeMachine()
    device = await _make_device(hass, name, ADDRESS, ADVERTISEMENT, None)
    device.client.connector = practice.connect
    device.client.ping()
    return device, practice


async def _make_device(
    hass: HomeAssistant, name: str, mac: str, adv: bytes, ble_device: BLEDevice | None
) -> Device:
    # reads a zip file
    machine = await hass.async_add_executor_job(get_machine, adv)
    return Device(
        name,
        machine["model"],
        machine["products"],
        machine["alerts"],
        machine["key"],
        ble_device or BLEDevice(mac, None, {}),
        machine["blocks"],
    )


async def _find_machine(hass: HomeAssistant, entry: ConfigEntry, devices: dict):
    mac = entry.data["mac"]

    @callback
    def update_ble(
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        _LOGGER.debug(f"{change} {service_info.advertisement}")
        if device := devices.get(entry.entry_id):
            device.update_ble(service_info)
            if key := service_info.manufacturer_data.get(171, b"")[:1]:
                device.client.key = key[0]
            if not device.connected:
                device.client.ping()  # just switched on

    # https://developers.home-assistant.io/docs/core/bluetooth/api/
    # ACTIVE mode with an address also makes AUTO mode scanners scan actively
    # for this device; the model is only sent in the scan response
    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            update_ble,
            {"address": mac, "manufacturer_id": 171, "connectable": True},
            bluetooth.BluetoothScanningMode.ACTIVE,
        )
    )

    service_info = bluetooth.async_last_service_info(hass, mac, connectable=True)
    saved = entry.data.get("adv")
    if service_info and 171 not in service_info.manufacturer_data and not saved:
        # HA 2026.8+: on-demand active sweep instead of waiting for the next one
        if request_active_scan := getattr(bluetooth, "async_request_active_scan", None):
            await request_active_scan(hass)
            service_info = bluetooth.async_last_service_info(
                hass, mac, connectable=True
            )

    adv = service_info and service_info.manufacturer_data.get(171)
    if adv and int.from_bytes(adv[4:6], "little") == 0:
        adv = None  # the machine is still starting
    if adv:
        # the dongle has no power while the machine is off; with this the
        # entities and the coffee bar are there anyway
        if adv.hex() != saved:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "adv": adv.hex()}
            )
    elif saved:
        adv = bytes.fromhex(saved)
    elif service_info:
        raise ConfigEntryNotReady(f"Jura {mac} seen without model data")
    else:
        raise ConfigEntryNotReady(f"Jura {mac} not seen by a connectable scanner yet")

    try:
        device = await _make_device(
            hass, entry.title, mac, adv, service_info.device if service_info else None
        )
    except (EmptyModel, UnsupportedModel) as e:
        raise ConfigEntryNotReady(f"Unsupported model: {e}") from e

    device.client.ble_device_callback = lambda: bluetooth.async_ble_device_from_address(
        hass, mac, connectable=True
    )
    if service_info:
        device.update_ble(service_info)
    return device


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok and (device := hass.data[DOMAIN].pop(entry.entry_id, None)):
        await hass.data[DATA_HUB].detach(entry.entry_id)
        await device.client.async_stop()
    return unload_ok
