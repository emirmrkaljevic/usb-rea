"""Case study: SteelSeries Rival 300 / Rival (1038:1710 and the Rival 300 family), as described by rivalcfg.

Reference: https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival300.py
(WTFPL). The packets below are written from that profile and the handlers it names:
* every setting is a HID output report, report id 0, built as command + value with no padding
* sensitivity preset 1: 03 01 <dpi / 50>, preset 2: 03 02 <dpi / 50>; 50..6500 DPI in steps of 50
  map to 0x01..0x82 (range handler)
* polling rate: 04 00 <choice>, 125 Hz = 04, 250 = 03, 500 = 02, 1000 = 01
* logo LED colour: 08 01 r g b; wheel LED colour: 08 02 r g b
* logo light effect: 07 01 <effect>, steady = 01, 02, breath = 03, 04
* save: 09 00
The same profile covers 1038:1384, 1392, 1712, 171c, 1394, 171a, 1716, 1714 and 1718.
The transfer type is not part of the reference: here it is a SET_REPORT control transfer
(wValue 0x0200) on interface 0, the endpoint the profile names.
See docs/case-studies/steelseries-rival-300.md.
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

VID, PID = 0x1038, 0x1710
POLLING = {125: 0x04, 250: 0x03, 500: 0x02, 1000: 0x01}
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160), (12, 34, 56))
FAMILY = (0x1384, 0x1392, 0x1710, 0x1712, 0x171C, 0x1394, 0x171A, 0x1716, 0x1714, 0x1718)


def set_report(data):
    return bytes([0x21, 0x09, 0x00, 0x02, 0x00, 0x00, len(data), 0])


def sensitivity(preset, dpi):
    return bytes([0x03, preset, dpi // 50])


def polling_rate(hz):
    return bytes([0x04, 0x00, POLLING[hz]])


def color(zone, r, g, b):
    return bytes([0x08, zone, r, g, b])


def logo_effect(v):
    return bytes([0x07, 0x01, v])


SAVE = bytes([0x09, 0x00])


def actions():
    acts = [(f"sensitivity1 {d}", sensitivity(1, d))
            for d in (50, 400, 800, 1250, 1600, 2400, 3200, 4500, 5700, 6500)]
    acts += [(f"sensitivity2 {d}", sensitivity(2, d)) for d in (100, 600, 1000, 1800, 2600, 3500, 4800, 6200)]
    acts += [(f"polling rate {hz}", polling_rate(hz)) for hz in (1000, 125, 500, 250, 1000)]
    for r, g, b in COLORS:
        acts.append((f"logo color {r} {g} {b}", color(1, r, g, b)))
        acts.append((f"wheel color {r} {g} {b}", color(2, r, g, b)))
    acts += [(f"logo light effect {v}", logo_effect(v)) for v in (1, 3, 2, 4, 1)]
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
    path = tmp_path / "rival300_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("rival300_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_rival300_commands(tmp_path):
    p = analyze(capture(tmp_path / "rival300.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["logo color", "logo light effect", "polling rate", "save",
                         "sensitivity1", "sensitivity2", "wheel color"]

    for name, preset in (("sensitivity1", 1), ("sensitivity2", 2)):
        f = {x.offset: x for x in c[name].fields}
        assert (f[0].const, f[1].const) == (0x03, preset)
        assert f[2].kind == "value" and (f[2].scale, f[2].bias) == (0.02, 0.0)
        for dpi in range(50, 6501, 50):  # every step rivalcfg accepts, captured or not
            assert c[name].encode(dpi) == sensitivity(preset, dpi)

    pr = {x.offset: x for x in c["polling rate"].fields}
    assert pr[2].kind == "lookup" and pr[2].table == {float(k): v for k, v in POLLING.items()}
    for hz in POLLING:
        assert c["polling rate"].encode(hz) == polling_rate(hz)

    for name, zone in (("logo color", 1), ("wheel color", 2)):
        f = {x.offset: x for x in c[name].fields}
        assert (f[0].const, f[1].const) == (0x08, zone)
        assert [(f[i].kind, f[i].index, f[i].scale, f[i].bias) for i in (2, 3, 4)] == \
            [("value", i, 1.0, 0.0) for i in range(3)]
        for rgb in ((9, 99, 199), (255, 255, 255), (1, 2, 3)):  # never captured
            assert c[name].encode(*rgb) == color(zone, *rgb)

    fx = {x.offset: x for x in c["logo light effect"].fields}
    assert (fx[0].const, fx[1].const) == (0x07, 0x01)
    assert fx[2].kind == "value" and (fx[2].scale, fx[2].bias) == (1.0, 0.0)

    assert c["save"].template() == SAVE


def test_rival300_driver(tmp_path):
    p = analyze(capture(tmp_path / "rival300.pcap"))
    dev, usb = _driver(p, tmp_path)
    dev.set_sensitivity1(3000)
    dev.set_sensitivity2(150)
    dev.set_polling_rate(250)
    dev.set_logo_color(10, 20, 30)
    dev.set_wheel_color(1, 2, 3)
    dev.set_logo_light_effect(4)
    dev.set_save()
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in usb.ctrl_transfer.call_args_list]
    want = [sensitivity(1, 3000), sensitivity(2, 150), polling_rate(250), color(1, 10, 20, 30),
            color(2, 1, 2, 3), logo_effect(4), SAVE]
    assert sent == [(0x21, 0x09, 0x0200, 0x0000, w) for w in want]


def test_rival300_lookup():
    for pid in FAMILY:
        hit = lookup(VID, pid)
        assert hit is not None and "Rival" in hit["product"]
    hit = lookup(VID, PID)
    assert any("steelseries-rival-300" in p.get("url", "") for p in hit["projects"])
