"""Case study: SteelSeries Prime (1038:182e, 182a, 1856), as described by rivalcfg.

Reference: https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/prime.py
(WTFPL). The packets below are written from that profile and the handlers it names:
* every setting is a HID output report, report id 0, built as command + value (+ suffix), no padding
* sensitivity with one preset: 61 <count 1> <selected preset 0> <dpi / 50 as u16le>
  (multidpi_range, input 50..18000 step 50, output 1..0x168, dpi_length_byte 2, first_preset 0)
* polling rate: 5d <choice>, 125 Hz = 04, 250 = 03, 500 = 02, 1000 = 01
* wheel LED colour: 62 01 r g b, then five zero RGB triplets and ff (command_suffix)
* wheel LED brightness: 5f <brightness as u16le>, 0..256
* save: 59
See docs/case-studies/steelseries-prime.md.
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

VID, PID = 0x1038, 0x182E
FAMILY = (0x182E, 0x182A, 0x1856)
POLLING = {125: 0x04, 250: 0x03, 500: 0x02, 1000: 0x01}
DPIS = [50, 200, 400, 800, 1200, 1600, 2400, 3200, 6400, 9000, 12000, 18000]
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160), (12, 34, 56))
BRIGHT = [0, 32, 64, 96, 128, 160, 200, 224, 256]


def set_report(data):
    return bytes([0x21, 0x09, 0x00, 0x02, 0x00, 0x00, len(data), 0])


def sensitivity(d):
    return bytes([0x61, 0x01, 0x00]) + (d // 50).to_bytes(2, "little")


def polling_rate(hz):
    return bytes([0x5D, POLLING[hz]])


def color(r, g, b):
    return bytes([0x62, 0x01, r, g, b] + [0] * 15 + [0xFF])


def brightness(v):
    return bytes([0x5F]) + v.to_bytes(2, "little")


SAVE = bytes([0x59])


def actions():
    acts = [(f"sensitivity {d}", sensitivity(d)) for d in DPIS]
    acts += [(f"polling rate {hz}", polling_rate(hz)) for hz in (1000, 125, 500, 250, 1000)]
    acts += [(f"color {r} {g} {b}", color(r, g, b)) for r, g, b in COLORS]
    acts += [(f"led brightness {v}", brightness(v)) for v in BRIGHT]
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
    path = tmp_path / "prime_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("prime_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_prime_commands(tmp_path):
    p = analyze(capture(tmp_path / "prime.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["color", "led brightness", "polling rate", "save", "sensitivity"]
    f = {x.offset: x for x in c["sensitivity"].fields}
    assert (f[0].const, f[1].const, f[2].const) == (0x61, 0x01, 0x00)
    assert f[3].kind == "value" and f[3].width == 2 and f[3].endian == "le"
    assert abs(f[3].scale - 0.02) < 1e-9 and f[3].bias == 0
    for d in range(50, 18001, 50):
        assert c["sensitivity"].encode(d) == sensitivity(d)
    pr = {x.offset: x for x in c["polling rate"].fields}
    assert pr[1].kind == "lookup" and pr[1].table == {float(k): v for k, v in POLLING.items()}
    col = {x.offset: x for x in c["color"].fields}
    assert (col[0].const, col[1].const, col[20].const) == (0x62, 0x01, 0xFF)
    assert [col[i].index for i in (2, 3, 4)] == [0, 1, 2]
    br = {x.offset: x for x in c["led brightness"].fields}
    assert br[0].const == 0x5F and br[1].kind == "value" and br[1].width == 2 and br[1].endian == "le"
    for v in range(257):
        assert c["led brightness"].encode(v) == brightness(v)
    assert c["save"].template() == SAVE


def test_prime_driver_matches_rivalcfg(tmp_path):
    p = analyze(capture(tmp_path / "prime.pcap"))
    dev, usb = _driver(p, tmp_path)
    dev.set_sensitivity(18000)
    dev.set_sensitivity(750)          # never captured
    dev.set_polling_rate(125)
    dev.set_color(10, 20, 30)         # never captured
    dev.set_led_brightness(256)
    dev.set_save()
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in usb.ctrl_transfer.call_args_list]
    want = [sensitivity(18000), sensitivity(750), polling_rate(125), color(10, 20, 30), brightness(256), SAVE]
    assert sent == [(0x21, 0x09, 0x0200, 0x0000, w) for w in want]


def test_prime_lookup():
    for pid in FAMILY:
        hit = lookup(VID, pid)
        assert hit is not None and "Prime" in hit["product"]
    hit = lookup(VID, PID)
    assert any("steelseries-prime" in p.get("url", "") for p in hit["projects"])
