"""Case study: EPOS | Sennheiser GSP 370 (1395:009a), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/master/lib/devices/sennheiser_gsp370.hpp
(GPL-3.0). The packets below are written from what that file describes, not copied from it:
* CDC ACM serial interface (interface 4) at 921600 baud, carried over USB bulk OUT/IN transfers,
  using Bluetooth-HCI-style vendor frames (opcode 0xFCxx):
  Command: 01 <opcode> fc <param_len> <params...>
  Reply:   04 0e <len> 01 <opcode> fc <status> <values...>
* Unrelated dongle events (04 e9 00, 04 e8 00) can arrive on the IN pipe while waiting for a reply.
* Battery poll (opcode 0x9C, 0 params):
  Online reply (8 bytes):  04 0e 05 01 9c fc 00 <pct>   (pct 0..100)
  Offline reply (7 bytes): 04 0e 04 01 9c fc 0c         (status 0x0C, headset off, no battery byte)
* Sidetone (two commands, 100 ms gap):
  Prepare: 0xA1 when level == 0, 0xA0 when level > 0 (0 params; reply 04 0e 04 01 <op> fc 00)
  Set:     0xA2 with 1 param byte: 0x00 for level 0, or 6 + (level - 1) * 10 // 127 (0x06..0x10)
           for level 1..128 (reply 04 0e 04 01 a2 fc 00)
Not in the reference, and my assumption: bulk OUT EP 0x02 and bulk IN EP 0x82.
See docs/case-studies/sennheiser-gsp370.md.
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

VID, PID = 0x1395, 0x009A
OUT, IN = 0x02, 0x82


def gsp_cmd(opcode: int, params: bytes = b"") -> bytes:
    return bytes([0x01, opcode, 0xFC, len(params)]) + params


def gsp_reply(opcode: int, status: int, vals: bytes = b"") -> bytes:
    body = bytes([0x01, opcode, 0xFC, status]) + vals
    return bytes([0x04, 0x0E, len(body)]) + body


def sidetone_dev_level(level: int) -> int:
    if level == 0:
        return 0
    capped = min(level, 128)
    return 6 + (capped - 1) * (16 - 6) // 127


BAT_SEQ = [
    (85, None),
    (80, bytes.fromhex("04 e9 00")),
    (65, None),
    (40, bytes.fromhex("04 e8 00")),
    (20, None),
    (None, None),
    (None, bytes.fromhex("04 e9 00")),
    (None, None),
    (95, None),
    (50, None),
]

SIDETONE_LEVELS = [0, 1, 16, 32, 64, 96, 128, 0]


def capture(path: Path) -> Path:
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []

    for pct, unsol in BAT_SEQ:
        t += 1.0
        w.out(t, OUT, gsp_cmd(0x9C), xtype=3)
        if unsol:
            w.in_(t + 0.005, IN, unsol, xtype=3)
        if pct is None:
            w.in_(t + 0.015, IN, gsp_reply(0x9C, 0x0C), xtype=3)
            marks.append({"label": "seen battery unavailable", "start": t + 0.02, "end": t + 0.02})
        else:
            w.in_(t + 0.015, IN, gsp_reply(0x9C, 0x00, bytes([pct])), xtype=3)
            marks.append({"label": f"seen battery {pct}", "start": t + 0.02, "end": t + 0.02})

    for lvl in SIDETONE_LEVELS:
        t += 0.8
        marks.append({"label": f"sidetone {lvl}", "start": t, "end": t + 0.35})
        dev = sidetone_dev_level(lvl)
        prep = 0xA1 if dev == 0 else 0xA0
        w.out(t + 0.10, OUT, gsp_cmd(prep), xtype=3)
        w.in_(t + 0.11, IN, gsp_reply(prep, 0x00), xtype=3)
        w.out(t + 0.21, OUT, gsp_cmd(0xA2, bytes([dev])), xtype=3)
        w.in_(t + 0.22, IN, gsp_reply(0xA2, 0x00), xtype=3)

    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    cap = capture(tmp_path_factory.mktemp("gsp370") / "gsp370.pcap")
    proto = analyze(cap)
    return proto, render(proto)


def test_gsp370_sidetone_two_packet_and_zero_off_linear(result):
    proto, md = result
    assert (proto.vid, proto.pid) == (VID, PID)
    cmds = {c.name: c for c in proto.commands}
    assert "sidetone" in cmds
    st = cmds["sidetone"]
    assert len(st.steps) == 1

    # Packet 1: prepare opcode 0xA1 for 0, 0xA0 for non-zero
    f1 = {f.offset: f for f in st.fields}
    assert f1[1].kind == "lookup" and f1[1].other == 0xA0 and f1[1].table[0.0] == 0xA1

    # Packet 2: 0 -> 0x00, non-zero 1..128 -> linear 6..16 (and 100 ms+ pause)
    pkt2 = st.steps[0]
    assert pkt2.wait and pkt2.wait >= 0.1
    f2 = {f.offset: f for f in pkt2.fields}
    assert f2[4].kind == "value"
    assert f2[4].table and f2[4].table[0.0] == 0
    assert pkt2.encode(0) == gsp_cmd(0xA2, bytes([0x00]))
    assert pkt2.encode(1) == gsp_cmd(0xA2, bytes([0x06]))
    assert pkt2.encode(128) == gsp_cmd(0xA2, bytes([0x10]))
    assert pkt2.encode(50)[4] in (9, 10)  # unseen intermediate level works
    assert "0 sends 0x00 (off)" in md


def test_gsp370_battery_poll_shorter_offline_and_unsolicited_events(result):
    proto, md = result
    polls = [r for r in proto.responses if r.source == "background"]
    assert len(polls) == 1
    poll = polls[0]
    assert poll.answered == len(BAT_SEQ)
    assert poll.length == 8
    assert poll.absent is not None
    assert poll.absent["length"] == 7
    assert poll.absent["count"] == 3
    assert poll.skip_other is True
    bat = next(f for f in poll.fields if f.name == "battery")
    assert bat.offset == 7 and bat.scale == 1.0 and bat.bias == 0.0
    assert "7-byte reply" in md
    assert "unrelated IN packets arrived" in md


def test_gsp370_generated_driver(result, tmp_path):
    proto, _ = result
    drv_path = tmp_path / "gsp370_driver.py"
    drv_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("gsp370_driver", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["gsp370_driver"] = mod
    spec.loader.exec_module(mod)

    sent = []
    replies = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append((ep, bytes(data))) or len(data)
    fake.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    d = mod.Device(fake)

    with mock.patch("time.sleep"):
        d.set_sidetone(0)
        assert sent[-2:] == [(OUT, gsp_cmd(0xA1)), (OUT, gsp_cmd(0xA2, bytes([0])))]

        d.set_sidetone(128)
        assert sent[-2:] == [(OUT, gsp_cmd(0xA0)), (OUT, gsp_cmd(0xA2, bytes([16])))]

        # Unseen intermediate value: sends 0xA0 prepare + linear level
        d.set_sidetone(50)
        assert sent[-2][1] == gsp_cmd(0xA0)
        assert sent[-1][1][:4] == bytes([0x01, 0xA2, 0xFC, 0x01])
        assert sent[-1][1][4] in (9, 10)

    # Online battery poll with an unsolicited 04 e9 00 event arriving first
    replies.extend([bytes.fromhex("04 e9 00"), gsp_reply(0x9C, 0x00, bytes([72]))])
    out = d.query_poll_1()
    assert sent[-1] == (OUT, gsp_cmd(0x9C))
    assert out["ok"] is True and out["battery"] == 72

    # Offline battery poll (shorter 7-byte status 0x0C reply) with an unsolicited 04 e8 00 event first
    replies.extend([bytes.fromhex("04 e8 00"), gsp_reply(0x9C, 0x0C)])
    out = d.query_poll_1()
    assert out["ok"] is True and out["battery"] is None and out["absent"] == "battery unavailable"
