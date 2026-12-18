# Keepsmile for Home Assistant

A Home Assistant integration for Keepsmile Bluetooth LE LED controllers, the
ones you set up with the Keepsmile phone app. It works with any Bluetooth
adapter Home Assistant can use, including ESPHome Bluetooth proxies.

Forked from [aswinrajrp/keepsmile_homeassistant](https://github.com/aswinrajrp/keepsmile_homeassistant)
and rewritten. See "Changes from upstream" below.

## Supported controllers

| Advertised name | Family | Status |
|---|---|---|
| `KS03~xxxxxx` | new (`5A`/`5B`/`5C` packets, characteristic `afd1`) | supported |
| `KS03-xxxxxx` | old (`7E … EF` packets, characteristic `fff3`) | supported |

Other KS models use other protocols and are not discovered.

Each light gets on/off, brightness, RGB colour, and six built-in scenes (jump,
fade, flash, auto). The lights never report their state, so Home Assistant
shows the last state it sent and restores it after a restart. (It does not set
`assumed_state`, which would swap the toggle for separate On/Off buttons.)

## Install

HACS: add `https://github.com/akcheeto/keepsmile_homeassistant` as a custom
repository (type Integration), download it, and restart Home Assistant.

Manual: copy `custom_components/keepsmile` into your config's
`custom_components` folder and restart.

Then close the Keepsmile phone app (a light accepts one connection at a time).
The lights appear under Settings → Devices & services → Discovered.

## Options

- **Disconnect after idle seconds**: `0` (default) keeps the light connected
  so commands are instant. The phone app cannot reach it while connected. Set a
  delay if you still use the app.
- **Colour packet format**: KS03~ controllers. "App format" sends colour as
  0–255 and brightness as 0–100, as captured from the official app
  ([protocol notes](https://hackmd.io/@SaturnKai/ByKvkSWTC)). "Legacy format"
  sends what the older cheshire library sent (colour 0–100, brightness up to
  254). Switch only if colours look dim or wrong.

## Changes from upstream

- No external Python packages. Upstream installed an unpinned
  `cheshire @ git+https://github.com/…` at runtime; the encodings now live in
  `protocol.py` with byte-level tests (`python tests/test_protocol.py`).
- Fixed turning a light on: upstream referenced `ATTR_RGBW_COLOR` without
  importing it, so every turn-on with arguments raised `NameError`.
- One colour mode (RGB) that matches what the controllers do; upstream declared
  RGBW but reported RGB.
- Discovery offers only Keepsmile lights; upstream listed every Bluetooth
  device in range.
- The options page works on current Home Assistant (no `self.config_entry`
  assignment).
- Reconnects back off from 2 s to 5 min, and only while the light is being
  heard, instead of retrying every few seconds forever.
- Availability follows the light's Bluetooth advertisements.
- A write retries once on a stale connection; errors show in the UI.

## Credits

[themooer1](https://github.com/themooer1) (original integration and cheshire),
[aswinrajrp](https://github.com/aswinrajrp) (connection handling),
[SaturnKai](https://hackmd.io/@SaturnKai/ByKvkSWTC) (KS03~ protocol notes),
and the elkbledom / lednetwf_ble projects they built on.
