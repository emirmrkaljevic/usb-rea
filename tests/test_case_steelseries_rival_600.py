"""Case study: SteelSeries Rival 600 (1038:1724, 172e), as described by rivalcfg.

Reference: https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival600.py
(WTFPL). The packets below are written from that profile and the handlers it names:
* sensitivity preset 1: 03 00 01 <dpi / 100 - 1> 00 42 (output report, 100..12000 DPI in steps of 100)
* sensitivity preset 2: 03 00 02 <dpi / 100 - 1> 00 42
* polling rate: 04 00 <choice> (output report), 125 Hz = 04, 250 = 03, 500 = 02, 1000 = 01
* wheel and logo LED colours (Feature report 05 00 + 28-byte rgbgradient header + 7-byte solid body):
  led_id at offsets 2 and 7 (0x00 wheel, 0x01 logo), duration 1000 ms (u16le at offset 8), repeat=1 at 24,
  color_count=1 at 29, and the RGB triplet repeated at offsets 30..32 and 33..35 followed by 0x00
* save: 09 00 (output report).
The same profile covers the Dota 2 Edition (1038:172e).
See docs/case-studies/steelseries-rival-600.md.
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

VID, PID = 0x1038, 0x1724
POLLING = {125: 0x04, 250: 0x03, 500: 0x02, 1000: 0x01}
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160), (12, 34, 56))
FAMILY = (0x1724, 0x172E)


def set_report(data, report_type=0x02):
    return bytes([0x21, 0x09, 0x00, report_type, 0x00, 0x00, len(data), 0])


def sensitivity(preset, dpi):
    return bytes([0x03, 0x00, preset, dpi // 100 - 1, 0x00, 0x42])


def polling_rate(hz):
    return bytes([0x04, 0x00, POLLING[hz]])


def solid_color(led_id, r, g, b):
    hdr = bytearray(28)
    hdr[0] = led_id
    hdr[5] = led_id
    hdr[6:8] = struct.pack("<H", 1000)
    hdr[22] = 0x01
    hdr[23] = 0x00
    hdr[27] = 0x01
    body = bytes([r, g, b, r, g, b, 0x00])
    return bytes([0x05, 0x00]) + bytes(hdr) + body


SAVE = bytes([0x09, 0x00])


def actions():
    acts = [(f"sensitivity1 {d}", 0x02, sensitivity(1, d))
            for d in (100, 400, 800, 1600, 3200, 6400, 9600, 12000)]
    acts += [(f"sensitivity2 {d}", 0x02, sensitivity(2, d))
             for d in (200, 1000, 2400, 4800, 8000, 11900)]
    acts += [(f"polling rate {hz}", 0x02, polling_rate(hz)) for hz in (1000, 125, 500, 250, 1000)]
    for r, g, b in COLORS:
        acts.append((f"wheel color {r} {g} {b}", 0x03, solid_color(0x00, r, g, b)))
        acts.append((f"logo color {r} {g} {b}", 0x03, solid_color(0x01, r, g, b)))
    acts += [("save", 0x02, SAVE)]
    return acts


def capture(path):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    for label, rt, pkt in actions():
        marks.append({"label": label, "start": t, "end": t + 0.5})
        w.control_out(t + 0.1, set_report(pkt, rt), pkt)
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "rival600_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("rival600_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_rival600_commands(tmp_path):
    p = analyze(capture(tmp_path / "rival600.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["logo color", "polling rate", "save", "sensitivity1", "sensitivity2", "wheel color"]

    for name, preset in (("sensitivity1", 1), ("sensitivity2", 2)):
        f = {x.offset: x for x in c[name].fields}
        assert (f[0].const, f[1].const, f[2].const) == (0x03, 0x00, preset)
        assert (f[4].const, f[5].const) == (0x00, 0x42)
        assert f[3].kind == "value" and (f[3].scale, f[3].bias) == (0.01, -1.0)
        for dpi in range(100, 12001, 100):  # every step rivalcfg accepts, captured or not
            assert c[name].encode(dpi) == sensitivity(preset, dpi)

    pr = {x.offset: x for x in c["polling rate"].fields}
    assert pr[2].kind == "lookup" and pr[2].table == {float(k): v for k, v in POLLING.items()}
    for hz in POLLING:
        assert c["polling rate"].encode(hz) == polling_rate(hz)

    for name, led_id in (("wheel color", 0x00), ("logo color", 0x01)):
        f = {x.offset: x for x in c[name].fields}
        assert (f[0].const, f[1].const) == (0x05, 0x00)
        assert (f[2].const, f[7].const) == (led_id, led_id)
        for base in (30, 33):
            assert [(f[base + i].kind, f[base + i].index, f[base + i].scale, f[base + i].bias) for i in range(3)] == \
                [("value", i, 1.0, 0.0) for i in range(3)]
        for rgb in ((9, 99, 199), (255, 255, 255), (1, 2, 3)):
            assert c[name].encode(*rgb) == solid_color(led_id, *rgb)

    assert c["save"].template() == SAVE


def test_rival600_driver(tmp_path):
    p = analyze(capture(tmp_path / "rival600.pcap"))
    dev, usb = _driver(p, tmp_path)
    dev.set_sensitivity1(3500)
    dev.set_sensitivity2(700)
    dev.set_polling_rate(500)
    dev.set_wheel_color(10, 20, 30)
    dev.set_logo_color(1, 2, 3)
    dev.set_save()
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in usb.ctrl_transfer.call_args_list]
    want = [
        (0x0200, sensitivity(1, 3500)),
        (0x0200, sensitivity(2, 700)),
        (0x0200, polling_rate(500)),
        (0x0300, solid_color(0x00, 10, 20, 30)),
        (0x0300, solid_color(0x01, 1, 2, 3)),
        (0x0200, SAVE),
    ]
    assert sent == [(0x21, 0x09, wv, 0x0000, pkt) for wv, pkt in want]


def test_rival600_lookup():
    for pid in FAMILY:
        hit = lookup(VID, pid)
        assert hit is not None and "Rival 600" in hit["product"]
    hit = lookup(VID, PID)
    assert any("steelseries-rival-600" in p.get("url", "") for p in hit["projects"])
