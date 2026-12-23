"""Set up an Elite 300 found over Bluetooth."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_current_scanners,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import CONF_RESTART_BUTTONS, DOMAIN, NAME_PREFIXES


def _is_elite(info: BluetoothServiceInfoBleak) -> bool:
    return (info.name or "").upper().startswith(NAME_PREFIXES)


class BluettiLocalConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 3

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return BluettiLocalOptionsFlow()

    def __init__(self) -> None:
        self._discovered: dict[str, str] = {}
        self._address: str | None = None
        self._name: str | None = None

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._address = discovery_info.address
        self._name = discovery_info.name or discovery_info.address
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=self._name, data={CONF_ADDRESS: self._address}
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm", description_placeholders={"name": self._name}
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=self._discovered[address], data={CONF_ADDRESS: address}
            )

        current = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass, connectable=False):
            if _is_elite(info) and info.address not in current:
                self._discovered[info.address] = info.name
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_ADDRESS): vol.In(
                    {a: f"{n} ({a})" for a, n in self._discovered.items()}
                )}
            ),
        )


class BluettiLocalOptionsFlow(OptionsFlow):
    """Match each Bluetooth adapter or proxy to a button that restarts it."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        scanners = {
            f"{s.name} ({s.source})": s.source
            for s in async_current_scanners(self.hass)
            if s.connectable
        }
        current = dict(self.config_entry.options.get(CONF_RESTART_BUTTONS) or {})
        if user_input is not None:
            buttons = {
                source: user_input[label]
                for label, source in scanners.items()
                if user_input.get(label)
            }
            return self.async_create_entry(data={CONF_RESTART_BUTTONS: buttons})
        schema = {}
        for label, source in scanners.items():
            key = (
                vol.Optional(label, description={"suggested_value": current[source]})
                if source in current
                else vol.Optional(label)
            )
            schema[key] = selector.EntitySelector(
                selector.EntitySelectorConfig(domain="button")
            )
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))
