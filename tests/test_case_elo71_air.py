"""Case study: ROCCAT Elo 7.1 Air (1e7d:3a37), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/roccat_elo_7_1_air.hpp
(GPL-3.0). The packets below are written from what that file describes, not copied from it.
Every write is a 64-byte HID report, zero padded, and the app waits 75 ms after each one because
the headset drops packets that come too fast:
* inactive time: a1 04 06 54 <seconds>, the minutes (0 to 60) times 60 as a big-endian 16-bit
  number in bytes 4 and 5
* lights: four reports in a row, ff 02, then ff 03 00 01 00 01, then ff 04 00 00 <r> <g> <b> with
  all three ff for on and 00 for off, then ff 01. Only the third one changes between on and off
The transport is not part of the reference: here each report goes out as interrupt OUT on
endpoint 0x04. The reply HeadsetControl reads after the inactive time is not described there and
is left out.
See docs/case-studies/roccat-elo-7.1-air.md.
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

VID, PID = 0x1E7D, 0x3A37
OUT = 0x04
PAUSE = 0.075
MINUTES = (10, 3, 60, 0, 7, 1, 20, 5, 45, 2, 15, 30, 4)
LIGHTS = (1, 0, 1, 0, 1, 0)


def report(*b):
    return bytes(b) + bytes(64 - len(b))


def inactive(minutes):
    s = minutes * 60
    return report(0xA1, 0x04, 0x06, 0x54, s >> 8, s & 0xFF)


def lights(on):
    v = 0xFF if on else 0x00
    return [report(0xFF, 0x02), report(0xFF, 0x03, 0x00, 0x01, 0x00, 0x01),
            report(0xFF, 0x04, 0x00, 0x00, v, v, v), report(0xFF, 0x01)]


def capture(path):
    """Inactive time and lights as labelled actions, clicked once a second; the app waits 75 ms
    after every report."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    acts = [(f"inactive time {m}", [inactive(m)]) for m in MINUTES]
    acts += [(f"lights {'on' if on else 'off'}", lights(on)) for on in LIGHTS]
    marks = []
    for label, pkts in acts:
        marks.append({"label": label, "start": t, "end": t + 0.6})
        for i, pkt in enumerate(pkts):
            w.out(t + 0.1 + PAUSE * i, OUT, pkt, xtype=1)
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def proto(tmp_path_factory):
    return analyze(capture(tmp_path_factory.mktemp("elo") / "elo.pcap"))


def test_elo_commands(proto):
    assert (proto.vid, proto.pid) == (VID, PID)
    c = {x.name: x for x in proto.commands}
    assert sorted(c) == ["inactive time", "lights"]
    f = c["inactive time"].fields[4]
    assert (f.kind, f.width, f.endian, f.scale) == ("value", 2, "be", 60.0)
    assert all(c["inactive time"].encode_all(m) == [inactive(m)] for m in range(61))


def test_elo_lights_keep_all_four_reports(proto):
    # the lights always open with ff 02 and the app then waits 75 ms; clicked once a second, that
    # report looked like a lone poll. Before, it was set aside as background and the driver sent
    # only three of the four reports
    assert proto.background == []
    li = {x.name: x for x in proto.commands}["lights"]
    assert len(li.steps) == 3
    assert li.encode_all(1) == lights(True) and li.encode_all(0) == lights(False)


def test_elo_pause_between_reports(proto):
    # before, the driver wrote the four reports back to back, faster than the headset takes them
    li = {x.name: x for x in proto.commands}["lights"]
    assert li.wait is None and [s.wait for s in li.steps] == [PAUSE] * 3
    assert "the app always paused at least 75 ms before a later packet" in render(proto)


def test_elo_driver(proto, tmp_path):
    path = tmp_path / "elo_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("elo_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    log = []
    dev.write.side_effect = lambda ep, data: log.append((ep, bytes(data))) or len(data)
    d = mod.Device(dev, handshake=False)
    with mock.patch.object(mod.time, "sleep", side_effect=lambda s: log.append(("sleep", s))):
        d.set_inactive_time(8)
        d.set_inactive_time(59)
        d.set_lights(1)
        d.set_lights(0)
    on, off = lights(True), lights(False)
    pause = ("sleep", PAUSE)
    assert log == [(OUT, inactive(8)), (OUT, inactive(59)),
                   (OUT, on[0]), pause, (OUT, on[1]), pause, (OUT, on[2]), pause, (OUT, on[3]),
                   (OUT, off[0]), pause, (OUT, off[1]), pause, (OUT, off[2]), pause, (OUT, off[3])]


def test_elo_lookup():
    from usb_rea import lookup
    a = lookup.lookup(VID, PID)
    assert a["status"] == "documented" and a["projects"][0]["project"] == "HeadsetControl"
    assert a["projects"][-1]["url"].endswith("case-studies/roccat-elo-7.1-air.md")
