"""Case study: Logitech G535 (046d:0ac4), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/logitech_g535.hpp
with HIDPPDevice in lib/devices/protocols/hidpp_protocol.hpp, the G535 calibration in
lib/devices/protocols/logitech_calibrations.hpp and map() in lib/devices/device_utils.hpp
(GPL-3.0). The packets below are written from what those files describe, not copied from them.
Every message is a 20-byte HID++ long message, 11 ff and the feature bytes, zero padded:
* sidetone: 11 ff 04 1d <byte>, the app level 0..128 mapped to 0..100 with map(), which scales
  with whole numbers and drops the fraction (level * 100 // 128). The headset answers with the
  same bytes, and HeadsetControl checks reply byte 4
* inactive time: 11 ff 05 2d <minutes>, the minutes first moved up to the next time the headset
  knows (0, 1, 2, 5, 10, 15 or 30; 16 and more is 30). Answered the same way
* battery: query 11 ff 05 0d. Reply bytes 4 and 5 are the voltage in millivolts (big-endian),
  byte 6 the state, 01 discharging and 03 charging. The percentage comes from the voltage through
  six points (100 at 4175 mV, 50 at 3817, 30 at 3766, 20 at 3730, 5 at 3664, 0 at 3310), straight
  between two of them with the fraction dropped. Below the lowest point (3310 mV) HeadsetControl
  says the battery is unavailable
The transport is not part of the reference: here each message goes out as interrupt OUT on
endpoint 0x04, and the replies (20 bytes) come on interrupt IN endpoint 0x84.
See docs/case-studies/logitech-g535.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x046D, 0x0AC4
OUT, IN = 0x04, 0x84
LEVELS = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120, 2, 77, 110)
MINUTES = (10, 3, 30, 0, 7, 1, 20, 5, 12, 2, 15, 45)
TIMES = (0, 1, 2, 5, 10, 15, 30)
VOLTS = tuple(range(4200, 3309, -10))
STATE = (1, 1, 3, 1, 1, 3, 1, 1, 3, 1)
# the discharge goes on below the lowest calibration point, where the app shows no percentage
LOW = tuple(range(3300, 3249, -10))
CAL = ((4175, 100), (3817, 50), (3766, 30), (3730, 20), (3664, 5), (3310, 0))


def percent(mv):
    if mv >= CAL[0][0]:
        return 100
    for (v1, p1), (v0, p0) in zip(CAL, CAL[1:]):
        if mv >= v0:
            return p0 + int((mv - v0) / (v1 - v0) * (p1 - p0))
    return 0


def hidpp(*b):
    return bytes([0x11, 0xFF, *b]) + bytes(18 - len(b))


def sidetone(level):
    return hidpp(0x04, 0x1D, level * 100 // 128)


def inactive(minutes):
    return hidpp(0x05, 0x2D, next((t for t in TIMES if minutes <= t), 30))


BATTERY = hidpp(0x05, 0x0D)


def battery(mv, state):
    return hidpp(0x05, 0x0D, mv >> 8, mv & 0xFF, state)


def capture(path):
    """Sidetone and inactive time as labelled actions, each answered with the same bytes, while
    the app asks for the battery once a second over a slow discharge. Markers note the battery
    percentage and whether the app said charging, and below 3310 mV that it showed the battery as
    unavailable."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    acts = [(f"sidetone {v}", sidetone(v)) for v in LEVELS]
    acts += [(f"inactive time {m}", inactive(m)) for m in MINUTES]
    marks = []
    for label, pkt in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        w.out(t + 0.1, OUT, pkt, xtype=1)
        w.in_(t + 0.105, IN, pkt)
        t += 1.0
    t = 1_760_000_000.0 + 0.5 + 0.6
    for k in range(2 * len(VOLTS)):
        mv, state = VOLTS[k // 2], STATE[(k // 2) % len(STATE)]
        w.out(t, OUT, BATTERY, xtype=1)
        w.in_(t + 0.01, IN, battery(mv, state))
        at = {"start": t + 0.1, "end": t + 0.1}
        if k % 2 == 0:
            marks.append({"label": f"seen battery {percent(mv)}%", **at})
        else:
            marks.append({"label": f"seen charging {'on' if state == 3 else 'off'}", **at})
        t += 1.0
    for mv in LOW:
        w.out(t, OUT, BATTERY, xtype=1)
        w.in_(t + 0.01, IN, battery(mv, 1))
        marks.append({"label": "seen battery unavailable", "start": t + 0.1, "end": t + 0.1})
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def proto(tmp_path_factory):
    return analyze(capture(tmp_path_factory.mktemp("g535") / "g535.pcap"))


def test_g535_commands(proto):
    assert (proto.vid, proto.pid) == (VID, PID)
    c = {x.name: x for x in proto.commands}
    assert sorted(c) == ["inactive time", "sidetone"]
    assert [b["payload"] for b in proto.background] == [BATTERY.hex(" ")]
    # map(level, 0, 128, 0, 100) drops the fraction: level * 100 // 128 for every level
    assert all(c["sidetone"].encode_all(v) == [sidetone(v)] for v in range(129))


def test_g535_inactive_time_moved_up(proto):
    it = {x.name: x for x in proto.commands}["inactive time"]
    f = it.fields[4]
    # the headset only knows 0, 1, 2, 5, 10, 15 and 30 minutes; 3 is sent as 5, 7 as 10 and 45 as
    # 30. Before, the byte was a lookup of the twelve captured times and the driver refused 4 or 8
    assert f.kind == "lookup" and f.snap == "up"
    assert sorted(set(f.table.values())) == list(TIMES)
    assert all(it.encode_all(m) == [inactive(m)] for m in range(256))
    text = render(proto)
    assert "value moved up to the next of 0, 1, 2, 5, 10, 15, 30" in text
    assert "lookup tables only cover the values that were captured" not in text


def test_g535_replies(proto):
    by = {r.query: r for r in proto.responses}
    # each command is answered with the same bytes (HeadsetControl checks byte 4)
    assert by["sidetone"].fields[4].kind == "value"
    assert by["inactive time"].fields[4].describe() == "= query byte 4"
    f = {x.offset: x for x in by["poll 1"].fields}
    assert f[6].name == "charging" and (f[6].bit_offset, f[6].bit_width) == (1, 1)
    # the battery is read off the voltage in bytes 4-5. The app's points (4175, 3817, 3766, 3730 and
    # 3664 mV) are not among the voltages captured every 10 mV; the curve puts its points between
    # captured voltages. Before, only captured voltages could be points, and the battery was left
    # unnamed
    assert (f[4].width, f[4].endian, f[4].name) == (2, "be", "battery")
    assert f[4].curve == [(3310, 0), (3665, 5), (3730, 20), (3766, 30), (3817, 50), (4175, 100), (4200, 100)]
    assert "between two captured values" in render(proto)


def test_g535_battery_unavailable_below_the_curve(proto):
    f = {x.offset: x for x in {r.query: r for r in proto.responses}["poll 1"].fields}[4]
    # below 3310 mV the app shows no percentage. Before, those markers made 'battery' a name seen
    # both as a number and as a word, and the battery was left unnamed
    assert f.blank == (3310, None, "unavailable")
    assert f.describe().endswith("; unavailable below 3310")
    text = render(proto)
    assert "the app showed `unavailable` instead below 3310" in text
    assert "the highest raw seen as unavailable: 3300" in text
    low = [o for o in proto.observations if o["value"] == "unavailable"]
    assert len(low) == len(LOW) and all(o["matched"] == ["poll 1 bytes 4-5"] for o in low)


def test_g535_driver(proto, tmp_path):
    path = tmp_path / "g535_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("g535_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    d = mod.Device(dev, handshake=False)
    d.set_sidetone(127)
    d.set_inactive_time(4)
    d.set_inactive_time(8)
    d.set_inactive_time(16)
    d.set_inactive_time(200)
    writes = [(x.args[0], bytes(x.args[1])) for x in dev.write.call_args_list]
    assert writes == [(OUT, x) for x in [sidetone(127), inactive(4), inactive(8), inactive(16), inactive(200)]]
    assert [w[1][4] for w in writes[1:]] == [5, 10, 30, 30]
    # the battery: what the app showed for every captured voltage, and within one of HeadsetControl
    # for every voltage from 3310 to 4300 mV (one off for 7 of them, next to 3664 mV)
    volts = range(3310, 4300)
    replies = [battery(mv, 1) for mv in volts]
    dev.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    got = {mv: d.query_poll_1()["battery"] for mv in volts}
    assert all(got[mv] == percent(mv) for mv in VOLTS)
    off = [mv for mv in volts if got[mv] != percent(mv)]
    assert len(off) == 7 and all(abs(got[mv] - percent(mv)) == 1 for mv in off)
    # below the lowest point the driver says None, as HeadsetControl says unavailable. Before, 0
    replies = [battery(mv, 1) for mv in (3309, 3200, 3000, 3310)]
    assert [d.query_poll_1()["battery"] for _ in range(4)] == [None, None, None, 0]


def test_g535_lookup():
    from usb_rea import lookup
    a = lookup.lookup(VID, PID)
    assert a["status"] == "documented" and a["projects"][0]["project"] == "HeadsetControl"
    assert a["projects"][-1]["url"].endswith("case-studies/logitech-g535.md")
