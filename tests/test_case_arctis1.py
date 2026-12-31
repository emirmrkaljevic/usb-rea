"""Case study: SteelSeries Arctis 1 Wireless (1038:12b3), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/steelseries_arctis_1.hpp
with SteelSeriesLegacyDevice in lib/devices/protocols/steelseries_protocol.hpp (GPL-3.0). The
packets below are written from what those files describe, not copied from them:
* every setting is a 31-byte HID output report, report id 0x06, zero padded, followed by the save
  report 06 09, also padded to 31 bytes
* sidetone: the app level 0..128 mapped to the device range 0..0x12 with integer maths
  (level * 18 // 128); 06 35 01 00 <mapped> when the level is above 0, and 06 35 (off) for 0
* inactive time: 06 53 <minutes>, anything above 90 sent as 90
* battery: query 06 12 (2 bytes, not padded), an 8-byte reply with the percentage in byte 3 and a
  status in byte 2, where 01 means the headset is offline
Not in the reference, and my assumption: the reply starts with the query bytes (06 12), byte 2 is
00 while the headset is on, and the battery byte is 00 while it is off. The transport is not part
of the reference either: here the writes are SET_REPORT control transfers to interface 3 (wValue
0x0206) and the reply comes on interrupt IN endpoint 0x84.
See docs/case-studies/steelseries-arctis-1.md.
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

VID, PID = 0x1038, 0x12B3
IFACE, IN = 3, 0x84
LEVELS = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120)
MINUTES = (10, 30, 0, 90, 5, 120, 60, 255)
# the headset is switched off for a while: polls 6 to 10 get the offline reply
OFF = range(6, 11)


def pad(b):
    return bytes(b) + bytes(31 - len(b))


def set_report(data):
    return bytes([0x21, 0x09, 0x06, 0x02, IFACE, 0x00, len(data), 0])


def sidetone(level):
    return pad([0x06, 0x35, 0x01, 0x00, level * 18 // 128]) if level > 0 else pad([0x06, 0x35])


def inactive_time(minutes):
    return pad([0x06, 0x53, min(minutes, 90)])


SAVE = pad([0x06, 0x09])
BATTERY = bytes([0x06, 0x12])


def battery_reply(pct, offline=False):
    return bytes([0x06, 0x12, 0x01 if offline else 0x00, 0 if offline else pct, 0, 0, 0, 0])


def capture(path):
    """Sidetone and inactive time as labelled actions, each followed by the save report, while the
    app asks for the battery once a second. Markers note the battery the app showed, and while the
    headset is off that it showed the battery as unavailable."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    acts = [(f"sidetone {lv}", sidetone(lv)) for lv in LEVELS]
    acts += [(f"inactive time {m}", inactive_time(m)) for m in MINUTES]
    marks = []
    for label, pkt in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        w.control_out(t + 0.1, set_report(pkt), pkt)
        w.control_out(t + 0.12, set_report(SAVE), SAVE)
        t += 1.0
    end, pct = t, 97
    t = 1_760_000_000.0 + 0.5 + 0.7
    k = 0
    while t < end:
        w.control_out(t, set_report(BATTERY), BATTERY)
        at = {"start": t + 0.1, "end": t + 0.1}
        if k in OFF:
            w.in_(t + 0.02, IN, battery_reply(0, offline=True))
            marks.append({"label": "seen battery unavailable", **at})
        else:
            w.in_(t + 0.02, IN, battery_reply(pct))
            if k % 2 == 0:
                marks.append({"label": f"seen battery {pct}", **at})
            pct -= 1 + k % 3
        t += 1.0
        k += 1
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def proto(tmp_path_factory):
    return analyze(capture(tmp_path_factory.mktemp("arctis1") / "arctis1.pcap"))


def test_arctis1_commands(proto):
    assert (proto.vid, proto.pid) == (VID, PID)
    c = {x.name: x for x in proto.commands}
    assert sorted(c) == ["inactive time", "sidetone"]
    for x in c.values():
        assert len(x.steps) == 1 and x.steps[0].template() == SAVE
    assert [b["payload"] for b in proto.background] == ["06 12"]


def test_arctis1_sidetone(proto):
    s = {x.name: x for x in proto.commands}["sidetone"]
    for level in range(129):
        assert s.encode_all(level) == [sidetone(level), SAVE]


def test_arctis1_inactive_time_capped_at_90(proto):
    it = {x.name: x for x in proto.commands}["inactive time"]
    f = it.fields[2]
    # 120 and 255 send 90, the same as 90 itself: the minutes as they are, capped at 90
    assert f.kind == "value" and (f.scale, f.bias, f.cap) == (1, 0, 90)
    assert all(it.encode_all(m) == [inactive_time(m), SAVE] for m in range(256))
    assert "the device stops at 90" in render(proto)


def test_arctis1_battery_and_offline(proto):
    r = proto.responses[0]
    assert r.query == "poll 1" and r.endpoint == IN and r.length == 8
    f = {x.offset: x for x in r.fields}
    assert f[3].name == "battery" and (f[3].scale, f[3].bias) == (1.0, 0.0)
    # the offline reply (status byte 2 = 01) is set aside before the bytes are read
    assert r.absent and (r.absent["offset"], r.absent["value"], r.absent["count"]) == (2, 0x01, len(OFF))
    assert f[2].kind == "const"
    off = [o for o in proto.observations if o["value"] == "unavailable"]
    assert len(off) == len(OFF) and all(o["matched"] == ["poll 1 byte 2 = 0x01"] for o in off)
    assert all(o["matched"] for o in proto.observations)


def test_arctis1_driver(proto, tmp_path):
    path = tmp_path / "arctis1_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("arctis1_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    d = mod.Device(dev, handshake=False)
    d.set_sidetone(70)
    d.set_sidetone(0)
    d.set_inactive_time(45)
    d.set_inactive_time(200)
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in dev.ctrl_transfer.call_args_list]
    want = [sidetone(70), SAVE, sidetone(0), SAVE, inactive_time(45), SAVE, inactive_time(200), SAVE]
    assert sent == [(0x21, 0x09, 0x0206, IFACE, x) for x in want]
    replies = [battery_reply(55), battery_reply(0, offline=True), battery_reply(100)]
    dev.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    on, off, full = d.query_poll_1(), d.query_poll_1(), d.query_poll_1()
    assert on["battery"] == 55 and full["battery"] == 100 and "absent" not in on
    assert off["battery"] is None and off["absent"] == "battery unavailable"


def test_arctis1_lookup():
    from usb_rea import lookup
    for pid in (0x12B3, 0x12B6, 0x12D7, 0x12D5):
        a = lookup.lookup(VID, pid)
        assert a["status"] == "documented" and a["projects"][0]["project"] == "HeadsetControl"
        assert a["projects"][-1]["url"].endswith("case-studies/steelseries-arctis-1.md")
