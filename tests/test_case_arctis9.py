"""Case study: SteelSeries Arctis 9 (1038:12c2), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/steelseries_arctis_9.hpp
with SteelSeriesLegacyDevice in lib/devices/protocols/steelseries_protocol.hpp and map() in
lib/devices/device_utils.hpp (GPL-3.0). The packets below are written from what those files
describe, not copied from them. Settings are 31-byte buffers, zero padded, each followed by the
Arctis 9 save packet 90 00:
* sidetone: 06 00 <byte>. 0 sends 0xc0. Any other level is put on a log scale first: the whole part
  of log2(level) * 100 (0..700) is mapped to 0..128 and that to 0xc0..0xfd, both with map(), which
  scales with whole numbers and drops the fraction
* inactive time: 04 00 <seconds as u16be>, seconds = minutes * 60
* status: the 2-byte query 00 20, 12-byte reply. Byte 3 is the battery, 0x64..0x9a mapped to
  0..100 % (map() clamps first, so a byte above 0x9a shows 100 and one below 0x64 shows 0), byte 4 is 01 while charging, bytes 9 and 10 the chatmix dial (game and chat, 0..19,
  shown as raw * 100 // 19 %)
The transport is not part of the reference: here each buffer goes out as interrupt OUT on endpoint
0x04, and the reply comes on interrupt IN endpoint 0x84.
See docs/case-studies/steelseries-arctis-9.md.
"""
import importlib.util
import json
import math
import struct
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x1038, 0x12C2
OUT, IN = 0x04, 0x84
LEVELS = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120, 2, 4, 110, 80)
MINUTES = (10, 30, 0, 90, 5, 60, 255)
# 0x9e and 0x60 lie outside the range the app maps (0x64..0x9a): it shows 100 and 0 for them
RAWS = (154, 158, 150, 147, 140, 96, 133, 126, 120, 113, 108, 101)
GAME = (19, 15, 11, 18, 14, 10, 17, 13, 16, 12)
CHAT = (19, 10, 14, 18, 13, 17, 12, 16, 11, 15)


def pad(b):
    return bytes(b) + bytes(31 - len(b))


def scale(v, a, b, c, d):
    """map() from the reference: clamp, then scale with whole numbers (the fraction is dropped)."""
    v = min(max(v, a), b)
    return c + (v - a) * (d - c) // (b - a)


def sidetone_byte(level):
    if level == 0:
        return 0xC0
    return scale(scale(int(math.log2(level) * 100), 0, 700, 0, 128), 0, 128, 0xC0, 0xFD)


def sidetone(level):
    return pad([0x06, 0x00, sidetone_byte(level)])


def inactive_time(minutes):
    return pad([0x04, 0x00, *struct.pack(">H", minutes * 60)])


SAVE = pad([0x90, 0x00])
STATUS = bytes([0x00, 0x20])


def percent(raw):
    return scale(raw, 0x64, 0x9A, 0, 100)


def status(raw, charging, game, chat):
    r = bytearray(12)
    r[3], r[4], r[9], r[10] = raw, charging, game, chat
    return bytes(r)


def capture(path):
    """Sidetone at fourteen levels and inactive time at seven values, while the app asks for the
    status once a second. Markers note the battery and chatmix the app showed, and whether it said
    charging."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    acts = [(f"sidetone {v}", [sidetone(v), SAVE]) for v in LEVELS]
    acts += [(f"inactive time {m}", [inactive_time(m), SAVE]) for m in MINUTES]
    marks = []
    for label, pkts in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        for i, pkt in enumerate(pkts):
            w.out(t + 0.1 + 0.02 * i, OUT, pkt, xtype=1)
        t += 1.0
    end = t + 24  # the app keeps asking for a while after the last change
    t = 1_760_000_000.0 + 0.5 + 0.6
    k = 0
    while t < end:
        raw, charging = RAWS[(k // 3) % len(RAWS)], int((k // 3) % 4 == 2)
        game, chat = (19, 19) if k % 2 else (GAME[(k // 2) % 10], CHAT[(k // 2) % 10])
        w.out(t, OUT, STATUS, xtype=1)
        w.in_(t + 0.01, IN, status(raw, charging, game, chat))
        at = {"start": t + 0.1, "end": t + 0.1}
        if k % 2 == 0:
            marks.append({"label": f"seen game {game * 100 // 19} chat {chat * 100 // 19}", **at})
        if k % 3 == 1:
            marks.append({"label": f"seen battery {percent(raw)}", **at})
        if k % 3 == 2:
            marks.append({"label": f"seen charging {'on' if charging else 'off'}", **at})
        t += 1.0
        k += 1
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def proto(tmp_path_factory):
    return analyze(capture(tmp_path_factory.mktemp("arctis9") / "arctis9.pcap"))


def test_arctis9_commands(proto):
    assert (proto.vid, proto.pid) == (VID, PID)
    c = {x.name: x for x in proto.commands}
    assert sorted(c) == ["inactive time", "sidetone"]
    assert [s.template() for s in c["sidetone"].steps] == [SAVE]
    assert [s.template() for s in c["inactive time"].steps] == [SAVE]
    assert [b["payload"] for b in proto.background] == [STATUS.hex(" ")]


def test_arctis9_inactive_time_in_seconds(proto):
    it = {x.name: x for x in proto.commands}["inactive time"]
    f = it.fields[2]
    assert (f.kind, f.width, f.endian, f.scale, f.bias) == ("value", 2, "be", 60, 0)
    assert all(it.encode_all(m) == [inactive_time(m), SAVE] for m in range(256))


def test_arctis9_log_sidetone_kept_as_captured(proto):
    st = {x.name: x for x in proto.commands}["sidetone"]
    f = st.fields[2]
    # no formula fits a log curve; 96 and 100 both send 0xf9. Before, the byte was left unknown and
    # set_sidetone() always sent 0x00
    assert f.kind == "lookup" and f.table == {float(v): sidetone_byte(v) for v in LEVELS}
    assert all(st.encode_all(v) == [sidetone(v), SAVE] for v in LEVELS)
    with pytest.raises(KeyError):
        st.encode(1)
    assert "lookup tables only cover the values that were captured" in render(proto)


def test_arctis9_status_reply(proto):
    r = proto.responses[0]
    assert r.query == "poll 1" and r.endpoint == IN and r.length == 12
    f = {x.offset: x for x in r.fields}
    # byte 4 (charging, 0 or 1) is its own reading. Before, bytes 3 and 4 were one u16le reading,
    # and 'battery' fitted the flag too
    assert f[3].name == "battery" and f[3].width == 1
    assert f[4].name == "charging" and f[4].bit_width == 1
    assert (f[9].name, f[10].name) == ("game", "chat")
    # the app drops the fraction, like map(). Before, rounded lines were within one of what it shows
    # but off by one for 25 of the 55 battery bytes and 8 of the 20 chatmix steps
    assert (f[3].ratio, f[3].bias) == ((100, 54), 100)
    assert (f[9].ratio, f[9].bias) == (f[10].ratio, f[10].bias) == ((100, 19), 0)
    assert all((raw - 100) * 100 // 54 == percent(raw) for raw in range(0x64, 0x9B))
    # the app holds the battery within 0..100: 0x9e shows 100 and 0x60 shows 0. Before, no line
    # went through those two and the battery was left unnamed
    assert f[3].clamp == (0, 100)
    assert "held within 0..100" in f[3].describe()
    assert "the app holds it within 0..100" in render(proto)
    assert all(o["matched"] for o in proto.observations)


def test_arctis9_driver(proto, tmp_path):
    path = tmp_path / "arctis9_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("arctis9_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    d = mod.Device(dev, handshake=False)
    d.set_sidetone(96)
    d.set_inactive_time(15)
    writes = [(x.args[0], bytes(x.args[1])) for x in dev.write.call_args_list]
    assert writes == [(OUT, x) for x in (sidetone(96), SAVE, inactive_time(15), SAVE)]
    replies = [status(raw, 0, raw % 20, 19 - raw % 20) for raw in range(256)]
    dev.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    got = [d.query_poll_1() for _ in range(len(replies))]
    # every byte, the ones outside 0x64..0x9a too: before, 0xa0 read as 111 and 0x50 as -38
    assert [(x["battery"], x["game"], x["chat"]) for x in got] == [
        (percent(raw), raw % 20 * 100 // 19, (19 - raw % 20) * 100 // 19) for raw in range(256)]


def test_arctis9_lookup():
    from usb_rea import lookup
    a9 = lookup.lookup(VID, PID)
    assert a9["status"] == "documented" and a9["projects"][0]["project"] == "HeadsetControl"
    assert a9["projects"][-1]["url"].endswith("case-studies/steelseries-arctis-9.md")
