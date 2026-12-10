"""Case study: SteelSeries Arctis 7+ (1038:220e), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/00b117333f12d641a07a963aa4c21564945c835a/lib/devices/steelseries_arctis_7_plus.hpp
with SteelSeriesNovaDevice in lib/devices/protocols/steelseries_protocol.hpp and map() in
lib/devices/device_utils.hpp (GPL-3.0). The packets below are written from what those files
describe, not copied from them. Every setting is a 64-byte buffer, zero padded, followed by the
save packet 00 09:
* sidetone: 00 39 <step>, the app level 0..128 taken as four steps by thresholds: below 26 is 0,
  below 51 is 1, below 76 is 2, anything else 3
* inactive time: 00 a3 <minutes>, at most 90
* equalizer: 00 33 and ten bands, each 0x18 + 2 * gain (-12..12 in half steps), then a 00
* equalizer preset: the same 00 33 packet with the ten bytes of one of four presets
* status: the 2-byte query 00 b0. Reply byte 1 is 01 while the headset is offline, byte 2 the
  battery in steps 0..4 (shown as map(step, 0, 4, 0, 100) %), byte 3 is 01 while charging, bytes
  4 and 5 the game and chat volume (0..100)
The transport is not part of the reference: here each buffer goes out as interrupt OUT on endpoint
0x04, and the status reply (64 bytes, starting b0) comes on interrupt IN endpoint 0x84.
See docs/case-studies/steelseries-arctis-7-plus.md.
"""
import importlib.util
import json
import random
import struct
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x1038, 0x220E
OUT, IN = 0x04, 0x84
LEVELS = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120, 26, 75, 51, 25, 76)
MINUTES = (10, 30, 0, 90, 5, 60)
EQS = ([0] * 10, [3.5, 4, 1, -1.5, -1.5, -1, -1, -1, -1, 5.5], [-5, -1, -3.5, -2.5, 4, 6, 3.5, -3.5, 0, -3.5],
       [3, 1.5, -1.5, -4, -4, -2.5, 1.5, 3, 4, 3.5], [12, -12, 2.5, 0, 7, -6.5, 5, -4, 3, 1])
PRESETS = ([0x18] * 10,
           [0x1F, 0x20, 0x1A, 0x15, 0x15, 0x16, 0x16, 0x16, 0x16, 0x23],
           [0x1E, 0x1B, 0x15, 0x10, 0x10, 0x13, 0x1B, 0x1E, 0x20, 0x1F],
           [0x0E, 0x16, 0x11, 0x13, 0x20, 0x24, 0x1F, 0x11, 0x18, 0x11])
STEPS = (4, 4, 3, 3, 2, 2, 1, 1, 0, 4)
CHARGING = (0, 0, 0, 1, 0, 0, 1, 0, 0, 1)


def pad(b):
    return bytes(b) + bytes(64 - len(b))


def step(level):
    return 0 if level < 26 else 1 if level < 51 else 2 if level < 76 else 3


def sidetone(level):
    return pad([0x00, 0x39, step(level)])


def inactive_time(minutes):
    return pad([0x00, 0xA3, min(minutes, 90)])


def equalizer(gains):
    return pad([0x00, 0x33] + [int(0x18 + 2 * g) for g in gains] + [0x00])


def preset(n):
    return pad([0x00, 0x33] + PRESETS[n] + [0x00])


SAVE = pad([0x00, 0x09])
STATUS = bytes([0x00, 0xB0])


def status(battery, charging, game, chat):
    return pad([0xB0, 0x00, battery, charging, game, chat])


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
    acts += [(f"inactive time {m}", [inactive_time(m), SAVE]) for m in MINUTES]
    acts += [("equalizer " + " ".join(f"{g:g}" for g in gains), [equalizer(gains), SAVE]) for gains in EQS]
    acts += [(f"equalizer preset {n}", [preset(n), SAVE]) for n in (1, 3, 0, 2)]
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
        battery, charging = STEPS[(k // 3) % len(STEPS)], CHARGING[(k // 3) % len(CHARGING)]
        game, chat = (100, 100) if k % 5 else (100 - 10 * (k % 7), 40 + 5 * (k % 9))
        w.out(t, OUT, STATUS, xtype=1)
        w.in_(t + 0.01, IN, status(battery, charging, game, chat))
        at = {"start": t + 0.1, "end": t + 0.1}
        if k % 5 == 0:
            marks.append({"label": f"seen game {game} chat {chat}", **at})
        if k % 3 == 1:
            marks.append({"label": f"seen battery {battery * 25}", **at})
        if k % 3 == 2:
            marks.append({"label": f"seen charging {'on' if charging else 'off'}", **at})
        t += 1.0
        k += 1
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])))
    return path


@pytest.fixture(scope="module")
def proto(tmp_path_factory):
    return analyze(capture(tmp_path_factory.mktemp("arctis7plus") / "arctis7plus.pcap"))
