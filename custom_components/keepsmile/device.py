"""Connection and state for one Keepsmile light."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging
import time

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import (
    BLEAK_RETRY_EXCEPTIONS,
    BleakClientWithServiceCache,
    BleakNotFoundError,
    establish_connection,
)

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback

from .protocol import (
    DEFAULT_EFFECT_SPEED,
    EFFECTS,
    ColorScale,
    Model,
    model_from_name,
    model_from_services,
)

_LOGGER = logging.getLogger(__name__)

SEND_EXCEPTIONS = (BleakError, BleakNotFoundError, ConnectionError, TimeoutError, *BLEAK_RETRY_EXCEPTIONS)
RECONNECT_MIN_DELAY = 2
RECONNECT_MAX_DELAY = 300
# A connection that lasts less than this is churn, not recovery: keep backing off.
STABLE_CONNECTION_SECONDS = 30
# Cheap controllers drop a packet that lands while they are still handling the
# previous one (power-on, then colour, sent together left lights off).
PACKET_GAP_SECONDS = 0.1


class KeepsmileDevice:
    """Owns the Bluetooth connection to one light and its assumed state.

    The lights never report their state, so is_on, colour, brightness and
    effect are whatever Home Assistant last sent (or restored after a restart).
    """

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        color_scale: ColorScale,
        disconnect_delay: int,
    ) -> None:
        self._hass = hass
        self.address = address
        self.name = name
        self._color_scale = color_scale
        self._disconnect_delay = disconnect_delay
        self._model: Model | None = model_from_name(name)

        self.is_on: bool | None = None
        self.rgb: tuple[int, int, int] = (255, 255, 255)
        self.brightness = 255
        self.effect: str | None = None

        self._client: BleakClientWithServiceCache | None = None
        self._char: BleakGATTCharacteristic | None = None
        self._lock = asyncio.Lock()
        self._expected_disconnect = False
        self._disconnect_timer: asyncio.TimerHandle | None = None
        self._reconnect_task: asyncio.Task | None = None
        self._reconnect_delay = RECONNECT_MIN_DELAY
        self._connected_at = 0.0
        self._stopped = False
        self._listeners: list[Callable[[], None]] = []

    # ---- state shared with the entity -------------------------------------

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    @property
    def model(self) -> Model | None:
        return self._model

    @callback
    def register_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def restore(
        self,
        is_on: bool | None,
        rgb: tuple[int, int, int] | None,
        brightness: int | None,
        effect: str | None,
    ) -> None:
        """Take back the state Home Assistant had before a restart."""
        self.is_on = is_on
        if rgb is not None:
            self.rgb = rgb
        if brightness:
            self.brightness = brightness
        self.effect = effect if effect in EFFECTS else None

    # ---- commands ----------------------------------------------------------

    async def turn_on(
        self,
        rgb: tuple[int, int, int] | None = None,
        brightness: int | None = None,
        effect: str | None = None,
    ) -> None:
        if brightness is not None:
            self.brightness = max(1, brightness)
        if rgb is not None:
            self.rgb = rgb
            self.effect = None
        if effect is not None:
            self.effect = effect if effect in EFFECTS else None

        model = await self._ready_model()
        # Always send power-on: the phone app or a wall switch may have turned
        # the light off without Home Assistant knowing.
        packets = model.power(True)
        if self.effect is not None:
            packets += model.effect(EFFECTS[self.effect], self.brightness, DEFAULT_EFFECT_SPEED)
        else:
            packets += model.color(self.rgb, self.brightness, self._color_scale)
        await self._send(packets)
        self.is_on = True
        self._notify()

    async def turn_off(self) -> None:
        model = await self._ready_model()
        await self._send(model.power(False))
        self.is_on = False
        self._notify()

    async def _ready_model(self) -> Model:
        if self._model is None:
            # Name not seen yet: the GATT services tell us once connected.
            async with self._lock:
                await self._ensure_connected()
        if self._model is None:
            raise ConnectionError(f"{self.name}: unrecognised Keepsmile controller")
        return self._model

    async def _send(self, packets: list[bytes]) -> None:
        async with self._lock:
            for attempt in (1, 2):
                try:
                    await self._ensure_connected()
                    await self._write(packets)
                    break
                except SEND_EXCEPTIONS as err:
                    _LOGGER.debug("%s: send attempt %s failed: %s", self.name, attempt, err)
                    await self._drop_client()
                    if attempt == 2:
                        raise
            self._arm_disconnect_timer()

    async def _write(self, packets: list[bytes]) -> None:
        """Write packets one at a time. Caller holds self._lock and is connected."""
        assert self._client is not None and self._char is not None
        # Prefer acknowledged writes so each packet is confirmed before the next.
        response = "write" in self._char.properties
        for index, packet in enumerate(packets):
            if index:
                await asyncio.sleep(PACKET_GAP_SECONDS)
            _LOGGER.debug("%s: send %s", self.name, packet.hex(" "))
            await self._client.write_gatt_char(self._char, packet, response=response)

    # ---- connection --------------------------------------------------------

    def _ble_device(self) -> BLEDevice | None:
        return bluetooth.async_ble_device_from_address(self._hass, self.address, connectable=True)

    async def _ensure_connected(self) -> None:
        """Connect if needed. Caller holds self._lock."""
        if self.connected and self._char is not None:
            return
        device = self._ble_device()
        if device is None:
            raise BleakNotFoundError(
                f"{self.name}: not in Bluetooth range (no recent advertisement)"
            )
        if self._model is None:
            self._model = model_from_name(device.name)

        _LOGGER.debug("%s: connecting", self.name)
        client = await establish_connection(
            BleakClientWithServiceCache,
            device,
            self.name,
            self._on_disconnect,
            max_attempts=3,
            ble_device_callback=lambda: self._ble_device() or device,
        )

        model = self._model or model_from_services([s.uuid for s in client.services])
        char = client.services.get_characteristic(model.write_uuid) if model else None
        if char is None:
            # Stale service cache, or not a light we understand.
            with contextlib.suppress(Exception):
                await client.clear_cache()
            self._expected_disconnect = True
            with contextlib.suppress(Exception):
                await client.disconnect()
            raise ConnectionError(f"{self.name}: write characteristic not found")

        self._model = model
        self._client = client
        self._char = char
        self._connected_at = time.monotonic()
        _LOGGER.debug(
            "%s: connected as %s (write props: %s)", self.name, model.key, ",".join(char.properties)
        )
        if handshake := model.handshake():
            try:
                await self._write(handshake)
            except SEND_EXCEPTIONS as err:
                _LOGGER.debug("%s: handshake failed: %s", self.name, err)
        self._notify()

    async def connect(self) -> None:
        """Connect ahead of the first command (used at start-up)."""
        async with self._lock:
            await self._ensure_connected()
        self._arm_disconnect_timer()

    def _arm_disconnect_timer(self) -> None:
        if self._disconnect_timer:
            self._disconnect_timer.cancel()
            self._disconnect_timer = None
        if self._disconnect_delay > 0:
            self._disconnect_timer = self._hass.loop.call_later(
                self._disconnect_delay,
                lambda: self._hass.async_create_task(self._timed_disconnect()),
            )

    async def _timed_disconnect(self) -> None:
        self._disconnect_timer = None
        async with self._lock:
            await self._drop_client()
        self._notify()

    async def _drop_client(self) -> None:
        client, self._client, self._char = self._client, None, None
        if client is not None and client.is_connected:
            self._expected_disconnect = True
            with contextlib.suppress(Exception):
                await client.disconnect()

    @callback
    def _on_disconnect(self, client: BleakClientWithServiceCache) -> None:
        if self._client is not None and client is not self._client:
            return  # callback from a client we already replaced
        self._client = None
        self._char = None
        lasted = time.monotonic() - self._connected_at
        if lasted >= STABLE_CONNECTION_SECONDS:
            self._reconnect_delay = RECONNECT_MIN_DELAY
        if self._expected_disconnect:
            self._expected_disconnect = False
        else:
            _LOGGER.debug("%s: disconnected unexpectedly after %.0fs", self.name, lasted)
            self._schedule_reconnect()
        self._notify()

    @callback
    def advertisement_seen(self) -> None:
        """The light is advertising, so nothing else holds it. In always-connected
        mode, take it now rather than waiting for the next command. This also
        recovers a light the phone app held while Home Assistant started."""
        if self._stopped or self._disconnect_delay > 0 or self.connected:
            return
        if self._reconnect_task and not self._reconnect_task.done():
            return
        self._reconnect_delay = 0
        self._schedule_reconnect()

    def _schedule_reconnect(self) -> None:
        """In always-connected mode, reconnect with backoff so a light that is
        unplugged does not keep the adapter busy."""
        if self._stopped or self._disconnect_delay > 0:
            return
        if self._reconnect_task and not self._reconnect_task.done():
            return
        self._reconnect_task = self._hass.async_create_background_task(
            self._reconnect_loop(), f"keepsmile reconnect {self.address}"
        )

    async def _reconnect_loop(self) -> None:
        while not self._stopped and not self.connected:
            await asyncio.sleep(self._reconnect_delay)
            self._reconnect_delay = min(
                max(self._reconnect_delay * 2, RECONNECT_MIN_DELAY), RECONNECT_MAX_DELAY
            )
            if not bluetooth.async_address_present(self._hass, self.address, connectable=True):
                continue
            try:
                async with self._lock:
                    await self._ensure_connected()
            except SEND_EXCEPTIONS as err:
                _LOGGER.debug("%s: reconnect failed: %s", self.name, err)

    async def stop(self) -> None:
        self._stopped = True
        if self._disconnect_timer:
            self._disconnect_timer.cancel()
            self._disconnect_timer = None
        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reconnect_task
        async with self._lock:
            await self._drop_client()
