"""Case study: XuanFang / Turing Smart Screen 3.5" revision B (1a86:5722).

Reference: https://github.com/mathoudebine/turing-smart-screen-python/blob/36ebc0a87729d7142bde2d3147e6fad5414bd75f/library/lcd/lcd_comm_rev_b.py
SendCommand() writes 10 bytes: the command, eight payload bytes and the command again.
This case models flagship sub-revision A12 (brightness 0..255 and backplate RGB LEDs).
DisplayPILImage() sends DISPLAY_BITMAP with x0, y0, x1, y1 as four 16-bit big-endian values,
then RGB565 big-endian pixels in chunks of display width * 8 bytes.
See docs/case-studies/turing-smart-screen-rev-b.md.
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
from usb_rea.synth import UsbmonWriter, device_descriptor, gradient

HELLO, SET_ORIENTATION, DISPLAY_BITMAP, SET_LIGHTING, SET_BRIGHTNESS = 0xCA, 0xCB, 0xCC, 0xCD, 0xCE
PORTRAIT, REVERSE_PORTRAIT, LANDSCAPE, REVERSE_LANDSCAPE = 0, 1, 2, 3
W, H = 320, 480
EP = 0x02
LEVELS = (100, 75, 50, 25, 10, 0, 60)
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (32, 64, 128), (0, 0, 0))


def send_command(cmd, payload=None):
    payload = [0] * 8 if payload is None else list(payload)
    payload += [0] * (8 - len(payload))
    return bytes([cmd] + payload[:8] + [cmd])


def brightness(level):
    assert 0 <= level <= 100
    return send_command(SET_BRIGHTNESS, [int((level / 100) * 255)])


def orientation(value):
    hw = 0 if value in (PORTRAIT, REVERSE_PORTRAIT) else 1
    return send_command(SET_ORIENTATION, [hw])


def display_bitmap(x, y, width, height, pixels):
    header = struct.pack(">B4HB", DISPLAY_BITMAP, x, y, x + width - 1, y + height - 1, DISPLAY_BITMAP)
    return [header] + [pixels[i:i + W * 8] for i in range(0, len(pixels), W * 8)]


def capture(path, urb=None, images=True):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[4] = 0x02
    desc[8:12] = struct.pack("<HH", 0x1A86, 0x5722)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    w.out(t, EP, send_command(HELLO, b"HELLO"))
    w.in_(t + 0.01, 0x81, send_command(HELLO, [*b"HELLO", 0x0A, 0x12]), xtype=3)
    t += 0.5
    acts = [(f"brightness {v}%", brightness(v)) for v in LEVELS]
    acts += [(f"orientation {o}", orientation(o)) for o in (0, 2, 1, 3, 0, 2, 1, 3)]
    acts += [(f"color {r} {g} {b}", send_command(SET_LIGHTING, (r, g, b))) for r, g, b in COLORS]
    marks = []
    for label, pkt in acts:
        start = t
        w.out(t + 0.3, EP, pkt)
        t += 1.0
        marks.append({"label": label, "start": start, "end": t - 0.01})
        t += 0.5
    regions = [(0, 0, W, H)] * 3 + [
        (40, 200, 120, 40), (10, 20, 80, 30), (100, 300, 160, 48),
        (200, 100, 64, 64), (0, 400, 320, 32), (260, 32, 60, 96),
    ]
    if images:
        for n, (x, y, width, height) in enumerate(regions):
            f = display_bitmap(x, y, width, height, gradient(width, height, n, order="big"))
            pkts = [f[0]] + [c[i:i + (urb or len(c))] for c in f[1:] for i in range(0, len(c), urb or len(c))]
            for i, p in enumerate(pkts):
                w.out(t + 0.0005 * i, EP, p)
            t += 0.0005 * len(pkts) + 0.3
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def load_driver(proto, tmp_path, reply_version=0x12):
    path = tmp_path / "turing_b_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    usb.core.USBError = type("USBError", (Exception,), {})
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("turing_b_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    dev.read.return_value = list(send_command(HELLO, [*b"HELLO", 0x0A, reply_version]))
    return mod, dev


@pytest.fixture(scope="module", params=[None, 64])
def result(request, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("turing-b")
    return request.param, analyze(capture(tmp / "turing-b.pcap", request.param))


def test_turing_rev_b_commands_and_handshake(result):
    _, p = result
    assert (p.vid, p.pid) == (0x1A86, 0x5722)
    c = {x.name: x for x in p.commands}
    assert sorted(c) == ["brightness", "color", "orientation"]
    assert all(x.endpoint == EP and x.xfer_type == 3 and x.length == 10 for x in c.values())
    assert all(x.confidence == 1.0 for x in c.values())

    [hello] = p.handshake
    assert bytes.fromhex(hello["request"]) == send_command(HELLO, b"HELLO")
    assert bytes.fromhex(hello["reply"]) == send_command(HELLO, [*b"HELLO", 0x0A, 0x12])

    assert all(c["brightness"].encode(v) == brightness(v) for v in range(101))
    f = {x.offset: x for x in c["brightness"].fields}
    assert (f[1].kind, f[1].scale, f[1].bias) == ("value", 2.55, -0.5)

    for color in (*COLORS, (12, 34, 56), (250, 1, 127)):
        assert c["color"].encode(*color) == send_command(SET_LIGHTING, color)

    # Orientations 0 and 1 both select portrait; 2 and 3 both select landscape.
    o = {x.offset: x for x in c["orientation"].fields}
    assert o[1].kind == "lookup"
    assert o[1].table == {0.0: 0, 1.0: 0, 2.0: 1, 3.0: 1}
    assert all(c["orientation"].encode(v) == orientation(v) for v in range(4))
    with pytest.raises(KeyError):
        c["orientation"].encode(4)  # do not invent an orientation code


def test_turing_rev_b_bitmap_stream(result):
    urb, p = result
    [s] = p.streams
    assert (s["raw"], s["format"], s["endpoint"], s["xfer_type"]) == (True, "rgb565", EP, 3)
    assert (s["size"], s["frame_bytes"], s["byteorder"]) == ([W, H], W * H * 2, "big")
    assert (s["frames"], s["regions"]) == (9, 6)
    assert s["region"] == {"layout": "box", "offset": 1, "endian": "big"}
    assert s["header_packet"] == "cc xx xx yy yy ex ex ey ey cc"
    assert s["chunk"] == (urb or W * 8) and s["ack"] is None
    assert "16-bit big-endian" in render(p)


def test_turing_rev_b_generated_driver(result, tmp_path):
    urb, p = result
    mod, dev = load_driver(p, tmp_path)
    d = mod.Device(dev)
    assert [bytes(c.args[1]) for c in dev.write.call_args_list] == [send_command(HELLO, b"HELLO")]
    dev.write.reset_mock()

    d.set_brightness(33)
    d.set_orientation(3)
    d.set_color(12, 34, 56)
    assert [(c.args[0], bytes(c.args[1])) for c in dev.write.call_args_list] == [
        (EP, brightness(33)), (EP, orientation(3)), (EP, send_command(SET_LIGHTING, (12, 34, 56)))
    ]

    def transfer_split(packets):
        if not urb:
            return packets
        return [packets[0]] + [c[i:i + urb] for c in packets[1:] for i in range(0, len(c), urb)]

    dev.write.reset_mock()
    pix = gradient(50, 33, 9, order="big")
    d.send_image(pix, x=7, y=301, size=(50, 33))
    assert [bytes(c.args[1]) for c in dev.write.call_args_list] == transfer_split(
        display_bitmap(7, 301, 50, 33, pix))

    # A Pillow image is converted to big-endian RGB565 like library/lcd/serialize.py.
    Image = pytest.importorskip("PIL.Image")
    img = Image.new("RGB", (3, 2))
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (12, 34, 56), (0, 0, 0)]
    img.putdata(colors)
    expected = b"".join(
        (((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)).to_bytes(2, "big") for r, g, b in colors
    )
    dev.write.reset_mock()
    d.send_image(img, x=300, y=400)
    assert [bytes(c.args[1]) for c in dev.write.call_args_list] == display_bitmap(300, 400, 3, 2, expected)

    dev.write.reset_mock()
    full = gradient(W, H, 4, order="big")
    d.send_image(full)
    assert [bytes(c.args[1]) for c in dev.write.call_args_list] == transfer_split(
        display_bitmap(0, 0, W, H, full))
