"""Keepsmile Bluetooth LE lights."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_NAME, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant

from .const import CONF_COLOR_SCALE, CONF_DISCONNECT_DELAY, DEFAULT_DISCONNECT_DELAY
from .device import SEND_EXCEPTIONS, KeepsmileDevice
from .protocol import ColorScale

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.LIGHT]

type KeepsmileConfigEntry = ConfigEntry[KeepsmileDevice]


async def async_setup_entry(hass: HomeAssistant, entry: KeepsmileConfigEntry) -> bool:
    device = KeepsmileDevice(
        hass,
        entry.data[CONF_ADDRESS],
        entry.data.get(CONF_NAME) or entry.title,
        ColorScale(entry.options.get(CONF_COLOR_SCALE, ColorScale.APP)),
        int(entry.options.get(CONF_DISCONNECT_DELAY, DEFAULT_DISCONNECT_DELAY)),
    )
    entry.runtime_data = device

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    async def _stop(_event: Event) -> None:
        await device.stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop))

    if int(entry.options.get(CONF_DISCONNECT_DELAY, DEFAULT_DISCONNECT_DELAY)) == 0:
        # Connect early so the first command is instant. A light that is out of
        # range is not an error here; the next command will try again.
        async def _warm_up() -> None:
            try:
                await device.connect()
            except SEND_EXCEPTIONS as err:
                _LOGGER.debug("%s: start-up connect deferred: %s", device.name, err)

        entry.async_create_background_task(hass, _warm_up(), f"keepsmile connect {device.address}")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KeepsmileConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.stop()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: KeepsmileConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
