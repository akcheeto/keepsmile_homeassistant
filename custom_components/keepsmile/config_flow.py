"""Set-up dialog for Keepsmile lights."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback

from .const import CONF_COLOR_SCALE, CONF_DISCONNECT_DELAY, DEFAULT_DISCONNECT_DELAY, DOMAIN
from .protocol import ColorScale, model_from_name


class KeepsmileConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._choices: dict[str, str] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """A light was heard advertising."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        if model_from_name(discovery_info.name) is None:
            return self.async_abort(reason="not_supported")
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": discovery_info.name}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._discovery is not None
        if user_input is not None:
            return self._create(self._discovery.address, self._discovery.name)
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": self._discovery.name},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick from the Keepsmile lights Home Assistant can hear."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self._create(address, self._choices[address])

        configured = self._async_current_ids(include_ignore=False)
        self._choices = {
            info.address: info.name
            for info in async_discovered_service_info(self.hass, connectable=True)
            if info.address not in configured and model_from_name(info.name)
        }
        if not self._choices:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(
                        {addr: f"{name} ({addr})" for addr, name in self._choices.items()}
                    )
                }
            ),
        )

    def _create(self, address: str, name: str) -> ConfigFlowResult:
        return self.async_create_entry(
            title=name, data={CONF_ADDRESS: address, CONF_NAME: name}
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return KeepsmileOptionsFlow()


class KeepsmileOptionsFlow(OptionsFlow):
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_DISCONNECT_DELAY,
                        default=options.get(CONF_DISCONNECT_DELAY, DEFAULT_DISCONNECT_DELAY),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=3600)),
                    vol.Required(
                        CONF_COLOR_SCALE,
                        default=options.get(CONF_COLOR_SCALE, ColorScale.APP.value),
                    ): vol.In(
                        {
                            ColorScale.APP.value: "App format (colour 0-255, brightness 0-100)",
                            ColorScale.LEGACY.value: "Legacy format (colour 0-100, brightness 0-254)",
                        }
                    ),
                }
            ),
        )
