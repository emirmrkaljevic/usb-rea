"""Case study: Redragon M693-RGB (25a7:fa7b wired, 25a7:fa7c 2.4 GHz receiver), as described by
redragon-mouse-linux.

Reference: https://github.com/rajchauhan28/redragon-mouse-linux (MIT), PROTOCOL.md.
The packets below are written from those notes:
* configuration uses HID feature report 0x08 on the vendor collection (17 bytes)
* frame: 08 <command> 00 <addr hi> <addr lo> <len> <data, up to 10 bytes> ... <checksum>,
  checksum = (0x55 - sum(bytes 0..15)) & 0xff; the address is big-endian
* command 0x07 WriteEEPROM; writes take effect immediately, there is no commit packet
* configuration memory: 0x00 polling rate divisor (1 = 1000 Hz, 2 = 500, 4 = 250, 8 = 125),
  0x02 DPI stage count, 0x04 active DPI stage (0-based), 0x0c DPI table 8 x (x, y, mul, crc),
  0x60 button map 16 x (type, p1, p2, crc), 0xa0 main RGB (mode, R, G, B, speed, brightness, crc)
* scalars are stored as (value, 0x55 - value), records as three bytes plus a checksum that makes
  the group sum to 0x55
* DPI registers from the sensor table: 500 0x0e, 800 0x15, 1000 0x1a, 1600 0x2a, 2000 0x34,
  2400 0x3f, 3000 0x4f, 4000 0x69, 8000 0x69 with multiplier 0x11
See docs/case-studies/redragon-m693.md.
"""
import json
import struct
from pathlib import Path

from usb_rea.pipeline import analyze
from usb_rea.synth import UsbmonWriter, device_descriptor

SET_FEATURE = bytes([0x21, 0x09, 0x08, 0x03, 0x01, 0x00]) + struct.pack("<H", 17)
REG = {500: (0x0E, 0), 800: (0x15, 0), 1000: (0x1A, 0), 1600: (0x2A, 0), 2000: (0x34, 0),
       2400: (0x3F, 0), 3000: (0x4F, 0), 4000: (0x69, 0), 8000: (0x69, 0x11)}
DIVISOR = {1000: 1, 500: 2, 250: 4, 125: 8}
STOCK = [500, 1000, 2000, 3000, 8000]


def ck(data):
    return (0x55 - sum(data)) & 0xFF


def write(addr, data):
    b = bytearray(17)
    payload = bytes([0x07, 0x00, addr >> 8, addr & 0xFF, len(data), *data])
    b[0] = 0x08
    b[1:1 + len(payload)] = payload
    b[16] = ck(b[:16])
    return bytes(b)


def scalar(v):
    return bytes([v, ck([v])])


def triple(a, b, c):
    return bytes([a, b, c, ck([a, b, c])])


def dpi_table(stages):
    blob = b""
    for x, y in stages:
        (xr, xm), (yr, ym) = REG[x], REG[y]
        blob += triple(xr, yr, (xm & 0x0F) | (ym & 0xF0))
    while len(blob) < 32:
        blob += blob[-4:]
    return [write(0x0C + i, blob[i:i + 10]) for i in range(0, 32, 10)] + [write(0x02, scalar(len(stages)))]


def lighting(rgb, mode):
    body = bytes([mode, *rgb, 8, 255])
    return write(0xA0, body + bytes([ck(body)]))


def actions():
    acts = [(f"polling rate {hz}", [write(0x00, scalar(DIVISOR[hz]))]) for hz in (1000, 500, 250, 125, 1000, 500)]
    acts += [(f"active stage {s}", [write(0x04, scalar(s - 1))]) for s in (1, 2, 3, 4, 5, 2)]
    for d in (500, 1000, 2000, 4000, 8000):
        stages = [(x, x) for x in STOCK]
        stages[0] = (d, d)
        acts.append((f"dpi 1 {d}", dpi_table(stages)))
    for d in (800, 1600, 2000):
        stages = [(x, x) for x in STOCK]
        stages[1] = (d, d)
        acts.append((f"dpi 2 {d} {d}", dpi_table(stages)))
    for rgb in ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)):
        for mode in (2, 1):
            acts.append((f"lighting #{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x} {mode}", [lighting(rgb, mode)]))
    buttons = ((1, (0x01, 0x02, 0)), (2, (0x01, 0x04, 0)), (3, (0x02, 0x02, 0)), (4, (0x02, 0x03, 0)),
               (5, (0x00, 0x00, 0)), (6, (0x01, 0x08, 0)))
    acts += [(f"button {slot} {t} {p1}", [write(0x60 + 4 * (slot - 1), triple(t, p1, p2))])
             for slot, (t, p1, p2) in buttons]
    return acts


def capture(path, pid=0xFA7C):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x25A7, pid)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    for label, pkts in actions():
        marks.append({"label": label, "start": t, "end": t + 0.9})
        for i, p in enumerate(pkts):
            w.control_out(t + 0.1 + 0.01 * i, SET_FEATURE, p)
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def commands(tmp_path):
    p = analyze(capture(tmp_path / "m693.pcap"))
    assert (p.vid, p.pid) == (0x25A7, 0xFA7C)
    return {c.name: c for c in p.commands}


def test_polling_rate_scalar_register(tmp_path):
    c = commands(tmp_path)["polling rate"]
    f = {x.offset: x for x in c.fields}
    assert [f[i].const for i in (0, 1, 4, 5)] == [0x08, 0x07, 0x00, 0x02]
    assert f[6].kind == "lookup" and f[6].table == {125.0: 8, 250.0: 4, 500.0: 2, 1000.0: 1}
    for hz in DIVISOR:
        assert c.encode(hz) == write(0x00, scalar(DIVISOR[hz]))
    assert any(n.startswith("register-block write (M693-RGB layout)") for n in c.notes)


def test_active_stage_zero_based(tmp_path):
    c = commands(tmp_path)["active stage"]
    f = {x.offset: x for x in c.fields}
    assert f[4].const == 0x04
    assert f[6].kind in ("value", "lookup")
    for s in (1, 3, 5):
        assert c.encode(s) == write(0x04, scalar(s - 1))


def test_dpi_table_multi_packet_writes(tmp_path):
    c = commands(tmp_path)["dpi"]
    assert len(c.steps) == 4
    heads = [s.samples[0][1] for s in [c, *c.steps]]
    for got, want in zip(heads, ("08 07 00 00 0c 0a", "08 07 00 00 16 0a", "08 07 00 00 20 0a",
                                 "08 07 00 00 2a 02", "08 07 00 00 02 02")):
        assert got.startswith(want)
    assert any("register-block write" in n for n in c.notes)


def test_lighting_group_and_button_addresses(tmp_path):
    cs = commands(tmp_path)
    c = cs["lighting"]
    f = {x.offset: x for x in c.fields}
    assert (f[4].const, f[5].const) == (0xA0, 0x07)
    assert f[6].kind == "value" and f[6].index == 3           # mode
    assert [(f[7 + i].kind, f[7 + i].index) for i in range(3)] == [("value", i) for i in range(3)]
    # the lighting group checksum (byte 12) is sub55_sum8 over bytes 6..12, so unseen values match in full
    assert f[12].kind == "checksum" and f[12].algo == "sub55_sum8" and f[12].covers == (6, 12)
    for rgb, mode in (((1, 2, 3), 2), ((9, 99, 199), 1)):    # never captured
        assert c.encode(*rgb, mode) == lighting(rgb, mode)
    b = cs["button"]
    fb = {x.offset: x for x in b.fields}
    # the slot number moves the big-endian address: slot 1 -> 0x60, 4 bytes per slot
    assert fb[4].kind == "value" and fb[4].index == 0 and (fb[4].scale, fb[4].bias) == (4.0, 92.0)
    assert fb[9].kind == "checksum" and fb[9].algo == "sub55_sum8" and fb[9].covers == (6, 9)
    assert fb[16].kind == "checksum" and fb[16].algo == "sub55_sum8" and fb[16].covers == (0, 16)
    note = next(n for n in b.notes if n.startswith("register-block write"))
    assert "big-endian address at bytes 3-4 = 0x0060, 0x0064, 0x0068, 0x006c, 0x0070, 0x0074" in note
