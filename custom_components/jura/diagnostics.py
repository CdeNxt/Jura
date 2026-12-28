"""What the machine said during the last drinks, second by second."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .core import DOMAIN
from .hub import DATA_HUB


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict:
    hub = hass.data[DATA_HUB]
    device = hass.data[DOMAIN].get(entry.entry_id)
    return {
        "model": device and device.model,
        "connected": device and device.connected,
        "rssi": device and device.conn_info.get("rssi"),
        "alerts": device and device.active_alerts,
        "statistics": device and device.statistics,
        "seen_ready": device and device.seen_ready,
        "progress_errors": device and device.progress_errors,
        "pace": hub.bar.data["pace"],
        "brews": list(hub.traces) if hub.entry_id == entry.entry_id else [],
    }
