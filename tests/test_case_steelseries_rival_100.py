"""Case study: SteelSeries Rival 100 / Rival 105 (1038:1702 and family), as described by rivalcfg.

Reference: https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival100.py
(WTFPL). The packets below are written from that profile and the handlers it names:
* every setting is a HID output report, report id 0, built as command + value with no padding
* sensitivity preset 1: 03 01 <choice>, preset 2: 03 02 <choice>; non-linear 8-step DPI table:
  250=08, 500=07, 1000=06, 1250=05, 1500=04, 1750=03, 2000=02, 4000=01
* polling rate: 04 00 <choice>, 125 Hz = 04, 250 = 03, 500 = 02, 1000 = 01
* LED colour: 05 00 r g b
* light effect: 07 00 <effect>, steady = 01, 02, breath = 03, 04
* button 6 mode: 0b <mode>, dpi = 00, os = 01
* save: 09 00
The same profile covers 1038:170a, 170b, 170c and 1814 (Rival 105).
See docs/case-studies/steelseries-rival-100.md.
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

VID, PID = 0x1038, 0x1702
DPI_MAP = {250: 0x08, 500: 0x07, 1000: 0x06, 1250: 0x05, 1500: 0x04, 1750: 0x03, 2000: 0x02, 4000: 0x01}
POLLING = {125: 0x04, 250: 0x03, 500: 0x02, 1000: 0x01}
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160), (12, 34, 56))
FAMILY = (0x1702, 0x170A, 0x170B, 0x170C, 0x1814)


def set_report(data):
    return bytes([0x21, 0x09, 0x00, 0x02, 0x00, 0x00, len(data), 0])


def sensitivity(preset, dpi):
    return bytes([0x03, preset, DPI_MAP[dpi]])


def polling_rate(hz):
    return bytes([0x04, 0x00, POLLING[hz]])


def color(r, g, b):
    return bytes([0x05, 0x00, r, g, b])


def light_effect(v):
    return bytes([0x07, 0x00, v])


def btn6_mode(mode):
    return bytes([0x0B, mode])


SAVE = bytes([0x09, 0x00])


def actions():
    acts = [(f"sensitivity1 {d}", sensitivity(1, d)) for d in DPI_MAP]
    acts += [(f"sensitivity2 {d}", sensitivity(2, d)) for d in DPI_MAP]
    acts += [(f"polling rate {hz}", polling_rate(hz)) for hz in (1000, 125, 500, 250, 1000)]
    acts += [(f"color {r} {g} {b}", color(r, g, b)) for r, g, b in COLORS]
    acts += [(f"light effect {v}", light_effect(v)) for v in (1, 3, 2, 4, 1)]
    acts += [(f"btn6 mode {m}", btn6_mode(m)) for m in (0, 1, 0, 1)]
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
    path = tmp_path / "rival100_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("rival100_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_rival100_commands(tmp_path):
    p = analyze(capture(tmp_path / "rival100.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["btn6 mode", "color", "light effect", "polling rate",
                         "save", "sensitivity1", "sensitivity2"]

    want_dpi = {float(k): v for k, v in DPI_MAP.items()}
    for name, preset in (("sensitivity1", 1), ("sensitivity2", 2)):
        f = {x.offset: x for x in c[name].fields}
        assert (f[0].const, f[1].const) == (0x03, preset)
        assert f[2].kind == "lookup" and f[2].table == want_dpi
        for dpi in DPI_MAP:
            assert c[name].encode(dpi) == sensitivity(preset, dpi)

    pr = {x.offset: x for x in c["polling rate"].fields}
    assert pr[2].kind == "lookup" and pr[2].table == {float(k): v for k, v in POLLING.items()}
    for hz in POLLING:
        assert c["polling rate"].encode(hz) == polling_rate(hz)

    col = {x.offset: x for x in c["color"].fields}
    assert (col[0].const, col[1].const) == (0x05, 0x00)
    assert [(col[i].kind, col[i].index, col[i].scale, col[i].bias) for i in (2, 3, 4)] == \
        [("value", i, 1.0, 0.0) for i in range(3)]
    for rgb in ((9, 99, 199), (255, 255, 255), (1, 2, 3)):
        assert c["color"].encode(*rgb) == color(*rgb)

    fx = {x.offset: x for x in c["light effect"].fields}
    assert (fx[0].const, fx[1].const) == (0x07, 0x00)
    assert fx[2].kind == "value" and (fx[2].scale, fx[2].bias) == (1.0, 0.0)

    b6 = {x.offset: x for x in c["btn6 mode"].fields}
    assert b6[0].const == 0x0B and b6[1].kind == "value" and (b6[1].scale, b6[1].bias) == (1.0, 0.0)

    assert c["save"].template() == SAVE


def test_rival100_driver(tmp_path):
    p = analyze(capture(tmp_path / "rival100.pcap"))
    dev, usb = _driver(p, tmp_path)
    dev.set_sensitivity1(1750)
    dev.set_sensitivity2(4000)
    dev.set_polling_rate(250)
    dev.set_color(10, 20, 30)
    dev.set_light_effect(4)
    dev.set_btn6_mode(1)
    dev.set_save()
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in usb.ctrl_transfer.call_args_list]
    want = [sensitivity(1, 1750), sensitivity(2, 4000), polling_rate(250), color(10, 20, 30),
            light_effect(4), btn6_mode(1), SAVE]
    assert sent == [(0x21, 0x09, 0x0200, 0x0000, w) for w in want]


def test_rival100_lookup():
    for pid in FAMILY:
        hit = lookup(VID, pid)
        assert hit is not None and "Rival 10" in hit["product"]
    hit = lookup(VID, PID)
    assert any("steelseries-rival-100" in p.get("url", "") for p in hit["projects"])
