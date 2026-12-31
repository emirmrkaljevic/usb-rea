"""Case study: Logitech G930 (046d:0a1f), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/logitech_g930.hpp
(GPL-3.0, which credits https://github.com/Roliga/g930-battery-percentage). The packets below are
written from what that file describes, not copied from it. The G930 is older than HID++ and uses
64-byte feature reports with report id 0xff:
* sidetone: ff 0a 00 ff f4 10 05 da 8f f2 01 <level>, the app level 0..128 as it is in byte 11
* battery: the app sends ff 09 00 fd f4 10 05 b1 bf a0 04 as a feature report, then reads the
  feature report three times, 100 ms apart, and takes byte 13 of the last read. The raw byte runs
  from 44 to 91 and map() turns it into 0..100 %: clamp to 44..91, then (raw - 44) * 100 // 47
Not in the reference, and my assumption: the reply carries the report id ff in byte 0, the raw
battery in byte 13 and zeros elsewhere, and the writes and reads go to interface 0.
See docs/case-studies/logitech-g930.md.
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

VID, PID = 0x046D, 0x0A1F
LEVELS = (128, 0, 64, 100, 32, 12, 77, 1, 120, 50)
# the raw battery bytes the app reads, one per poll, two below 44 and two above 91 among them
RAWS = (95, 93, 91, 88, 86, 85, 80, 77, 73, 70, 66, 61, 58, 55, 50, 47, 44, 42, 40)


def report(*b):
    return bytes(b) + bytes(64 - len(b))


def set_feature(data):
    return bytes([0x21, 0x09, 0xFF, 0x03, 0x00, 0x00, len(data), 0])


GET_FEATURE = bytes([0xA1, 0x01, 0xFF, 0x03, 0x00, 0x00, 64, 0])
BATTERY = report(0xFF, 0x09, 0x00, 0xFD, 0xF4, 0x10, 0x05, 0xB1, 0xBF, 0xA0, 0x04)


def sidetone(level):
    return report(0xFF, 0x0A, 0x00, 0xFF, 0xF4, 0x10, 0x05, 0xDA, 0x8F, 0xF2, 0x01, level)


def battery_reply(raw):
    return report(0xFF, *([0] * 12), raw)


def percent(raw):
    """map() from the reference: clamp to 44..91, then scale with whole numbers."""
    return (min(max(raw, 44), 91) - 44) * 100 // 47


def capture(path):
    """Sidetone as labelled actions, while the app asks for the battery: one feature report, then
    three reads 100 ms apart. A marker after the last read notes the battery the app showed."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t0 = t = t + 0.5
    marks = []
    for level in LEVELS:
        marks.append({"label": f"sidetone {level}", "start": t, "end": t + 0.5})
        w.control_out(t + 0.1, set_feature(sidetone(level)), sidetone(level))
        t += 1.0
    t = t0 + 0.6
    for raw in RAWS:
        w.control_out(t, set_feature(BATTERY), BATTERY)
        for i in range(3):
            w.control_in(t + 0.01 + 0.1 * i, GET_FEATURE, battery_reply(raw))
        marks.append({"label": f"seen battery {percent(raw)}", "start": t + 0.3, "end": t + 0.3})
        t += 0.55
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def proto(tmp_path_factory):
    return analyze(capture(tmp_path_factory.mktemp("g930") / "g930.pcap"))


def test_g930_sidetone(proto):
    assert (proto.vid, proto.pid) == (VID, PID)
    (s,) = proto.commands
    assert s.name == "sidetone" and s.setup == set_feature(sidetone(0))
    assert all(s.encode_all(level) == [sidetone(level)] for level in range(129))
    assert [b["payload"] for b in proto.background] == [BATTERY.hex(" ")]


def test_g930_battery_read_back_after_the_poll(proto):
    # the poll gets no IN transfer of its own; the app reads the feature report back after it. Before,
    # that read was its own reply and the driver read the report without sending the poll first
    (r,) = proto.responses
    assert r.query == "poll 1" and r.source == "background" and r.reply_setup == GET_FEATURE
    assert (r.answered, r.queries, r.length) == (len(RAWS), len(RAWS), 64)
    f = {x.offset: x for x in r.fields}
    assert f[13].name == "battery" and (f[13].ratio, f[13].bias, f[13].clamp) == ((100, 47), 44, (0, 100))
    assert all(o["matched"] for o in proto.observations)
    md = render(proto)
    assert "### Reply to `poll 1` (background poll)" in md and "setup `a1 01 ff 03 00 00 40 00`" in md
    assert "GET_REPORT Feature 0xff" in md


def test_g930_driver(proto, tmp_path):
    path = tmp_path / "g930_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("g930_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    log = []

    def ctrl(bm, req, wv, wi, data_or_n, timeout=None):
        log.append((bm, req, wv, wi, data_or_n if isinstance(data_or_n, int) else bytes(data_or_n)))
        return battery_reply(raw) if bm & 0x80 else len(data_or_n)

    dev.ctrl_transfer.side_effect = ctrl
    d = mod.Device(dev, handshake=False)
    d.set_sidetone(90)
    got = {}
    for raw in range(256):
        got[raw] = d.query_poll_1()["battery"]
    assert got == {raw: percent(raw) for raw in range(256)}
    # the poll goes out first, then the report is read back
    assert log[0] == (0x21, 0x09, 0x03FF, 0, sidetone(90))
    assert log[1:3] == [(0x21, 0x09, 0x03FF, 0, BATTERY), (0xA1, 0x01, 0x03FF, 0, 64)]
    assert len(log) == 1 + 2 * 256


def test_g930_lookup():
    from usb_rea import lookup
    a = lookup.lookup(VID, PID)
    assert a["status"] == "documented" and a["projects"][0]["project"] == "HeadsetControl"
    assert a["projects"][-1]["url"].endswith("case-studies/logitech-g930.md")
