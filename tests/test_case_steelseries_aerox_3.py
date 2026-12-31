"""Case study: SteelSeries Aerox 3 (1038:1836), as described by rivalcfg.

Reference: https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/aerox3.py
(WTFPL). The packets below are written from that profile and the handlers it names:
* every setting is a HID output report, report id 0, built as command + value, no padding.
  rivalcfg opens interface 3, so SET_REPORT uses wIndex 3
* sensitivity with one preset: 2d 01 01 <dpi byte> (count 1, selected preset 1, dpi_length_byte 1).
  The DPI byte comes from the TrueMove Core table, 200 to 8500 in steps of 100
* polling rate: 2b <choice>, 125 Hz = 04, 250 = 03, 500 = 02, 1000 = 01
* top LED colour: 21 01 r g b
* middle LED colour: 21 02 00 00 00 r g b
* bottom LED colour: 21 04 00 00 00 00 00 00 r g b
* LED brightness: 23 <percent>, 0..100
* save: 11 00
See docs/case-studies/steelseries-aerox-3.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x1038, 0x1836
DPI = {
    200: 0x04, 300: 0x06, 400: 0x08, 500: 0x0B, 600: 0x0D, 700: 0x0F, 800: 0x12, 900: 0x14,
    1000: 0x16, 1100: 0x19, 1200: 0x1B, 1300: 0x1D, 1400: 0x20, 1500: 0x22, 1600: 0x24,
    1700: 0x27, 1800: 0x29, 1900: 0x2B, 2000: 0x2E, 2100: 0x30, 2200: 0x32, 2300: 0x34,
    2400: 0x37, 2500: 0x39, 2600: 0x3B, 2700: 0x3E, 2800: 0x40, 2900: 0x42, 3000: 0x45,
    3100: 0x47, 3200: 0x49, 3300: 0x4C, 3400: 0x4E, 3500: 0x50, 3600: 0x53, 3700: 0x55,
    3800: 0x57, 3900: 0x5A, 4000: 0x5C, 4100: 0x5E, 4200: 0x61, 4300: 0x63, 4400: 0x65,
    4500: 0x68, 4600: 0x6A, 4700: 0x6C, 4800: 0x6F, 4900: 0x71, 5000: 0x73, 5100: 0x76,
    5200: 0x78, 5300: 0x7A, 5400: 0x7D, 5500: 0x7F, 5600: 0x81, 5700: 0x84, 5800: 0x86,
    5900: 0x88, 6000: 0x8B, 6100: 0x8D, 6200: 0x8F, 6300: 0x92, 6400: 0x94, 6500: 0x96,
    6600: 0x99, 6700: 0x9B, 6800: 0x9D, 6900: 0xA0, 7000: 0xA2, 7100: 0xA4, 7200: 0xA7,
    7300: 0xA9, 7400: 0xAB, 7500: 0xAD, 7600: 0xB0, 7700: 0xB2, 7800: 0xB4, 7900: 0xB7,
    8000: 0xB9, 8100: 0xBC, 8200: 0xBE, 8300: 0xC0, 8400: 0xC3, 8500: 0xC5,
}
POLLING = {125: 0x04, 250: 0x03, 500: 0x02, 1000: 0x01}
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160), (12, 34, 56))


def set_report(data):
    return bytes([0x21, 0x09, 0x00, 0x02, 0x03, 0x00, len(data), 0])


def sensitivity(d):
    return bytes([0x2D, 0x01, 0x01, DPI[d]])


def polling_rate(hz):
    return bytes([0x2B, POLLING[hz]])


def top_color(r, g, b):
    return bytes([0x21, 0x01, r, g, b])


def middle_color(r, g, b):
    return bytes([0x21, 0x02, 0, 0, 0, r, g, b])


def bottom_color(r, g, b):
    return bytes([0x21, 0x04, 0, 0, 0, 0, 0, 0, r, g, b])


def brightness(v):
    return bytes([0x23, v])


SAVE = bytes([0x11, 0x00])


def actions():
    acts = [(f"sensitivity {d}", sensitivity(d)) for d in DPI]
    acts += [(f"polling rate {hz}", polling_rate(hz)) for hz in (1000, 125, 500, 250, 1000)]
    for name, fn in (("top color", top_color), ("middle color", middle_color), ("bottom color", bottom_color)):
        acts += [(f"{name} {r} {g} {b}", fn(r, g, b)) for r, g, b in COLORS]
    acts += [(f"led brightness {v}", brightness(v)) for v in (0, 10, 25, 40, 55, 70, 85, 100)]
    acts += [("save", SAVE)]
    return acts


def capture(path):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    for label, pkt in actions():
        marks.append({"label": label, "start": t, "end": t + 0.5})
        w.control_out(t + 0.1, set_report(pkt), pkt)
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "aerox3_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("aerox3_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_aerox3_commands(tmp_path):
    p = analyze(capture(tmp_path / "aerox3.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["bottom color", "led brightness", "middle color", "polling rate",
                         "save", "sensitivity", "top color"]
    s = {x.offset: x for x in c["sensitivity"].fields}
    assert (s[0].const, s[1].const, s[2].const) == (0x2D, 0x01, 0x01)
    assert s[3].kind == "value"
    for d in DPI:
        assert c["sensitivity"].encode(d) == sensitivity(d)
    pr = {x.offset: x for x in c["polling rate"].fields}
    assert pr[0].const == 0x2B
    assert pr[1].kind == "lookup" and pr[1].table == {float(k): v for k, v in POLLING.items()}
    for name, start, prefix in (("top color", 2, (0x21, 0x01)),
                                ("middle color", 5, (0x21, 0x02)),
                                ("bottom color", 8, (0x21, 0x04))):
        f = {x.offset: x for x in c[name].fields}
        assert (f[0].const, f[1].const) == prefix
        assert [f[start + i].index for i in range(3)] == [0, 1, 2]
    br = {x.offset: x for x in c["led brightness"].fields}
    assert br[0].const == 0x23 and br[1].kind == "value" and br[1].scale == 1.0
    for v in range(101):
        assert c["led brightness"].encode(v) == brightness(v)
    assert c["save"].template() == SAVE


def test_aerox3_driver_matches_rivalcfg(tmp_path):
    p = analyze(capture(tmp_path / "aerox3.pcap"))
    dev, usb = _driver(p, tmp_path)
    dev.set_sensitivity(8500)
    dev.set_sensitivity(2300)
    dev.set_polling_rate(125)
    dev.set_top_color(10, 20, 30)
    dev.set_middle_color(1, 2, 3)
    dev.set_bottom_color(9, 8, 7)
    dev.set_led_brightness(42)     # never captured
    dev.set_save()
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in usb.ctrl_transfer.call_args_list]
    want = [sensitivity(8500), sensitivity(2300), polling_rate(125), top_color(10, 20, 30),
            middle_color(1, 2, 3), bottom_color(9, 8, 7), brightness(42), SAVE]
    assert sent == [(0x21, 0x09, 0x0200, 0x0003, w) for w in want]


def test_aerox3_lookup():
    hit = lookup(VID, PID)
    assert hit is not None and "Aerox 3" in hit["product"]
    assert any("steelseries-aerox-3" in p.get("url", "") for p in hit["projects"])
