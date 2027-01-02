import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .core import DOMAIN
from .core.practice import ADDRESS


class FlowHandler(ConfigFlow, domain=DOMAIN):
    async def async_step_user(self, user_input=None):
        if user_input is not None:
            mac = user_input["mac"]
            await self.async_set_unique_id(mac)
            self._abort_if_unique_id_configured()
            title = "Practice machine" if mac == ADDRESS else "Coffee machine"
            return self.async_create_entry(title=title, data={"mac": mac})

        machines = {
            info.address: f"{info.name} ({info.address}, signal {info.rssi} dBm)"
            for info in bluetooth.async_discovered_service_info(self.hass)
            if info.name == "TT214H BlueFrog" or 171 in info.manufacturer_data
        }
        machines[ADDRESS] = "Practice machine (no coffee, to try the screens)"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required("mac"): vol.In(machines)}),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return OptionsHandler()


class OptionsHandler(OptionsFlow):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Optional("scanner"): selector.EntitySelector(
                            selector.EntitySelectorConfig(domain="ai_task")
                        )
                    }
                ),
                self.config_entry.options,
            ),
        )
