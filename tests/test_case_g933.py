"""Case study: Logitech G933 (046d:0a5b) and the G633 family, as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/logitech_g633_g933_935.hpp
with HIDPPDevice in lib/devices/protocols/hidpp_protocol.hpp and the HID++ constants in
lib/devices/logitech.hpp (GPL-3.0). The packets below are written from what those files describe,
not copied from them. Every write is a 20-byte HID++ long message, 11 ff and the feature bytes,
zero padded:
* sidetone: 11 ff 07 1a <level>, the app level 0..128 capped at 100
* lights: two messages, 11 ff 04 3c <zone> <mode> 00 b6 ff 0f a0 00 64, first for the side
  strips (zone 1), then for the logo (zone 0); mode 2 is breathing (on), 0 is off
* battery: query 11 ff 08 0a. Reply bytes 4 and 5 are the battery voltage in millivolts
  (big-endian), byte 6 the state, 01 discharging and 03 charging
* a reply with byte 2 = ff is the HID++ error message: the headset is off and the app shows the
  battery as unavailable. The other bytes of that message are not in the reference; here they are
  11 ff ff 08 0a and zeros (the feature and function of the query after the ff)
The app's battery percentage comes from the voltage through HeadsetControl's G633 calibration points.
The transport is not part of the reference: here each message goes out as interrupt OUT on
endpoint 0x04, and the battery reply (20 bytes) comes on interrupt IN endpoint 0x84.
See docs/case-studies/logitech-g933.md.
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

VID, PID = 0x046D, 0x0A5B
OUT, IN = 0x04, 0x84
LEVELS = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120, 110, 75)
# a slow discharge, noted every 25 mV from 4150 down to 3150
VOLTS = tuple(range(4150, 3149, -25))
# then on down to 3000 mV, where the app shows the battery as unavailable
LOW = tuple(range(3125, 2999, -25))
STATE = (1, 1, 3, 1, 1, 3, 1, 1, 3, 1)
# HeadsetControl's G633 calibration: percent at each voltage, straight between two points with the
# fraction dropped, 100 above the top point
CAL = ((4100, 100), (3950, 80), (3850, 60), (3750, 40), (3650, 20), (3500, 10), (3300, 5), (3150, 0))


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
    return hidpp(0x07, 0x1A, min(level, 100))


def lights(on):
    mode = 0x02 if on else 0x00
    return [hidpp(0x04, 0x3C, zone, mode, 0x00, 0xB6, 0xFF, 0x0F, 0xA0, 0x00, 0x64) for zone in (1, 0)]


BATTERY = hidpp(0x08, 0x0A)


def battery(mv, state):
    return hidpp(0x08, 0x0A, mv >> 8, mv & 0xFF, state)


OFFLINE = hidpp(0xFF, 0x08, 0x0A)
# the headset is switched off for a while: polls 30 to 37 get the error message
OFF = range(30, 38)


def capture(path, offline=lambda k: OFFLINE):
    """Sidetone and lights as labelled actions while the app asks for the battery once a second.
    Markers note the voltage and whether the app said charging, and while the headset is off that
    the app showed the battery as unavailable. offline(k): the error reply for poll k."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    acts = [(f"sidetone {v}", [sidetone(v)]) for v in LEVELS]
    acts += [("lights on", lights(True)), ("lights off", lights(False)), ("lights on", lights(True))]
    marks = []
    for label, pkts in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        for i, pkt in enumerate(pkts):
            w.out(t + 0.1 + 0.002 * i, OUT, pkt, xtype=1)
        t += 1.0
    t = 1_760_000_000.0 + 0.5 + 0.6
    for k in range(2 * len(VOLTS) + len(OFF)):
        w.out(t, OUT, BATTERY, xtype=1)
        at = {"start": t + 0.1, "end": t + 0.1}
        if k in OFF:
            w.in_(t + 0.01, IN, offline(k))
            marks.append({"label": "seen battery unavailable", **at})
            t += 1.0
            continue
        k -= len(OFF) * (k > OFF[-1])
        mv, state = VOLTS[k // 2], STATE[(k // 2) % len(STATE)]
        w.in_(t + 0.01, IN, battery(mv, state))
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
    return analyze(capture(tmp_path_factory.mktemp("g933") / "g933.pcap"))


def test_g933_commands(proto):
    assert (proto.vid, proto.pid) == (VID, PID)
    c = {x.name: x for x in proto.commands}
    assert sorted(c) == ["lights", "sidetone"]
    # 100, 110, 120 and 128 send the same message one click apart. Before, those four copies were
    # taken for a background poll and the four actions had no data
    assert [b["payload"] for b in proto.background] == [BATTERY.hex(" ")]


def test_g933_sidetone_capped_at_100(proto):
    st = {x.name: x for x in proto.commands}["sidetone"]
    f = st.fields[4]
    # the level as it is, capped at 100. Before, no line fitted the levels above 100 and the byte
    # was a lookup of the twelve captured levels
    assert f.kind == "value" and (f.scale, f.bias, f.cap) == (1, 0, 100)
    assert all(st.encode_all(v) == [sidetone(v)] for v in range(256))
    assert "the device stops at 100" in render(proto)


def test_g933_lights(proto):
    li = {x.name: x for x in proto.commands}["lights"]
    # strips, then logo, each with mode 2 for on and 0 for off
    assert li.encode_all(1) == lights(True) and li.encode_all(0) == lights(False)
    assert li.fields[4].const == 1 and li.steps[0].fields[4].const == 0


def test_g933_battery_reply(proto):
    r = proto.responses[0]
    assert r.query == "poll 1" and r.endpoint == IN and r.length == 20
    f = {x.offset: x for x in r.fields}
    # the battery the app shows is read off the voltage in bytes 4-5 through calibration points.
    # Before, the high byte alone (0x0c..0x10) took a line of one raw step per 33 percent, and the
    # low byte was left as a bare reading
    assert f[4].name == "battery" and (f[4].width, f[4].endian) == (2, "be")
    assert f[4].curve[:5] == [(3150, 0), (3300, 5), (3500, 10), (3650, 20), (3950, 80)]
    assert 5 not in f
    assert "straight between two of them" in render(proto)
    # the state byte is 01 or 03: charging is bit 1
    assert f[6].name == "charging" and (f[6].bit_offset, f[6].bit_width) == (1, 1)
    assert all(o["matched"] for o in proto.observations)


def test_g933_headset_off(proto):
    r = proto.responses[0]
    # while the headset is off the battery query gets the HID++ error message (byte 2 = ff). Before,
    # those eight replies were decoded with the others: byte 2 became a reading, the voltage bytes
    # jumped, and the battery was left unnamed
    assert r.absent and (r.absent["offset"], r.absent["value"], r.absent["count"]) == (2, 0xFF, len(OFF))
    assert r.absent["shown"] == "unavailable" and r.answered == r.queries
    assert {x.offset: x for x in r.fields}[2].kind == "const"
    off = [o for o in proto.observations if o["value"] == "unavailable"]
    assert len(off) == len(OFF) + len(LOW)
    assert [o["matched"] for o in off[:len(OFF)]] == [["poll 1 byte 2 = 0xff"]] * len(OFF)
    assert r.absent["seen"] == [o["time"] for o in off[:len(OFF)]]
    assert "Byte 2 = `0xff`: another message (8 replies" in render(proto)


def test_g933_battery_unavailable_below_the_curve(proto):
    f = {x.offset: x for x in proto.responses[0].fields}[4]
    # below 3150 mV the app shows no percentage either, but the reply is a normal one (byte 2 = 08).
    # Before, the headset-off message was only found when every 'unavailable' reply carried it, so
    # with these six it was missed and the driver read the eight error replies as battery replies
    assert f.blank == (3150, None, "unavailable")
    text = render(proto)
    assert "the app showed `unavailable` instead below 3150" in text
    assert "the highest raw seen as unavailable: 3125" in text
    low = [o for o in proto.observations if o["value"] == "unavailable"][len(OFF):]
    assert [o["matched"] for o in low] == [["poll 1 bytes 4-5"]] * len(LOW)
    assert all(o["matched"] for o in proto.observations)


# the reference only checks byte 2; the rest of the error message here is a guess. HID++ error
# messages carry an error code after the feature and function, and a real headset may send any of
# them, or other bytes altogether
TAILS = ((0x08, 0x0A, 0x05), (0x08, 0x0A, 0x09), (0x00, 0x00, 0x00), (0x08, 0x1A, 0x02),
         (0x08, 0x0A, 0x05, 0x0E, 0x10), (0x3C, 0x00, 0x08), (0x08, 0x0A, 0x01), (0x08, 0x0A, 0x05))


def test_g933_headset_off_whatever_follows_byte_2(tmp_path):
    p = analyze(capture(tmp_path / "g933.pcap", offline=lambda k: hidpp(0xFF, *TAILS[k - OFF[0]])))
    r = p.responses[0]
    # the same result as with one fixed error message: only byte 2 marks it, and the bytes after
    # it never reach the battery reply
    assert (r.absent["offset"], r.absent["value"], r.absent["count"]) == (2, 0xFF, len(OFF))
    f = {x.offset: x for x in r.fields}
    assert f[4].name == "battery" and f[4].blank == (3150, None, "unavailable")
    assert f[6].name == "charging" and all(o["matched"] for o in p.observations)
    path = tmp_path / "g933_tails_driver.py"
    path.write_text(generate(p), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("g933_tails_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    d = mod.Device(dev, handshake=False)
    # error messages never captured, with other codes, still read as the headset being off
    replies = [hidpp(0xFF, 0x08, 0x0A, code) for code in (0x03, 0x07, 0xFF)] + [battery(3725, 1)]
    dev.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    got = [d.query_poll_1() for _ in range(4)]
    assert [x.get("absent") for x in got] == ["battery unavailable"] * 3 + [None]
    assert got[3]["battery"] == percent(3725)


def test_g933_driver(proto, tmp_path):
    path = tmp_path / "g933_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("g933_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    d = mod.Device(dev, handshake=False)
    d.set_sidetone(42)
    d.set_sidetone(127)
    d.set_lights(1)
    writes = [(x.args[0], bytes(x.args[1])) for x in dev.write.call_args_list]
    assert writes == [(OUT, x) for x in [sidetone(42), sidetone(127), *lights(True)]]
    replies = [battery(mv, s) for mv in (4100, 3725, 3300) for s in (1, 3)]
    dev.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    got = [d.query_poll_1() for _ in range(len(replies))]
    assert [(x["battery"], x["charging"]) for x in got] == [(percent(mv), s == 3) for mv in (4100, 3725, 3300) for s in (1, 3)]
    # the same percentage as HeadsetControl for every voltage, not only the captured ones
    volts = range(3150, 4300)
    replies = [battery(mv, 1) for mv in volts]
    assert [d.query_poll_1()["battery"] for _ in volts] == [percent(mv) for mv in volts]
    # below the lowest point the driver says None, as HeadsetControl says unavailable. Before, 0
    replies = [battery(mv, 1) for mv in (3149, 3100, 3000, 2500, 3150)]
    assert [d.query_poll_1()["battery"] for _ in range(5)] == [None, None, None, None, 0]
    # the headset is off: no battery, no charging flag
    replies = [OFFLINE, battery(4100, 3)]
    off, back = d.query_poll_1(), d.query_poll_1()
    assert off["ok"] and (off["battery"], off["charging"], off["absent"]) == (None, None, "battery unavailable")
    assert (back["battery"], back["charging"]) == (100, True) and "absent" not in back


def test_g933_lookup():
    from usb_rea import lookup
    for pid in (0x0A5C, 0x0A89, 0x0A5B, 0x0A87, 0x0AB5, 0x0AFE, 0x0B1F):
        a = lookup.lookup(VID, pid)
        assert a["status"] == "documented" and a["projects"][0]["project"] == "HeadsetControl"
        assert a["projects"][-1]["url"].endswith("case-studies/logitech-g933.md")
