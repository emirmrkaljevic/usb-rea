"""Case study: SteelSeries Rival 3 (1038:1824), as described by rivalcfg.

Reference: https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival3.py
(WTFPL). The packets below are written from that profile and the handlers it names:
* every setting is a HID output report on interface 3, report id 0, built as command + value +
  suffix with no padding (mouse.py _hid_write without packet_length)
* zone colour: 05 00 <zone> r g b 64 (zone 1-3 the strip top to bottom, 4 the logo, 0x64 = 100 %
  brightness as command_suffix)
* polling rate: 04 00 <choice>, 125 Hz = 04, 250 = 03, 500 = 02, 1000 = 01
* sensitivity with one preset: 0b 00 <count 1> <selected preset 1> <dpi byte> (multidpi_range_choice
  with dpi_length_byte 1, first_preset 1), dpi bytes from dpi/truemove_core.py
* save: 09 00
The transfer type is not part of the reference: here it is a SET_REPORT control transfer
(wValue 0x0200), which is what a host without an interrupt OUT endpoint sends.
See docs/case-studies/steelseries-rival-3.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

POLLING = {125: 0x04, 250: 0x03, 500: 0x02, 1000: 0x01}
# a slice of the TrueMove Core table in rivalcfg's dpi/truemove_core.py
DPI = {200: 0x04, 400: 0x08, 500: 0x0B, 800: 0x12, 1000: 0x16, 1200: 0x1B, 1600: 0x24, 2000: 0x2E,
       3200: 0x49, 4000: 0x5C, 6400: 0x94, 8500: 0xC5}
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160))


def set_report(data):
    return bytes([0x21, 0x09, 0x00, 0x02, 0x03, 0x00, len(data), 0])


def zone_color(zone, r, g, b):
    return bytes([0x05, 0x00, zone, r, g, b, 0x64])


def polling_rate(hz):
    return bytes([0x04, 0x00, POLLING[hz]])


def sensitivity(dpi):
    return bytes([0x0B, 0x00, 0x01, 0x01, DPI[dpi]])


SAVE = bytes([0x09, 0x00])


def actions():
    acts = [(f"zone {z} color {r} {g} {b}", zone_color(z, r, g, b)) for z in (1, 2, 3, 4) for r, g, b in COLORS]
    acts += [(f"polling rate {hz}", polling_rate(hz)) for hz in (1000, 125, 500, 250, 1000)]
    acts += [(f"sensitivity {d}", sensitivity(d)) for d in DPI]
    acts += [("save", SAVE)]
    return acts


def capture(path):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x1038, 0x1824)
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
    path = tmp_path / "rival3_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("rival3_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_rival3_zone_color_with_zone_inside_the_label(tmp_path):
    p = analyze(capture(tmp_path / "rival3.pcap"))
    assert (p.vid, p.pid) == (0x1038, 0x1824)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["polling rate", "save", "sensitivity", "zone color"]
    z = c["zone color"]
    f = {x.offset: x for x in z.fields}
    assert (f[0].const, f[1].const, f[6].const) == (0x05, 0x00, 0x64)
    assert [(f[i].kind, f[i].index, f[i].scale, f[i].bias) for i in (2, 3, 4, 5)] == \
        [("value", i, 1.0, 0.0) for i in range(4)]
    assert z.setup == set_report(zone_color(1, 0, 0, 0)) and z.confidence == 1.0
    for zone, rgb in ((1, (9, 99, 199)), (3, (255, 255, 255)), (4, (1, 2, 3))):   # never captured
        assert z.encode(zone, *rgb) == zone_color(zone, *rgb)


def test_rival3_polling_rate_is_a_lookup(tmp_path):
    p = analyze(capture(tmp_path / "rival3.pcap"))
    c = {c.name: c for c in p.commands}
    pr = {x.offset: x for x in c["polling rate"].fields}
    # 1000 Hz captured twice once made round(hz * -0.003 + 3.97) look like a fit
    assert pr[2].kind == "lookup" and pr[2].table == {float(k): v for k, v in POLLING.items()}
    for hz in POLLING:
        assert c["polling rate"].encode(hz) == polling_rate(hz)


def test_rival3_sensitivity_near_linear_table(tmp_path):
    p = analyze(capture(tmp_path / "rival3.pcap"))
    c = {c.name: c for c in p.commands}
    s = c["sensitivity"]
    f = {x.offset: x for x in s.fields}
    assert [f[i].const for i in (0, 1, 2, 3)] == [0x0B, 0x00, 0x01, 0x01]
    # TrueMove Core bytes are close to dpi * 7 / 300, but no line hits every entry: the fit misses
    # 3200 by one, so that one is sent as captured
    assert f[4].kind == "value" and (f[4].scale, f[4].bias) == (0.0233, -1.0)
    assert f[4].table == {3200.0: 0x49}
    for d in DPI:
        assert s.encode(d) == sensitivity(d)
    # entries of the reference table that were not captured
    for d, b in ((300, 0x06), (600, 0x0D), (1100, 0x19), (2400, 0x37), (7200, 0xA7)):
        assert s.encode(d)[4] == b
    # a limit: over the whole 84-entry table, 11 values that were not captured come out one too
    # high, 5000 among them (the reference has 0x73)
    assert s.encode(5000)[4] == 0x74
    assert "sent as captured for 3200→0x49" in render(p)


def test_rival3_driver(tmp_path):
    p = analyze(capture(tmp_path / "rival3.pcap"))
    dev, usb = _driver(p, tmp_path)
    dev.set_zone_color(2, 10, 20, 30)
    dev.set_polling_rate(250)
    dev.set_sensitivity(3200)
    dev.set_sensitivity(1100)
    dev.set_save()
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in usb.ctrl_transfer.call_args_list]
    want = [zone_color(2, 10, 20, 30), polling_rate(250), sensitivity(3200),
            bytes([0x0B, 0x00, 0x01, 0x01, 0x19]), SAVE]
    assert sent == [(0x21, 0x09, 0x0200, 0x0003, w) for w in want]
