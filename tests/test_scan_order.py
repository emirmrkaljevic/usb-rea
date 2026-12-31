"""Scan order (row or column first, from which corner) read off the usb-rea test card, and the
length of a draw command at the start of a frame whose last packet the app zero pads."""
import importlib.util
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.handshake import _checksum
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.streams import SCANS, _scan_pos, scan_text
from usb_rea.streams import testcard as card
from usb_rea.synth import UsbmonWriter, gradient

W, H = 320, 240


def _rgb565(rgb: bytes) -> bytes:
    return b"".join(((rgb[i] >> 3) << 11 | (rgb[i + 1] >> 2) << 5 | rgb[i + 2] >> 3).to_bytes(2, "little")
                    for i in range(0, len(rgb), 3))


def _scanned(pix: bytes, scan: dict, bpp: int = 2) -> bytes:
    """Row-by-row pixels re-sent in this scan order (the k-th pixel sent is the one at _scan_pos(k))."""
    out = bytearray()
    for k in range(W * H):
        x, y = _scan_pos(k, W, H, scan)
        out += pix[(y * W + x) * bpp:(y * W + x + 1) * bpp]
    return bytes(out)


def _capture(path, frames, chunk=1024, head=b""):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    for f in frames:
        data = head + f
        pkts = [data[i:i + chunk].ljust(chunk, b"\x00") for i in range(0, len(data), chunk)]
        for i, p in enumerate(pkts):
            w.out(t + 0.0005 * i, 0x02, p)
        t += 0.0005 * len(pkts) + 0.3
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps([]), encoding="utf-8")
    return path


@pytest.mark.parametrize("scan", SCANS, ids=scan_text)
def test_scan_order_from_test_card(tmp_path, scan):
    tc = _scanned(_rgb565(card(W, H)), scan)
    frames = [_scanned(gradient(W, H, n), scan) for n in range(3)] + [tc]
    p = analyze(_capture(tmp_path / "s.pcap", frames))
    [s] = p.streams
    assert s["size"] == [W, H] and s["channel_order"] == "rgb"
    assert s["scan"] == scan
    assert ("Scan order: " + scan_text(scan)) in render(p)
    # the generated driver turns an upright Pillow picture into the same bytes
    from PIL import Image
    path = tmp_path / "drv.py"
    path.write_text(generate(p), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("drv", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    mod.Device(dev).send_image(Image.frombytes("RGB", (W, H), card(W, H)))
    assert b"".join(bytes(c.args[1]) for c in dev.write.call_args_list) == tc


def test_no_scan_order_without_test_card(tmp_path):
    p = analyze(_capture(tmp_path / "s.pcap", [gradient(W, H, n) for n in range(4)]))
    [s] = p.streams
    assert s["scan"] is None and "Scan order" not in render(p)


@pytest.mark.parametrize("hl", [6, 8, 12])
def test_padded_frame_with_command_at_its_start(tmp_path, hl):
    # a draw command with width and height (16-bit little-endian from byte 2), then the pixels,
    # the last packet padded with zeros; the frame no longer adds up to a whole number of pixels
    head = bytes([0x5a, 0xa5]) + W.to_bytes(2, "little") + H.to_bytes(2, "little") + bytes(range(1, hl - 5))
    head = head[:hl]
    frames = [gradient(W, H, n) for n in range(4)]
    p = analyze(_capture(tmp_path / "s.pcap", frames, head=head))
    [s] = p.streams
    assert s["header_inline"] and s["padded"] and s["size"] == [W, H]
    assert s["region"] == {"layout": "wh", "offset": 2, "endian": "little"}
    assert len(s["header_packet"].split()) == hl
    assert s["header_packet"].startswith("5a a5 ww ww hh hh")


def test_one_short_padded_packet_is_not_a_frame(tmp_path):
    # 64-byte commands padded with zeros (a brightness command) do not make a 1x1 picture stream
    w = UsbmonWriter()
    for i in range(10):
        w.out(1_760_000_000.0 + i, 0x01, bytes([0x12, 0x01, 0x00, 0x80, i * 10]).ljust(64, b"\x00"), xtype=1)
    w.save(tmp_path / "c.pcap")
    Path(str(tmp_path / "c.pcap") + ".actions.json").write_text("[]", encoding="utf-8")
    assert analyze(tmp_path / "c.pcap").streams == []


def test_no_checksum_over_zero_bytes():
    # a reply padded with zeros after one status byte fits sum16 of bytes 1.. trivially
    assert _checksum([bytes([0x65]) + bytes(63)]) is None
    assert _checksum([bytes(64), bytes(64)]) is None
