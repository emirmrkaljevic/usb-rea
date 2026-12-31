"""Case study: Redragon / E-YOOSO X-39 PRO (36b7:fd13), as described by x39ctl.

Reference: https://github.com/DeoMatiz/x39ctl (MIT), docs/protocol.md and src/x39ctl/transport.py.
The packets below are written from those notes:
* configuration uses HID feature reports (SET_REPORT, report type 3) on the vendor collection
* every packet is report id + opcode: f5 enter/leave configuration mode, f3 write, f1 commit
* enter: 02 f5 00 ...; leave: 02 f5 01 ...
* short write: 02 f3 <addr lo> <addr hi> <len> 00 00 00 <payload at byte 8>, 16 bytes
* commit: 02 f1 02 <mask>; DPI writes are followed by masks 02 and 10, single-profile LED writes by 10
* DPI block of profile 0 starts at 0x42; active stage (0-based) at 0x42, stage i record at
  0x42 + 4 + 6 * (i - 1); a stage record is <link 1> <x lo> <x hi> <y lo> <y hi>, DPI / 50
* LED record of profile 0 at 0x0449: R G B C1 <9 - brightness> C2 speed
See docs/case-studies/redragon-x39-pro.md.
"""
import json
import struct
from pathlib import Path

from usb_rea.pipeline import analyze
from usb_rea.synth import UsbmonWriter, device_descriptor

PROFILE0 = 0x40
DPI_BLOCK = PROFILE0 + 2
LED0 = 0x0449


def set_feature(rid, n):
    return bytes([0x21, 0x09, rid, 0x03, 0x00, 0x00]) + struct.pack("<H", n)


def pad(b, n=16):
    return bytes(b).ljust(n, b"\0")


ENTER = pad([0x02, 0xF5, 0x00])
LEAVE = pad([0x02, 0xF5, 0x01])


def commit(mask):
    return pad([0x02, 0xF1, 0x02, mask])


def write_short(addr, payload):
    r = bytearray(16)
    r[0], r[1] = 0x02, 0xF3
    r[2], r[3] = addr & 0xFF, addr >> 8
    r[4] = len(payload)
    r[8:8 + len(payload)] = bytes(payload)
    return bytes(r)


def dpi_write(stage, dpi):
    code = dpi // 50
    addr = DPI_BLOCK + 4 + 6 * (stage - 1)
    return write_short(addr, [1, code & 0xFF, code >> 8, code & 0xFF, code >> 8])


def led_write(rgb, brightness, c1=2, c2=1, speed=5):
    return write_short(LED0, [*rgb, c1, 9 - brightness, c2, speed])


def actions():
    acts = []
    for stage in (1, 2):
        for dpi in ((400, 800, 1600, 3200, 6400) if stage == 1 else (800, 1600, 2000)):
            acts.append((f"dpi stage {stage} {dpi}",
                         [ENTER, dpi_write(stage, dpi), commit(0x02), commit(0x10), LEAVE]))
    for s in (1, 3, 5, 2):
        acts.append((f"active stage {s}",
                     [ENTER, write_short(DPI_BLOCK, [s - 1]), commit(0x02), commit(0x10), LEAVE]))
    for rgb in ((255, 0, 0), (0, 255, 0), (0, 0, 255)):
        for br in (9, 5, 1):
            r, g, b = rgb
            acts.append((f"lighting #{r:02x}{g:02x}{b:02x} {br}",
                         [ENTER, led_write(rgb, br), commit(0x10), LEAVE]))
    return acts


def capture(path):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x36B7, 0xFD13)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    for label, pkts in actions():
        marks.append({"label": label, "start": t, "end": t + 0.9})
        for i, p in enumerate(pkts):
            w.control_out(t + 0.1 + 0.06 * i, set_feature(p[0], len(p)), p)
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def commands(tmp_path):
    p = analyze(capture(tmp_path / "x39.pcap"))
    assert (p.vid, p.pid) == (0x36B7, 0xFD13)
    return {c.name: c for c in p.commands}


def packets(c):
    return [c, *c.steps]


def test_dpi_stage_register_write_and_commits(tmp_path):
    c = commands(tmp_path)["dpi stage"]
    # full 5-packet transaction: enter, write, commit 0x02, commit 0x10, leave
    assert c.samples[0][1][:11] == "02 f5 00 00"
    w = c.steps[0]
    f = {x.offset: x for x in w.fields}
    assert [f[i].const for i in (0, 1, 4, 8)] == [0x02, 0xF3, 0x05, 0x01]
    # the stage number picks the register address: stage 1 -> 0x46, stage 2 -> 0x4c
    assert f[2].kind == "value" and f[2].index == 0 and (f[2].scale, f[2].bias) == (6.0, 64.0)
    # DPI / 50 in both the X and Y low bytes
    for off in (9, 11):
        assert f[off].kind == "value" and f[off].index == 1 and f[off].scale == 0.02
    assert [p.samples[0][1][:11] for p in packets(c)[2:]] == [
        "02 f1 02 02", "02 f1 02 10", "02 f5 01 00"]
    note = next(n for n in c.notes if n.startswith("register-block write"))
    assert "little-endian address at bytes 2-3 = 0x0046, 0x004c" in note
    assert "length at byte 4 = 5, payload at bytes 8-12" in note
    for stage, dpi in ((1, 1200), (2, 2400)):   # never captured
        code = dpi // 50
        assert c.encode_all(stage, dpi) == [ENTER, dpi_write(stage, dpi), commit(0x02), commit(0x10), LEAVE]
        assert code == w.encode(stage, dpi)[9]


def test_active_stage_is_zero_based(tmp_path):
    c = commands(tmp_path)["active stage"]
    assert c.samples[0][1][:11] == "02 f5 00 00"
    w = c.steps[0]
    f = {x.offset: x for x in w.fields}
    assert f[2].const == DPI_BLOCK and f[4].const == 1
    assert f[8].kind == "value" and (f[8].scale, f[8].bias) == (1.0, -1.0)
    for s in (1, 2, 4, 5):
        assert c.encode_all(s) == [ENTER, write_short(DPI_BLOCK, [s - 1]), commit(0x02), commit(0x10), LEAVE]
    note = next(n for n in c.notes if n.startswith("register-block write"))
    assert "address at bytes 2-3 = 0x0042, length at byte 4 = 1, payload at byte 8" in note


def test_lighting_record_and_shared_commit(tmp_path):
    c = commands(tmp_path)["lighting"]
    assert c.samples[0][1][:11] == "02 f5 00 00"
    w = c.steps[0]
    f = {x.offset: x for x in w.fields}
    assert (f[2].const, f[3].const, f[4].const) == (0x49, 0x04, 0x07)
    assert [(f[8 + i].kind, f[8 + i].index) for i in range(3)] == [("value", i) for i in range(3)]
    # brightness is stored inverted: level = 9 - brightness
    assert f[12].kind == "value" and f[12].index == 3 and (f[12].scale, f[12].bias) == (-1.0, 9.0)
    # the enter packet, commit 02 f1 02 10 and leave packet are shared across commands and were kept
    assert [p.samples[0][1][:11] for p in packets(c)[2:]] == ["02 f1 02 10", "02 f5 01 00"]
    for rgb, br in (((10, 20, 30), 4), ((1, 2, 3), 7)):   # never captured
        assert c.encode_all(*rgb, br) == [ENTER, led_write(rgb, br), commit(0x10), LEAVE]
