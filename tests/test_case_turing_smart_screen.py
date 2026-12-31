"""Case study: Turing Smart Screen 3.5" revision A (1a86:5722), USB CDC serial on bulk endpoints.

Reference: https://github.com/mathoudebine/turing-smart-screen-python/blob/main/library/lcd/lcd_comm_rev_a.py
SendCommand(cmd, x, y, ex, ey): 6 bytes, x, y, ex, ey as four 10-bit fields packed big-endian into
bytes 0..4, command byte last. SetBrightness(level %): x = int(255 - level / 100 * 255) (0 = brightest).
SetOrientation(o): 16 bytes, command 121, byte 6 = o + 100, then width and height as 16-bit big-endian.
Clear(): orientation portrait, CLEAR (102), orientation again. ScreenOff/On: 108/109.
DisplayPILImage(): DISPLAY_BITMAP (197) with x0, y0, x1, y1, then RGB565 little-endian pixels written
in chunks of display width * 8 bytes. Every message goes on the same bulk OUT endpoint.
See docs/case-studies/turing-smart-screen.md.
"""
import importlib.util
import json
import shutil
import subprocess
import struct
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.dissector import generate as dissector
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor, gradient

CLEAR, SCREEN_OFF, SCREEN_ON, SET_BRIGHTNESS, SET_ORIENTATION, DISPLAY_BITMAP = 102, 108, 109, 110, 121, 197
PORTRAIT, REVERSE_PORTRAIT, LANDSCAPE, REVERSE_LANDSCAPE = 0, 1, 2, 3
W, H = 320, 480
EP = 0x02   # the CDC data OUT endpoint (the number is not part of the reference; any bulk OUT works)


def send_command(cmd, x, y, ex, ey):
    b = bytearray(6)
    b[0] = (x >> 2)
    b[1] = (((x & 3) << 6) + (y >> 4))
    b[2] = (((y & 15) << 4) + (ex >> 6))
    b[3] = (((ex & 63) << 2) + (ey >> 8))
    b[4] = (ey & 255)
    b[5] = cmd
    return bytes(b)


def set_brightness(level):
    level_absolute = int(255 - ((level / 100) * 255))
    return send_command(SET_BRIGHTNESS, level_absolute, 0, 0, 0)


def set_orientation(orientation=PORTRAIT):
    width, height = (W, H) if orientation in (PORTRAIT, REVERSE_PORTRAIT) else (H, W)
    b = bytearray(16)
    b[0:6] = send_command(SET_ORIENTATION, 0, 0, 0, 0)
    b[6] = (orientation + 100)
    b[7], b[8], b[9], b[10] = (width >> 8), (width & 255), (height >> 8), (height & 255)
    return bytes(b)


def clear():
    return [set_orientation(PORTRAIT), send_command(CLEAR, 0, 0, 0, 0), set_orientation()]


def display_bitmap(x, y, w, h, rgb565le):
    """DisplayPILImage(): the command, then the pixels in chunks of display width * 8 bytes."""
    return [send_command(DISPLAY_BITMAP, x, y, x + w - 1, y + h - 1)] + \
        [rgb565le[i:i + W * 8] for i in range(0, len(rgb565le), W * 8)]


def capture(path, urb=None):
    """Labeled actions, then three full frames and six partial redraws (no labels), all on one
    bulk OUT endpoint. urb: split each serial write into bulk transfers of this size."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[4] = 0x02                                    # bDeviceClass: CDC
    desc[8:12] = struct.pack("<HH", 0x1A86, 0x5722)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    acts = [(f"brightness {v}%", [set_brightness(v)]) for v in (100, 75, 50, 25, 10, 0, 60)]
    acts += [(f"orientation {o}", [set_orientation(o)]) for o in (0, 2, 1, 3, 0, 2)]
    acts += [("screen off", [send_command(SCREEN_OFF, 0, 0, 0, 0)]),
             ("screen on", [send_command(SCREEN_ON, 0, 0, 0, 0)])] * 3
    acts += [("clear", clear())] * 3
    marks = []
    for label, pkts in acts:
        start = t
        for i, p in enumerate(pkts):
            w.out(t + 0.3 + 0.02 * i, EP, p)
        t += 1.0
        marks.append({"label": label, "start": start, "end": t - 0.01})
        t += 0.5
    frames = [display_bitmap(0, 0, W, H, gradient(W, H, n)) for n in range(3)]
    frames += [display_bitmap(40, 200, 120, 40, gradient(120, 40, n)) for n in range(6)]
    for f in frames:
        pkts = [f[0]] + [c[i:i + (urb or len(c))] for c in f[1:] for i in range(0, len(c), urb or len(c))]
        for i, p in enumerate(pkts):
            w.out(t + 0.0005 * i, EP, p)
        t += 0.0005 * len(pkts) + 0.3
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "turing_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("turing_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev), dev


def test_turing_rev_a_commands(tmp_path):
    p = analyze(capture(tmp_path / "turing.pcap"))
    assert (p.vid, p.pid) == (0x1A86, 0x5722)
    c = {x.name: x for x in p.commands}
    assert sorted(c) == ["brightness", "clear", "orientation", "screen"]
    assert all(x.endpoint == EP and x.xfer_type == 3 for x in c.values())

    # SET_BRIGHTNESS: command byte last, the level in the 10-bit x field across bytes 0 and 1
    b = {f.offset: f for f in c["brightness"].fields}
    assert c["brightness"].length == 6 and b[5].const == SET_BRIGHTNESS
    f = b[0]
    assert (f.kind, f.width, f.endian, f.bit_offset, f.bit_width) == ("bitfield", 2, "be", 6, 8)
    # inverted scale, and int() truncation instead of rounding: bias 254.5 means floor(255 - 2.55 * level)
    assert (f.scale, f.bias) == (-2.55, 254.5)
    assert 1 not in b and all(b[i].const == 0 for i in (2, 3, 4))
    assert c["brightness"].confidence == 1.0
    # every level 0..100, not only the seven captured, is byte-identical to the reference
    assert all(c["brightness"].encode(level) == set_brightness(level) for level in range(101))
    assert "u16be bits[6:14] = round(value * -2.55 + 254.5)" in render(p)

    # SCREEN_OFF / SCREEN_ON (108 / 109) differ in bit 0 of the command byte: one on/off command
    s = {f.offset: f for f in c["screen"].fields}
    assert s[5].kind == "bitfield" and (s[5].bit_offset, s[5].bit_width) == (0, 1)
    assert c["screen"].encode(0) == send_command(SCREEN_OFF, 0, 0, 0, 0)
    assert c["screen"].encode(1) == send_command(SCREEN_ON, 0, 0, 0, 0)

    # CLEAR: three packets, orientation portrait around the clear command
    assert c["clear"].encode_all() == clear()

    # SET_ORIENTATION: byte 6 = orientation + 100 is found; width/height bytes 8 and 10 swap with
    # the orientation (320 <-> 480), a value -> byte map that is not one-to-one. Before, both bytes
    # were left unknown and set_orientation() sent 0 in them
    o = {f.offset: f for f in c["orientation"].fields}
    assert o[5].const == SET_ORIENTATION and o[6].kind == "bitfield" and o[6].const == 100
    assert (o[7].const, o[9].const) == (0x01, 0x01)
    assert o[8].kind == o[10].kind == "lookup"
    assert all(c["orientation"].encode(v) == set_orientation(v) for v in range(4))


@pytest.mark.parametrize("urb", [None, 64])
def test_turing_rev_a_bitmap_stream(tmp_path, urb):
    p = analyze(capture(tmp_path / "turing.pcap", urb))
    [s] = p.streams
    assert (s["raw"], s["format"], s["endpoint"], s["xfer_type"]) == (True, "rgb565", EP, 3)
    assert (s["size"], s["frame_bytes"], s["byteorder"]) == ([W, H], W * H * 2, "little")
    assert (s["frames"], s["regions"]) == (9, 6)
    assert s["region"] == {"layout": "box10", "offset": 0, "endian": "big"}
    assert s["header_packet"] == "rr rr rr rr rr c5"
    assert s["chunk"] == (urb or W * 8) and s["ack"] is None
    # the bitmap packets stay out of the commands
    assert all(len(x.samples) <= 7 for x in p.commands)
    assert "x0, y0, x1, y1 as four 10-bit fields packed into 5 bytes from byte 0 (big-endian bit order)" in render(p)


def test_turing_rev_a_generated_driver(tmp_path):
    p = analyze(capture(tmp_path / "turing.pcap"))
    d, dev = _driver(p, tmp_path)
    d.set_brightness(33)                       # never captured: int(255 - 84.15) = 170
    d.set_screen(0)
    d.set_clear()
    writes = [(cl.args[0], bytes(cl.args[1])) for cl in dev.write.call_args_list]
    assert writes == [(EP, set_brightness(33)), (EP, send_command(SCREEN_OFF, 0, 0, 0, 0))] + \
        [(EP, x) for x in clear()]
    # a region that was never drawn in the capture, byte-identical to DisplayPILImage()
    dev.write.reset_mock()
    pix = gradient(50, 33, 9)
    d.send_image(pix, x=7, y=301, size=(50, 33))
    writes = [bytes(cl.args[1]) for cl in dev.write.call_args_list]
    assert writes == display_bitmap(7, 301, 50, 33, pix)
    dev.write.reset_mock()
    full = gradient(W, H, 4)
    d.send_image(full)
    assert [bytes(cl.args[1]) for cl in dev.write.call_args_list] == display_bitmap(0, 0, W, H, full)
    # the Wireshark dissector reads the packed brightness bits big-endian
    lua = dissector(p)
    assert 'f = f_brightness_value, off = 0, w = 2, le = false' in lua and "bo = 6, bw = 8" in lua


@pytest.mark.skipif(shutil.which("tshark") is None, reason="tshark not installed")
def test_turing_rev_a_dissector_in_tshark(tmp_path):
    cap = capture(tmp_path / "turing.pcap")
    lua = tmp_path / "turing.lua"
    lua.write_text(dissector(analyze(cap)), encoding="utf-8")
    # the Info column itself, as in test_dissector.py (-T fields reads it before postdissectors run)
    out = subprocess.run(["tshark", "-X", f"lua_script:{lua}", "-r", str(cap), "-Y", "usbrea",
                          "-o", 'gui.column.format:"Info","%i"'], capture_output=True, text=True, timeout=60)
    assert "Lua: Error" not in out.stderr, out.stderr
    info = out.stdout.splitlines()
    assert info[:7] == [f"brightness {v}" for v in (100, 75, 50, 25, 10, 0, 60)]
    assert info.count("screen 0") == 3 and info.count("screen 1") == 3
    # CLEAR (0x66) shares bytes 0-4 with SCREEN_OFF/ON but not the fixed bits of byte 5
    assert len(info) == 7 + 6 + 6 + 6
