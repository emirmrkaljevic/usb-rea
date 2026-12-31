"""Case study: SteelSeries Rival 110 / Rival 106 (1038:1729, 1816), as described by rivalcfg.

Reference: https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival110.py
(WTFPL). The packets below are written from that profile and the handlers it names:
* every setting is a HID output report, report id 0, padded with zeros to 32 bytes
* sensitivity preset 1: 03 01 <choice>, preset 2: 03 02 <choice>. The choice comes from the
  PMW3326 table, 200 to 7200 DPI in steps of 100
* polling rate: 04 00 <choice>, 125 Hz = 04, 250 = 03, 500 = 02, 1000 = 01
* LED colour: 05 00 r g b
* light effect: 07 00 <effect>, steady = 01, 02, breath = 03, 04
* button 6 mode: 0b <mode>, dpi = 00, os = 01
* save: 09 00
See docs/case-studies/steelseries-rival-110.md.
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

VID, PID = 0x1038, 0x1729
FAMILY = (0x1729, 0x1816)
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
}
POLLING = {125: 0x04, 250: 0x03, 500: 0x02, 1000: 0x01}
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160), (12, 34, 56))


def pad(b):
    return bytes(b) + bytes(32 - len(b))


def set_report(data):
    return bytes([0x21, 0x09, 0x00, 0x02, 0x00, 0x00, len(data), 0])


def sensitivity(preset, d):
    return pad([0x03, preset, DPI[d]])


def polling_rate(hz):
    return pad([0x04, 0x00, POLLING[hz]])


def color(r, g, b):
    return pad([0x05, 0x00, r, g, b])


def light_effect(v):
    return pad([0x07, 0x00, v])


def btn6_mode(v):
    return pad([0x0B, v])


SAVE = pad([0x09, 0x00])


def capture(path):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    acts = []
    for preset in (1, 2):
        acts += [(f"sensitivity{preset} {d}", sensitivity(preset, d)) for d in DPI]
    acts += [(f"polling rate {hz}", polling_rate(hz)) for hz in (1000, 125, 500, 250, 1000)]
    acts += [(f"color {r} {g} {b}", color(r, g, b)) for r, g, b in COLORS]
    acts += [(f"light effect {v}", light_effect(v)) for v in (1, 3, 2, 4, 1, 3)]
    acts += [(f"btn6 mode {v}", btn6_mode(v)) for v in (0, 1, 0, 1)]
    acts += [("save", SAVE)]
    for label, pkt in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        w.control_out(t + 0.1, set_report(pkt), pkt)
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "rival110_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("rival110_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_rival110_commands(tmp_path):
    p = analyze(capture(tmp_path / "rival110.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["btn6 mode", "color", "light effect", "polling rate", "save",
                         "sensitivity1", "sensitivity2"]
    for preset, name in ((1, "sensitivity1"), (2, "sensitivity2")):
        f = {x.offset: x for x in c[name].fields}
        assert (f[0].const, f[1].const) == (0x03, preset)
        assert f[2].kind == "value"
        assert len(c[name].template()) == 32
        for d in DPI:
            assert c[name].encode(d) == sensitivity(preset, d)
    pr = {x.offset: x for x in c["polling rate"].fields}
    assert (pr[0].const, pr[1].const) == (0x04, 0x00)
    assert pr[2].kind == "lookup" and pr[2].table == {float(k): v for k, v in POLLING.items()}
    col = {x.offset: x for x in c["color"].fields}
    assert (col[0].const, col[1].const) == (0x05, 0x00)
    assert [col[i].index for i in (2, 3, 4)] == [0, 1, 2]
    assert len(c["save"].template()) == 32
    assert c["save"].template() == SAVE


def test_rival110_driver_matches_rivalcfg(tmp_path):
    p = analyze(capture(tmp_path / "rival110.pcap"))
    dev, usb = _driver(p, tmp_path)
    dev.set_sensitivity1(7200)
    dev.set_sensitivity2(2300)
    dev.set_polling_rate(250)
    dev.set_color(10, 20, 30)
    dev.set_light_effect(4)
    dev.set_btn6_mode(1)
    dev.set_save()
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in usb.ctrl_transfer.call_args_list]
    want = [sensitivity(1, 7200), sensitivity(2, 2300), polling_rate(250), color(10, 20, 30),
            light_effect(4), btn6_mode(1), SAVE]
    assert sent == [(0x21, 0x09, 0x0200, 0x0000, w) for w in want]


def test_rival110_lookup():
    for pid in FAMILY:
        hit = lookup(VID, pid)
        assert hit is not None and "Rival 1" in hit["product"]
    hit = lookup(VID, PID)
    assert any("steelseries-rival-110" in p.get("url", "") for p in hit["projects"])
