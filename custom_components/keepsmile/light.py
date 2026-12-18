"""Light entity for a Keepsmile controller."""

from __future__ import annotations

from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import KeepsmileConfigEntry
from .const import DOMAIN
from .device import SEND_EXCEPTIONS, KeepsmileDevice
from .protocol import EFFECTS


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KeepsmileConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([KeepsmileLight(entry.runtime_data)])


class KeepsmileLight(RestoreEntity, LightEntity):
    """The lights never report back, so the state shown is the last one sent.

    assumed_state stays False on purpose: with it set, Home Assistant shows
    separate On and Off buttons instead of a single toggle.
    """

    _attr_has_entity_name = True
    _attr_name = None
    _attr_assumed_state = False
    _attr_should_poll = False
    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = list(EFFECTS)

    def __init__(self, device: KeepsmileDevice) -> None:
        self._device = device
        self._attr_unique_id = device.address
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
            connections={(CONNECTION_BLUETOOTH, device.address)},
            name=device.name,
            manufacturer="Keepsmile",
            model=device.model.key if device.model else None,
        )

    @property
    def available(self) -> bool:
        return self._device.connected or bluetooth.async_address_present(
            self.hass, self._device.address, connectable=True
        )

    @property
    def is_on(self) -> bool | None:
        return self._device.is_on

    @property
    def brightness(self) -> int:
        return self._device.brightness

    @property
    def rgb_color(self) -> tuple[int, int, int]:
        return self._device.rgb

    @property
    def effect(self) -> str | None:
        return self._device.effect

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            rgb = last.attributes.get(ATTR_RGB_COLOR)
            self._device.restore(
                is_on={"on": True, "off": False}.get(last.state),
                rgb=tuple(rgb) if rgb and len(rgb) == 3 else None,
                brightness=last.attributes.get(ATTR_BRIGHTNESS),
                effect=last.attributes.get(ATTR_EFFECT),
            )
        self.async_on_remove(self._device.register_listener(self.async_write_ha_state))
        # Availability follows the light's advertisements.
        self.async_on_remove(
            bluetooth.async_register_callback(
                self.hass,
                self._seen,
                bluetooth.BluetoothCallbackMatcher(address=self._device.address, connectable=True),
                bluetooth.BluetoothScanningMode.PASSIVE,
            )
        )
        self.async_on_remove(
            bluetooth.async_track_unavailable(
                self.hass, self._gone, self._device.address, connectable=True
            )
        )

    @callback
    def _seen(self, _info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange) -> None:
        self._device.advertisement_seen()
        # Advertisements arrive every second or so; only write on a change.
        if not self._was_available:
            self._was_available = True
            self.async_write_ha_state()

    @callback
    def _gone(self, _info: bluetooth.BluetoothServiceInfoBleak) -> None:
        self._was_available = False
        self.async_write_ha_state()

    _was_available = False

    async def async_turn_on(self, **kwargs: Any) -> None:
        try:
            await self._device.turn_on(
                rgb=kwargs.get(ATTR_RGB_COLOR),
                brightness=kwargs.get(ATTR_BRIGHTNESS),
                effect=kwargs.get(ATTR_EFFECT),
            )
        except SEND_EXCEPTIONS as err:
            raise HomeAssistantError(f"Could not reach {self._device.name}: {err}") from err

    async def async_turn_off(self, **kwargs: Any) -> None:
        try:
            await self._device.turn_off()
        except SEND_EXCEPTIONS as err:
            raise HomeAssistantError(f"Could not reach {self._device.name}: {err}") from err
