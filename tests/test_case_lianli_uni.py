"""Case study: Lian Li Uni SL (0cf2:a100), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/lianli_uni.py
(commit 292dc56, GPL-3.0-or-later). The packets below are written from what that file describes,
not copied from it:
* 65-byte HID reports starting with report ID 0xE0 (interrupt OUT EP 0x01 assumed).
* Auto PWM mode per channel (1..4):
  e0 10 31 <0x11 << (ch - 1)> 00 ...   (0x11, 0x22, 0x44, 0x88)
* Fixed fan speed per channel (1..4), two packets:
  1. Disable PWM sync: e0 10 31 <0x10 << (ch - 1)> 00 ...  (0x10, 0x20, 0x40, 0x80)
  2. Set fixed speed:  e0 <ch + 31> 00 <speed_byte> 00 ...
     where speed_byte is 40 for 0%, else int((800 + 11 * pct) / 19) for 1..100%.
* Fan RPM status read via HID GET_REPORT (Input report 0xE0, 65 bytes):
  setup a1 01 e0 01 00 00 41 00 -> 65-byte report with 4 big-endian u16 RPM values at
  bytes 1-2 (fan1), 3-4 (fan2), 5-6 (fan3), 7-8 (fan4).
See docs/case-studies/lianli-uni.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x0CF2, 0xA100
OUT = 0x01


def pad65(data: list[int]) -> bytes:
    return bytes(data) + bytes(65 - len(data))


def speed_sl(pct: int) -> int:
    return 40 if pct == 0 else (800 + 11 * pct) // 19


RPM_READS = [
    (1200, 950, 0, 1480),
    (1500, 1100, 800, 1600),
    (600, 0, 1050, 900),
    (1800, 1320, 740, 1150),
]


def capture(path: Path) -> Path:
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []

    for ch in (1, 2, 3, 4):
        t += 0.5
        marks.append({"label": f"auto fan {ch}", "start": t, "end": t + 0.3})
        w.out(t + 0.05, OUT, pad65([0xE0, 0x10, 0x31, 0x11 << (ch - 1)]), xtype=1)

    for ch, pct in [
        (1, 0), (1, 10), (1, 25), (1, 50), (1, 75), (1, 100),
        (2, 0), (2, 40), (2, 80),
        (3, 20), (3, 60),
        (4, 30), (4, 90),
    ]:
        t += 0.6
        marks.append({"label": f"fan speed {ch} {pct}", "start": t, "end": t + 0.35})
        w.out(t + 0.05, OUT, pad65([0xE0, 0x10, 0x31, 0x10 << (ch - 1)]), xtype=1)
        w.out(t + 0.16, OUT, pad65([0xE0, ch + 31, 0x00, speed_sl(pct)]), xtype=1)

    for rpms in RPM_READS:
        t += 1.0
        rep = bytearray(65)
        rep[0] = 0xE0
        for i, rpm in enumerate(rpms):
            rep[1 + i * 2 : 3 + i * 2] = rpm.to_bytes(2, "big")
        setup = bytes([0xA1, 0x01, 0xE0, 0x01, 0x00, 0x00, 65, 0x00])
        w.control_in(t, setup, bytes(rep))
        for i, rpm in enumerate(rpms, 1):
            marks.append({"label": f"seen fan{i} {rpm}", "start": t + 0.02, "end": t + 0.02})

    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    cap = capture(tmp_path_factory.mktemp("lianli") / "lianli.pcap")
    proto = analyze(cap)
    return proto, render(proto)


def test_lianli_uni_commands(result):
    proto, md = result
    assert (proto.vid, proto.pid) == (VID, PID)
    cmds = {c.name: c for c in proto.commands}
    assert {"auto fan", "fan speed"} <= cmds.keys()

    auto = cmds["auto fan"]
    assert auto.encode(1)[:4] == bytes([0xE0, 0x10, 0x31, 0x11])
    assert auto.encode(4)[:4] == bytes([0xE0, 0x10, 0x31, 0x88])

    spd = cmds["fan speed"]
    assert len(spd.steps) == 1
    f1 = {f.offset: f for f in spd.fields}
    assert f1[3].kind == "value" and f1[3].pow2 is True
    assert spd.encode(1, 50)[:4] == bytes([0xE0, 0x10, 0x31, 0x10])
    assert spd.encode(4, 50)[:4] == bytes([0xE0, 0x10, 0x31, 0x80])

    pkt2 = spd.steps[0]
    assert pkt2.wait and pkt2.wait >= 0.1
    f2 = {f.offset: f for f in pkt2.fields}
    assert f2[1].kind == "value" and f2[1].scale == 1.0 and f2[1].bias == 31.0
    assert f2[3].kind == "value" and f2[3].table == {0.0: 40}
    assert pkt2.encode(1, 0)[:4] == bytes([0xE0, 0x20, 0x00, 40])
    assert pkt2.encode(3, 50)[:4] == bytes([0xE0, 0x22, 0x00, speed_sl(50)])
    assert pkt2.encode(2, 35)[:4] == bytes([0xE0, 0x21, 0x00, speed_sl(35)])  # unseen speed
    assert "GET_REPORT Input 0xe0" in md


def test_lianli_uni_get_report_rpms(result):
    proto, _ = result
    reads = [r for r in proto.responses if r.source == "control read"]
    assert len(reads) == 1
    r = reads[0]
    assert r.length == 65 and r.answered == len(RPM_READS)
    by_name = {f.name: f for f in r.fields if f.name}
    assert set(by_name) == {"fan1", "fan2", "fan3", "fan4"}
    for i, name in enumerate(("fan1", "fan2", "fan3", "fan4")):
        f = by_name[name]
        assert f.offset == 1 + i * 2 and f.width == 2 and f.endian == "be"
        assert f.scale == 1.0 and f.bias == 0.0
    assert all(o["matched"] for o in proto.observations)


def test_lianli_uni_generated_driver(result, tmp_path):
    proto, _ = result
    code = generate(proto)
    mod_path = tmp_path / "lianli_driver.py"
    mod_path.write_text(code, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("lianli_driver", mod_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lianli_driver"] = mod
    spec.loader.exec_module(mod)

    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append((ep, bytes(data)))
    rep = bytearray(65)
    rep[0] = 0xE0
    for i, rpm in enumerate((1350, 880, 0, 1720)):
        rep[1 + i * 2 : 3 + i * 2] = rpm.to_bytes(2, "big")
    fake.ctrl_transfer.return_value = bytes(rep)

    d = mod.Device(fake)
    with mock.patch.object(mod.time, "sleep"):
        d.set_auto_fan(3)
        d.set_fan_speed(2, 0)
        d.set_fan_speed(4, 55)
    assert sent[0] == (OUT, pad65([0xE0, 0x10, 0x31, 0x44]))
    assert sent[1] == (OUT, pad65([0xE0, 0x10, 0x31, 0x20]))
    assert sent[2] == (OUT, pad65([0xE0, 0x21, 0x00, 40]))
    assert sent[3] == (OUT, pad65([0xE0, 0x10, 0x31, 0x80]))
    assert sent[4][0] == OUT and sent[4][1][:3] == bytes([0xE0, 0x23, 0x00])
    assert abs(sent[4][1][3] - speed_sl(55)) <= 1

    out = d.query_get_report_input_0xe0()
    assert out["ok"] is True
    assert (out["fan1"], out["fan2"], out["fan3"], out["fan4"]) == (1350, 880, 0, 1720)


def test_lianli_uni_lookup():
    for pid in (0x7750, 0xA100, 0xA101, 0xA102, 0xA103, 0xA104, 0xA105):
        hit = lookup(VID, pid)
        assert hit is not None and "Lian Li Uni" in hit["product"]
