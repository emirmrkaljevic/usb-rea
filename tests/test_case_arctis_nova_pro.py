"""Case study: SteelSeries Arctis Nova Pro Wireless (1038:12e0, 1038:12e5), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/2415c9a/lib/devices/steelseries_arctis_nova_pro_wireless.hpp
with SteelSeriesLegacyDevice in lib/devices/protocols/steelseries_protocol.hpp (GPL-3.0). The
packets below are written from what those files describe, not copied from them:
* every setting is a 31-byte HID output report, report id 0x06, zero padded, followed by the save
  report 06 09, also padded to 31 bytes
* sidetone: 06 39 <device_level> where 0 -> 0, 1..42 -> 1, 43..85 -> 2, 86..128 -> 3
* lights: 06 bf <led_strength> where off -> 1 and on -> 10
* inactive time: 06 c1 <level> where 0 -> 0, 1..2 -> 1, 3..7 -> 2, 8..12 -> 3, 13..22 -> 4,
  23..44 -> 5, 45+ -> 6
* equalizer preset: 06 2e <preset> for presets 0..3
* equalizer: 06 2e 04 (select custom preset 4) followed by 06 33 <10 bands>, each band encoded as
  0x14 + 2 * gain for gain in -10..+10 in 0.5 steps
* battery: query 06 b0 (31 bytes), reply (>= 16 bytes) with raw battery 0..8 in byte 6
  (map(raw, 0, 8, 0, 100) = raw * 100 // 8) and headset status in byte 15: 01 offline, 02 cable
  charging, 08 online.
Not in the reference, and my assumption: the reply is 31 bytes starting with 06 b0, the other reply
bytes are 00, and byte 6 is 00 while the headset is offline. The transport is not part of the
reference either: here the writes are SET_REPORT control transfers to interface 4 (wValue 0x0206)
and the reply comes on interrupt IN endpoint 0x84.
See docs/case-studies/steelseries-arctis-nova-pro-wireless.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x1038, 0x12E0
IFACE, IN = 4, 0x84

SIDETONE_LEVELS = (0, 1, 20, 42, 43, 64, 85, 86, 100, 128)
INACTIVE_MINUTES = (0, 1, 2, 3, 5, 7, 8, 10, 12, 13, 18, 22, 23, 30, 44, 45, 60, 90)
PRESETS = (0, 1, 2, 3, 1, 2)
EQ_GAINS = (
    (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    (3, 2, 1, 0, -1, -2, -3, 0, 2, 4),
    (-6, -4, -2, 0, 2, 4, 6, 4, 2, 0),
    (5, 3, 0, -3, -5, -3, 0, 3, 5, 1),
    (-10, -5, 0, 5, 10, -2.5, 2.5, -0.5, 0.5, 7.5),
    (1.5, -1.5, 4.5, -4.5, 8, -8, 6.5, -6.5, 9.5, -9.5),
)


def pad(b):
    return bytes(b) + bytes(31 - len(b))


def set_report(data):
    return bytes([0x21, 0x09, 0x06, 0x02, IFACE, 0x00, len(data), 0])


def sidetone(level):
    if level == 0:
        d = 0
    elif level <= 42:
        d = 1
    elif level <= 85:
        d = 2
    else:
        d = 3
    return pad([0x06, 0x39, d])


def lights(on):
    return pad([0x06, 0xBF, 10 if on else 1])


def inactive_time(minutes):
    if minutes >= 45:
        lv = 6
    elif minutes >= 23:
        lv = 5
    elif minutes >= 13:
        lv = 4
    elif minutes >= 8:
        lv = 3
    elif minutes >= 3:
        lv = 2
    elif minutes > 0:
        lv = 1
    else:
        lv = 0
    return pad([0x06, 0xC1, lv])


def eq_preset(preset):
    return pad([0x06, 0x2E, preset])


def eq_packets(bands):
    return [pad([0x06, 0x2E, 0x04]), pad([0x06, 0x33] + [int(0x14 + 2 * g) for g in bands])]


SAVE = pad([0x06, 0x09])
BATTERY = pad([0x06, 0xB0])


def battery_reply(raw, status):
    b = bytearray(31)
    b[0], b[1] = 0x06, 0xB0
    b[6] = 0 if status == 0x01 else raw
    b[15] = status
    return bytes(b)


# Interleaved discharging (0x08), charging (0x02), and offline (0x01) polls across all 9 raw levels 0..8
POLLS = [
    (8, 0x08), (7, 0x02), (6, 0x08), (5, 0x02), (4, 0x08), (3, 0x02), (2, 0x08), (1, 0x02), (0, 0x08),
    (0, 0x02), (1, 0x08), (2, 0x02), (3, 0x08), (4, 0x02),
    (0, 0x01), (0, 0x01), (0, 0x01), (0, 0x01), (0, 0x01),
    (5, 0x08), (6, 0x02), (7, 0x08), (8, 0x02), (7, 0x08), (6, 0x02), (5, 0x08), (4, 0x02),
]


def capture(path):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    acts = [(f"sidetone {lv}", [sidetone(lv), SAVE]) for lv in SIDETONE_LEVELS]
    acts += [(f"lights {on}", [lights(on), SAVE]) for on in (0, 1, 0, 1)]
    acts += [(f"inactive time {m}", [inactive_time(m), SAVE]) for m in INACTIVE_MINUTES]
    acts += [(f"eq preset {p}", [eq_preset(p), SAVE]) for p in PRESETS]
    acts += [("eq " + " ".join(f"{g:g}" for g in bands), eq_packets(bands)) for bands in EQ_GAINS]
    marks = []
    for label, pkts in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        for i, pkt in enumerate(pkts):
            w.control_out(t + 0.1 + 0.02 * i, set_report(pkt), pkt)
        t += 1.0
    t = 1_760_000_000.0 + 0.5 + 0.7
    for raw, status in POLLS:
        w.control_out(t, set_report(BATTERY), BATTERY)
        w.in_(t + 0.02, IN, battery_reply(raw, status))
        at = {"start": t + 0.1, "end": t + 0.1}
        if status == 0x01:
            marks.append({"label": "seen battery unavailable", **at})
        else:
            marks.append({"label": f"seen battery {raw * 100 // 8}", **at})
            marks.append({"label": f"seen charging {'on' if status == 0x02 else 'off'}", **at})
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def proto(tmp_path_factory):
    return analyze(capture(tmp_path_factory.mktemp("nova_pro") / "nova_pro.pcap"))


def test_nova_pro_commands(proto):
    assert (proto.vid, proto.pid) == (VID, PID)
    c = {x.name: x for x in proto.commands}
    assert sorted(c) == ["eq", "eq preset", "inactive time", "lights", "sidetone"]
    for name in ("sidetone", "lights", "inactive time", "eq preset"):
        assert len(c[name].steps) == 1 and c[name].steps[0].template() == SAVE
    assert [b["payload"] for b in proto.background] == [BATTERY.hex(" ")]


def test_nova_pro_sidetone(proto):
    s = {x.name: x for x in proto.commands}["sidetone"]
    for level in range(129):
        assert s.encode_all(level) == [sidetone(level), SAVE]


def test_nova_pro_lights(proto):
    li = {x.name: x for x in proto.commands}["lights"]
    assert li.encode_all(0) == [lights(False), SAVE]
    assert li.encode_all(1) == [lights(True), SAVE]


def test_nova_pro_inactive_time(proto):
    it = {x.name: x for x in proto.commands}["inactive time"]
    f = {x.offset: x for x in it.fields}[2]
    assert f.kind == "lookup" and f.stepwise is True
    for m in range(100):
        assert it.encode_all(m) == [inactive_time(m), SAVE]


def test_nova_pro_eq_preset(proto):
    ep = {x.name: x for x in proto.commands}["eq preset"]
    for p in range(4):
        assert ep.encode_all(p) == [eq_preset(p), SAVE]


def test_nova_pro_eq(proto):
    eq = {x.name: x for x in proto.commands}["eq"]
    unseen = (-7.5, -3.5, 0, 1.5, 4, -1, 2.5, 6, -9, 10)
    assert eq.encode_all(*unseen) == eq_packets(unseen)


def test_nova_pro_battery_and_multi_state_status(proto):
    r = proto.responses[0]
    assert r.query == "poll 1" and r.endpoint == IN and r.length == 31
    # status byte 15 has three states (01 offline, 02 charging, 08 online): 01 is set aside as
    # absent, and charging is named on bit 1 of the remaining replies (02 vs 08)
    assert r.absent and (r.absent["offset"], r.absent["value"], r.absent["count"]) == (15, 0x01, 5)
    f = {x.offset: x for x in r.fields}
    assert f[6].name == "battery" and f[6].ratio == (100, 8) and f[6].bias == 0
    assert f[15].name == "charging" and (f[15].bit_offset, f[15].bit_width) == (1, 1)
    assert all(o["matched"] for o in proto.observations)


def test_nova_pro_driver(proto, tmp_path):
    path = tmp_path / "nova_pro_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("nova_pro_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    d = mod.Device(dev, handshake=False)
    d.set_sidetone(50)
    d.set_lights(1)
    d.set_inactive_time(25)
    d.set_eq_preset(2)
    unseen = (-2.5, 0, 3.5, -1, 5, 2, -4.5, 1.5, 0.5, -6)
    d.set_eq(*unseen)
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in dev.ctrl_transfer.call_args_list]
    want = [sidetone(50), SAVE, lights(True), SAVE, inactive_time(25), SAVE, eq_preset(2), SAVE, *eq_packets(unseen)]
    assert sent == [(0x21, 0x09, 0x0206, IFACE, x) for x in want]
    replies = [battery_reply(raw, st) for raw in range(9) for st in (0x08, 0x02)] + [battery_reply(0, 0x01)]
    dev.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    for raw in range(9):
        for st in (0x08, 0x02):
            got = d.query_poll_1()
            assert got["ok"] and got["battery"] == raw * 100 // 8 and got["charging"] is (st == 0x02) and "absent" not in got
    off = d.query_poll_1()
    assert off["ok"] and off["battery"] is None and off["charging"] is None and off["absent"] == "battery unavailable"


def test_nova_pro_lookup():
    from usb_rea import lookup
    for pid in (0x12E0, 0x12E5):
        a = lookup.lookup(VID, pid)
        assert a["status"] == "documented" and a["projects"][0]["project"] == "HeadsetControl"
        assert a["projects"][-1]["url"].endswith("case-studies/steelseries-arctis-nova-pro-wireless.md")
