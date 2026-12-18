"""Byte encodings for Keepsmile Bluetooth LE light controllers.

Two controller families are known:

* "KS03~" (new): commands go to characteristic afd1 in service afd0.
  On/off      5B F0|0F 00 B5
  Colour      5A 00 01 R G B 00 BRIGHTNESS 00 A5
  Scene       5C 00 SCENE SPEED BRIGHTNESS 00 C5   (SCENE = 0x80 + index)
  Reference: https://hackmd.io/@SaturnKai/ByKvkSWTC (an ESP32 posing as the
  light, recording what the official app sends). It gives colour as 0-255 and
  brightness as 0-100. The cheshire library that earlier integrations used
  sends colour as 0-100 and brightness up to 254 instead; ColorScale.LEGACY
  keeps that encoding in case a controller wants it.

* "KS03-" (old): commands go to characteristic fff3 in service fff0, in the
  7E .. EF frame. Values come from the cheshire library, which was tested on a
  KS03-B1993E.

This module has no Home Assistant imports so it can be tested on its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

BASE_UUID = "0000{}-0000-1000-8000-00805f9b34fb"


class ColorScale(StrEnum):
    """How a KS03~ colour packet scales colour and brightness."""

    APP = "app"  # colour 0-255, brightness 0-100
    LEGACY = "legacy"  # colour 0-100, brightness 0-254


# Scene index -> name, in the order both protocols number them.
EFFECTS: dict[str, int] = {
    "Jump 7 colours": 0,
    "Jump 3 colours": 1,
    "Fade 7 colours": 2,
    "Fade 3 colours": 3,
    "Flash": 4,
    "Auto": 5,
}

DEFAULT_EFFECT_SPEED = 50  # 0-100


def _clamp(value: float, low: int, high: int) -> int:
    return max(low, min(high, int(round(value))))


def ha_to_percent(brightness: int) -> int:
    """Home Assistant brightness 0-255 to 0-100, never 0 for a lit light."""
    if brightness <= 0:
        return 0
    return max(1, _clamp(brightness * 100 / 255, 0, 100))


def _to_percent(channel: int) -> int:
    return _clamp(channel * 100 / 255, 0, 100)


@dataclass(frozen=True)
class Model:
    """A controller family and how to talk to it."""

    key: str
    service_uuid: str
    write_uuid: str

    def handshake(self) -> list[bytes]:
        """Sent right after connecting, as the official app does."""
        return []

    def power(self, on: bool) -> list[bytes]:
        raise NotImplementedError

    def color(
        self, rgb: tuple[int, int, int], brightness: int, scale: ColorScale
    ) -> list[bytes]:
        """Solid colour. brightness is Home Assistant's 0-255."""
        raise NotImplementedError

    def effect(self, index: int, brightness: int, speed: int) -> list[bytes]:
        """Built-in scene. brightness is 0-255, speed 0-100."""
        raise NotImplementedError


class KS03New(Model):
    def handshake(self) -> list[bytes]:
        # The app sends this first on every connection. Without it some
        # controllers drop the link after a few seconds.
        return [bytes([0x5F, 0x01, 0x00, 0xF5])]

    def power(self, on: bool) -> list[bytes]:
        return [bytes([0x5B, 0xF0 if on else 0x0F, 0x00, 0xB5])]

    def color(
        self, rgb: tuple[int, int, int], brightness: int, scale: ColorScale
    ) -> list[bytes]:
        r, g, b = (_clamp(c, 0, 255) for c in rgb)
        if scale is ColorScale.LEGACY:
            r, g, b = _to_percent(r), _to_percent(g), _to_percent(b)
            level = _clamp(brightness, 0, 254)
        else:
            level = ha_to_percent(brightness)
        return [bytes([0x5A, 0x00, 0x01, r, g, b, 0x00, level, 0x00, 0xA5])]

    def effect(self, index: int, brightness: int, speed: int) -> list[bytes]:
        return [
            bytes(
                [
                    0x5C,
                    0x00,
                    0x80 + _clamp(index, 0, 0x16),
                    _clamp(speed, 0, 100),
                    ha_to_percent(brightness),
                    0x00,
                    0xC5,
                ]
            )
        ]


class KS03Old(Model):
    def power(self, on: bool) -> list[bytes]:
        if on:
            return [bytes([0x7E, 0x04, 0x04, 0xF0, 0x01, 0x01, 0xFF, 0x00, 0xEF])]
        return [bytes([0x7E, 0x04, 0x04, 0x10, 0x01, 0x00, 0xFF, 0x00, 0xEF])]

    def _brightness(self, brightness: int) -> bytes:
        return bytes(
            [0x7E, 0x04, 0x01, ha_to_percent(brightness), 0xFF, 0xFF, 0xFF, 0x00, 0xEF]
        )

    def color(
        self, rgb: tuple[int, int, int], brightness: int, scale: ColorScale
    ) -> list[bytes]:
        r, g, b = (_to_percent(_clamp(c, 0, 255)) for c in rgb)
        return [
            bytes([0x7E, 0x07, 0x05, 0x03, r, g, b, 0x00, 0xEF]),
            self._brightness(brightness),
        ]

    def effect(self, index: int, brightness: int, speed: int) -> list[bytes]:
        return [
            bytes([0x7E, 0x05, 0x03, 0x80 + _clamp(index, 0, 0x16), 0x03, 0xFF, 0xFF, 0x00, 0xEF]),
            bytes([0x7E, 0x04, 0x02, _clamp(speed, 0, 100), 0xFF, 0xFF, 0xFF, 0x00, 0xEF]),
            self._brightness(brightness),
        ]


KS03_NEW = KS03New("KS03~", BASE_UUID.format("afd0"), BASE_UUID.format("afd1"))
KS03_OLD = KS03Old("KS03-", BASE_UUID.format("fff0"), BASE_UUID.format("fff3"))
MODELS: tuple[Model, ...] = (KS03_NEW, KS03_OLD)


def model_from_name(name: str | None) -> Model | None:
    """Pick the model from the advertised name, e.g. KS03~320092."""
    if not name:
        return None
    for model in MODELS:
        if name.startswith(model.key):
            return model
    return None


def model_from_services(service_uuids: list[str] | set[str]) -> Model | None:
    """Pick the model from the GATT services a connected light exposes."""
    found = {uuid.lower() for uuid in service_uuids}
    for model in MODELS:
        if model.service_uuid in found:
            return model
    return None
