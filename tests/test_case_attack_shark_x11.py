"""Case study: Attack Shark X11 (1d57:fa55 on the cable, 1d57:fa60 through the 2.4 GHz receiver),
as described by attackshark-x11-linux.

Reference: https://github.com/MiguelSanzBr/attackshark-x11-linux (MIT), docs/PROTOCOL.md.
The packets below are written from those notes:
* configuration uses HID feature reports on the usage page 0x0b collection
* write packet: <id> <total length> 01 <payload...>; multi-byte blocks end with a 16-bit
  big-endian checksum, the sum of bytes 3..k-1
* report 0x04, 56 bytes: DPI block. Byte 5 stage-enable mask, bytes 6 and 7 high-range mask,
  bytes 8-15 stage codes, bytes 16-23 stage flags, byte 24 active stage (1-based), bytes 25-48
  eight RGB stage colours, byte 49 = 02, checksum at bytes 50-51. The factory block is
  04 38 01 00 00 3f 20 20 12 25 38 4b 75 81 12 12 ... 02 active, colours red, green, blue,
  yellow, cyan, magenta, orange, white
* report 0x05, 15 bytes: lighting. Byte 3 mode << 4, byte 5 low nibble brightness, bytes 6-8 RGB,
  checksum at bytes 11-12 over bytes 3..10
* report 0x06, 9 bytes: polling rate 06 09 01 <rate> <~rate> ...; 125 Hz 08, 250 04, 500 02, 1000 01
* report 0x08, 59 bytes: button map, 18 entries of 3 bytes from byte 3, checksum at bytes 57-58
* there is no commit command; over 2.4 GHz the receiver acknowledges a write with input report
  03 55 50 00
See docs/case-studies/attack-shark-x11.md.
"""
import json
import struct
from pathlib import Path

from usb_rea.pipeline import analyze
from usb_rea.synth import UsbmonWriter, device_descriptor

DPI_FACTORY = bytes.fromhex(
    "04380100003f20201225384b75811212000000000001000002"
    "ff0000 00ff00 0000ff ffff00 00ffff ff00ff ff4000 ffffff"
    "020f8b00000000".replace(" ", ""))
ACK = bytes([0x03, 0x55, 0x50, 0x00, 0x00])
POLL = {125: 0x08, 250: 0x04, 500: 0x02, 1000: 0x01}
ACTIONS = {"left": 0x02, "right": 0x03, "middle": 0x04, "back": 0x05, "forward": 0x06,
           "scroll_up": 0x09, "scroll_down": 0x0A, "dpi_cycle": 0x0D, "play_pause": 0x18,
           "volume_up": 0x1B, "volume_down": 0x1C, "off": 0x01}
DEFAULT_MAP = ["left", "right", "middle", "off", "off", "dpi_cycle", "forward", "back"] + ["off"] * 8 + \
    ["scroll_up", "scroll_down"]


def set_feature(rid, n):
    return bytes([0x21, 0x09, rid, 0x03, 0x02, 0x00]) + struct.pack("<H", n)


def sum16be(data):
    s = sum(data) & 0xFFFF
    return bytes([s >> 8, s & 0xFF])


def dpi(active=None, colors=None):
    b = bytearray(DPI_FACTORY)
    if active is not None:
        b[24] = active
    for i, c in (colors or {}).items():
        b[25 + 3 * i:28 + 3 * i] = bytes(c)
    b[50:52] = sum16be(b[3:50])
    return bytes(b)


def polling(hz):
    return bytes([0x06, 0x09, 0x01, POLL[hz], POLL[hz] ^ 0xFF, 0, 0, 0, 0])


def lighting(rgb, brightness=8, mode=1, speed=6, deep=10, sleep=1, debounce=4):
    b = bytearray([0x05, 0x0F, 0x01, mode << 4, (deep & 0xF0) | (9 - speed),
                   ((deep << 4) & 0xF0) | brightness, *rgb, sleep, debounce, 0, 0, 0, 0])
    b[11:13] = sum16be(b[3:11])
    return bytes(b)


def buttons(slot, action):
    m = list(DEFAULT_MAP)
    m[slot] = action
    b = bytearray(59)
    b[0:3] = (0x08, 0x3B, 0x01)
    for k, a in enumerate(m):
        b[3 + 3 * k] = ACTIONS[a]
    b[57:59] = sum16be(b[3:57])
    return bytes(b)


def actions():
    acts = [(f"polling rate {hz}", polling(hz)) for hz in (1000, 500, 250, 125, 500, 1000)]
    acts += [(f"active stage {a}", dpi(active=a)) for a in (1, 2, 3, 4, 5, 6, 3)]
    for i, c in ((0, (0, 0, 255)), (0, (255, 255, 255)), (1, (255, 0, 0)), (1, (10, 20, 30)),
                 (2, (0, 255, 0)), (5, (1, 2, 3))):
        acts.append((f"stage {i + 1} color {c[0]} {c[1]} {c[2]}", dpi(colors={i: c})))
    for rgb in ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (10, 20, 30)):
        acts.append((f"lighting #{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}", lighting(rgb)))
    for br in (1, 3, 5, 8):
        acts.append((f"lighting brightness {br}", lighting((0, 255, 0), brightness=br)))
    for slot, action, code in ((6, "volume_up", 0x1B), (6, "volume_down", 0x1C), (7, "play_pause", 0x18),
                               (2, "dpi_cycle", 0x0D), (1, "back", 0x05), (7, "dpi_cycle", 0x0D)):
        acts.append((f"button {slot} {code}", buttons(slot, action)))
    return acts


def capture(path):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x1D57, 0xFA60)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    for label, p in actions():
        marks.append({"label": label, "start": t, "end": t + 0.9})
        w.control_out(t + 0.1, set_feature(p[0], len(p)), p)
        w.in_(t + 0.11, 0x82, ACK)
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def commands(tmp_path):
    p = analyze(capture(tmp_path / "x11.pcap"))
    assert (p.vid, p.pid) == (0x1D57, 0xFA60)
    return {c.name: c for c in p.commands}


def test_polling_rate_and_its_complement_are_lookups(tmp_path):
    c = commands(tmp_path)["polling rate"]
    f = {x.offset: x for x in c.fields}
    # byte 3 is the rate code and byte 4 its complement; neither is a checksum
    assert f[3].kind == "lookup" and f[3].table == {125.0: 8, 250.0: 4, 500.0: 2, 1000.0: 1}
    assert f[4].kind == "lookup" and f[4].table == {125.0: 0xF7, 250.0: 0xFB, 500.0: 0xFD, 1000.0: 0xFE}
    for hz in POLL:
        assert c.encode(hz) == polling(hz)


def test_active_stage_and_checksum_with_constant_high_byte(tmp_path):
    c = commands(tmp_path)["active stage"]
    f = {x.offset: x for x in c.fields}
    assert f[24].kind == "value" and (f[24].scale, f[24].bias) == (1.0, 0.0)
    # the checksum high byte stayed 0x0f for stages 1..6, the low byte followed the stage
    assert f[50].kind == "checksum" and f[50].algo == "sum16" and f[50].endian == "be"
    assert f[50].covers == (3, 50)
    for a in (1, 4, 6):
        assert c.encode(a) == dpi(active=a)


def test_lighting_color_and_brightness(tmp_path):
    cs = commands(tmp_path)
    c = cs["lighting"]
    f = {x.offset: x for x in c.fields}
    assert [(f[6 + i].kind, f[6 + i].index) for i in range(3)] == [("value", i) for i in range(3)]
    assert f[11].kind == "checksum" and f[11].algo == "sum16" and f[11].endian == "be"
    for rgb in ((1, 2, 3), (200, 100, 50)):
        assert c.encode(*rgb) == lighting(rgb)
    b = cs["lighting brightness"]
    fb = {x.offset: x for x in b.fields}
    assert fb[5].kind == "bitfield" and (fb[5].bit_offset, fb[5].bit_width) == (0, 4)
    assert fb[11].kind == "checksum" and fb[11].algo == "sum16"
    for br in (2, 6, 8):
        assert b.encode(br) == lighting((0, 255, 0), brightness=br)


def test_stage_colors_and_button_remaps_are_grouped(tmp_path):
    cs = commands(tmp_path)
    # 'stage <n> color r g b' is one command, but the colour bytes of the chosen stage stay
    # unexplained: the other stages keep their colours, so they are not "one byte per stage"
    sc = cs["stage color"]
    assert sum(f.kind == "unknown" for f in sc.fields) > 0
    b = cs["button"]
    assert len(b.samples) == 6
    assert b.samples[0][1].startswith("08 3b 01")
