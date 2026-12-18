"""Byte-level tests for the Keepsmile encodings. Run: python tests/test_protocol.py"""

import importlib.util
import pathlib
import sys

path = pathlib.Path(__file__).parents[1] / "custom_components" / "keepsmile" / "protocol.py"
spec = importlib.util.spec_from_file_location("protocol", path)
p = importlib.util.module_from_spec(spec)
sys.modules["protocol"] = p
spec.loader.exec_module(p)


def h(packets):
    return [x.hex(" ").upper() for x in packets]


def test_handshake():
    assert h(p.KS03_NEW.handshake()) == ["5F 01 00 F5"]
    assert p.KS03_OLD.handshake() == []


def test_new_power():
    assert h(p.KS03_NEW.power(True)) == ["5B F0 00 B5"]
    assert h(p.KS03_NEW.power(False)) == ["5B 0F 00 B5"]


def test_new_color_app_scale():
    # Full red at full brightness: colour stays 0-255, brightness becomes 100 (0x64).
    assert h(p.KS03_NEW.color((255, 0, 0), 255, p.ColorScale.APP)) == ["5A 00 01 FF 00 00 00 64 00 A5"]
    # Half brightness -> 50.
    assert h(p.KS03_NEW.color((0, 128, 255), 128, p.ColorScale.APP)) == ["5A 00 01 00 80 FF 00 32 00 A5"]
    # The dimmest Home Assistant brightness must not switch the light off.
    assert h(p.KS03_NEW.color((10, 20, 30), 1, p.ColorScale.APP))[0].endswith("00 01 00 A5")


def test_new_color_legacy_scale_matches_cheshire():
    # cheshire: RGB * 100 / 255, then W=0, brightness min(254, b), speed 0.
    assert h(p.KS03_NEW.color((255, 0, 0), 255, p.ColorScale.LEGACY)) == ["5A 00 01 64 00 00 00 FE 00 A5"]


def test_new_effect():
    assert h(p.KS03_NEW.effect(p.EFFECTS["Fade 7 colours"], 255, 50)) == ["5C 00 82 32 64 00 C5"]


def test_old_family():
    assert h(p.KS03_OLD.power(True)) == ["7E 04 04 F0 01 01 FF 00 EF"]
    assert h(p.KS03_OLD.power(False)) == ["7E 04 04 10 01 00 FF 00 EF"]
    assert h(p.KS03_OLD.color((255, 0, 0), 255, p.ColorScale.APP)) == [
        "7E 07 05 03 64 00 00 00 EF",
        "7E 04 01 64 FF FF FF 00 EF",
    ]


def test_model_lookup():
    assert p.model_from_name("KS03~320092") is p.KS03_NEW
    assert p.model_from_name("KS03-B1993E") is p.KS03_OLD
    assert p.model_from_name("ELK-BLEDOM") is None
    assert p.model_from_name(None) is None
    assert p.model_from_services({"0000AFD0-0000-1000-8000-00805F9B34FB"}) is p.KS03_NEW
    assert p.KS03_NEW.write_uuid == "0000afd1-0000-1000-8000-00805f9b34fb"


def test_ha_brightness():
    assert p.ha_to_percent(0) == 0
    assert p.ha_to_percent(1) == 1
    assert p.ha_to_percent(255) == 100


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
    print(f"{len(tests)} protocol tests passed")
