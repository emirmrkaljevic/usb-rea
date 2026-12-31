"""Case study: SteelSeries Arctis Nova 7 Gen 2 (1038:227e), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/steelseries_arctis_nova_7.hpp
with SteelSeriesNovaDevice in lib/devices/protocols/steelseries_protocol.hpp and
mapSidetoneToDiscrete() in lib/devices/device_utils.hpp (GPL-3.0). The packets below are written
from what those files describe, not copied from them. Every write is a 64-byte buffer, zero padded:
* sidetone: 00 39 <step>, the app level 0..128 taken as four steps: level // 32, with 128 kept at 3.
  The Gen 2 then sends the save packet 00 09
* mic volume: 00 37 <step>, level // 16 with 128 kept at 7 (eight steps)
* mic mute LED brightness: 00 ae <0..3>
* inactive time: 00 a3 <minutes>
* volume limiter: 00 3a <0/1>
* Bluetooth when powered on: 00 b2 <0/1>, then 06 09
* Bluetooth call volume: 00 b3 <0..2>
* equalizer: 00 33 and ten bands, each 20 + gain (-10..10), then a 00 terminator
* status: query 00 b0. Reply byte 2 is the battery percentage (Gen 2), byte 3 the connection
  (00 offline, 01 or 02 charging, 03 here for connected), bytes 4 and 5 the game and chat volume
The transport is not part of the reference: here each buffer goes out whole as interrupt OUT on
endpoint 0x04, and the status reply (64 bytes, starting b0) comes on interrupt IN endpoint 0x84.
See docs/case-studies/steelseries-arctis-nova-7.md.
"""
import importlib.util
import json
import random
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x1038, 0x227E
OUT, IN = 0x04, 0x84
LEVELS = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120)
MIC = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120, 112)
MINUTES = (10, 30, 0, 90, 5, 60)
EQS = ([0] * 10, [3, 5, 4, 1, -1, -2, -1, -1, -1, -1], [-5, -3, -1, -3, -2, 4, 6, -3, 0, 0],
       [3, 3, 1, -1, -4, -4, -2, 1, 3, 4], [10, -10, 2, 0, 7, -6, 5, -4, 3, 1])
PCTS = (90, 85, 85, 80, 72, 64, 60, 51, 45, 40)
LINK = (3, 3, 1, 3, 2, 3, 3, 1, 3, 3)


def pad(b):
    return bytes(b) + bytes(64 - len(b))


def step(level, n):
    return min(level // (128 // n), n - 1)


def sidetone(level):
    return pad([0x00, 0x39, step(level, 4)])


def mic_volume(level):
    return pad([0x00, 0x37, step(level, 8)])


def mic_led(v):
    return pad([0x00, 0xAE, v])


def inactive_time(minutes):
    return pad([0x00, 0xA3, minutes])


def limiter(on):
    return pad([0x00, 0x3A, on])


def auto_bluetooth(on):
    return pad([0x00, 0xB2, on])


def bluetooth_call(v):
    return pad([0x00, 0xB3, v])


def equalizer(gains):
    return pad([0x00, 0x33] + [20 + g for g in gains] + [0x00])


SAVE = pad([0x00, 0x09])
SAVE_BT = pad([0x06, 0x09])
STATUS = pad([0x00, 0xB0])


def status(pct, link, game, chat):
    return pad([0xB0, 0x00, pct, link, game, chat])


def capture(path):
    """Every setting as a labelled action while the app asks for the status once a second.
    Markers note the battery and, now and then, the game and chat volume the app showed."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    acts = [(f"sidetone {v}", [sidetone(v), SAVE]) for v in LEVELS]
    acts += [(f"mic volume {v}", [mic_volume(v)]) for v in MIC]
    acts += [(f"mic led {v}", [mic_led(v)]) for v in range(4)]
    acts += [(f"inactive time {m}", [inactive_time(m)]) for m in MINUTES]
    acts += [("volume limiter on", [limiter(1)]), ("volume limiter off", [limiter(0)])]
    acts += [("auto bluetooth on", [auto_bluetooth(1), SAVE_BT]), ("auto bluetooth off", [auto_bluetooth(0), SAVE_BT])]
    acts += [(f"bluetooth call {v}", [bluetooth_call(v)]) for v in range(3)]
    acts += [("equalizer " + " ".join(map(str, g)), [equalizer(g)]) for g in EQS]
    marks = []
    for label, pkts in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        for i, pkt in enumerate(pkts):
            w.out(t + 0.1 + 0.02 * i, OUT, pkt, xtype=1)
        t += 1.0
    end = t
    t = 1_760_000_000.0 + 0.5 + 0.6
    k = 0
    while t < end:
        pct, link = PCTS[(k // 4) % len(PCTS)], LINK[(k // 4) % len(LINK)]
        game, chat = (100, 100) if k % 5 else (100 - 10 * (k % 7), 40 + 5 * (k % 9))
        w.out(t, OUT, STATUS, xtype=1)
        w.in_(t + 0.01, IN, status(pct, link, game, chat))
        if k % 5 == 0:
            marks.append({"label": f"seen game {game} chat {chat}", "start": t + 0.1, "end": t + 0.1})
        if k % 4 == 1:
            marks.append({"label": f"seen battery {pct}", "start": t + 0.1, "end": t + 0.1})
        t += 1.0
        k += 1
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "nova7_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("nova7_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_nova7_commands(tmp_path):
    p = analyze(capture(tmp_path / "nova7.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {x.name: x for x in p.commands}
    assert sorted(c) == ["auto bluetooth", "bluetooth call", "equalizer", "inactive time", "mic led",
                         "mic volume", "sidetone", "volume limiter"]
    # the save packets stay part of the commands that send them
    assert [s.template() for s in c["sidetone"].steps] == [SAVE]
    assert [s.template() for s in c["auto bluetooth"].steps] == [SAVE_BT]
    assert [b["payload"] for b in p.background] == [STATUS.hex(" ")]


def test_nova7_steps_divide_by_a_power_of_two(tmp_path):
    p = analyze(capture(tmp_path / "nova7.pcap"))
    c = {x.name: x for x in p.commands}
    s, m = c["sidetone"].fields[2], c["mic volume"].fields[2]
    # level // 32 and level // 16, with 128 (where the division gives one step too many) as captured.
    # Before, round(value * 0.028 - 0.1) and round(value * 0.06) fitted the captured levels
    assert (s.scale, s.bias, s.table) == (1 / 32, -0.5, {128.0: 3})
    assert (m.scale, m.bias, m.table) == (1 / 16, -0.5, {128.0: 7})
    for level in range(129):
        assert c["sidetone"].encode_all(level) == [sidetone(level), SAVE]
        assert c["mic volume"].encode_all(level) == [mic_volume(level)]
    assert "the device stops at 3" in render(p)
    # the cap also holds above 128, which the app never sends: 160 and 255 are 3 and 7, not 5 and 15
    assert (s.cap, m.cap) == (3, 7)
    for level in (129, 160, 200, 255):
        assert c["sidetone"].encode(level)[2] == 3 and c["mic volume"].encode(level)[2] == 7


def test_nova7_other_settings_and_equalizer(tmp_path):
    p = analyze(capture(tmp_path / "nova7.pcap"))
    c = {x.name: x for x in p.commands}
    assert [c["mic led"].encode(v) for v in range(4)] == [mic_led(v) for v in range(4)]
    assert all(c["inactive time"].encode(m) == inactive_time(m) for m in (1, 15, 45, 255))
    assert c["volume limiter"].encode(1) == limiter(1) and c["volume limiter"].encode(0) == limiter(0)
    assert c["auto bluetooth"].encode_all(1) == [auto_bluetooth(1), SAVE_BT]
    assert [c["bluetooth call"].encode(v) for v in range(3)] == [bluetooth_call(v) for v in range(3)]
    eq = c["equalizer"]
    # every band a whole byte, 20 + gain. Before, a band whose captured gains were -2..4 was read as
    # four low bits above a constant 0x10, wrong for any gain below -4
    assert all(f.kind == "value" and (f.scale, f.bias) == (1, 20) for f in eq.fields[2:12])
    rng = random.Random(7)
    for _ in range(200):
        gains = [rng.randint(-10, 10) for _ in range(10)]
        assert eq.encode(*gains) == equalizer(gains)


def test_nova7_status_reply(tmp_path):
    p = analyze(capture(tmp_path / "nova7.pcap"))
    r = p.responses[0]
    assert r.query == "poll 1" and r.endpoint == IN and r.length == 64
    named = {f.name: f.offset for f in r.fields if f.name}
    assert named == {"battery": 2, "game": 4, "chat": 5}
    assert all(o["matched"] for o in p.observations)
    rows = render(p)
    assert "| 2 | reading | `u8 battery = raw, seen 40..90` |" in rows
    assert "| 3 | reading | `u8 reading, seen 1..3` |" in rows


def test_nova7_driver(tmp_path):
    p = analyze(capture(tmp_path / "nova7.pcap"))
    dev, usb = _driver(p, tmp_path)
    dev.set_sidetone(95)
    dev.set_mic_volume(127)
    dev.set_mic_volume(200)
    dev.set_auto_bluetooth(1)
    dev.set_equalizer(-10, -5, 0, 2, 4, 6, 8, 10, -7, 1)
    writes = [(x.args[0], bytes(x.args[1])) for x in usb.write.call_args_list]
    want = [sidetone(95), SAVE, mic_volume(127), mic_volume(128), auto_bluetooth(1), SAVE_BT,
            equalizer([-10, -5, 0, 2, 4, 6, 8, 10, -7, 1])]
    assert writes == [(OUT, x) for x in want]
    assert sidetone(95)[2] == 2 and mic_volume(127)[2] == 7
