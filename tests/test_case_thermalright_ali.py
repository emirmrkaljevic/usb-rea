"""Case study: Thermalright LCD, ALi 480x480 HID (0418:5304), linux-thermalright-lcd-control.

Reference (Apache-2.0): https://github.com/rejeb/linux-thermalright-lcd-control at e249ed9,
src/thermalright_lcd_control/device_controller/display/
- hid_devices.py, DisplayDevice04185304: 480x480, chunk size 512, get_header() =
  struct.pack('<BBHHH', 0x69, 0x88, 480, 480, 0).
- display_device.py: a frame is header + encode_rgb565_le_columns(image); _prepare_frame_packets()
  cuts it into 512-byte chunks, zero pads the last one and puts report id 0x00 in front of each.
- image_encoder.py, encode_rgb565_le_columns(): RGB565 little-endian, the picture flipped top to
  bottom and sent column by column, the last pixel of every column set to 0.
- device_probe.py, _T3_INIT / parse_hid_t3_response(): the F5-prefix handshake (1040 bytes, report
  id 0x00 in front); the reply is valid when resp[0] is 0x65 or 0x66 and it has 14+ bytes.
The reference has no brightness or rotation command for this device (rotation turns the picture
before it is encoded). hidapi drops report id 0x00 before the data goes on the wire, so the capture
holds each write without it. See docs/case-studies/thermalright-ali-lcd.md.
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
from usb_rea.streams import testcard as card_rgb
from usb_rea.synth import UsbmonWriter, device_descriptor

W, H = 480, 480
CHUNK = 512
REPORT_ID = bytes([0x00])
# the HID endpoints are not part of the reference (hidapi picks them); any interrupt pair works
EP_OUT, EP_IN = 0x01, 0x81

_T3_INIT = (bytes([0xF5, 0x00, 0x01, 0x00, 0xBC, 0xFF, 0xB6, 0xC8])
            + bytes(4) + b"\x00\x04\x00\x00" + bytes(1024))    # 1040 bytes
# the shortest answer parse_hid_t3_response() accepts (0x65: FBL 100), padded to a 64-byte report
REPLY = bytes([0x65]) + bytes(63)


def parse_hid_t3_response(resp):
    if len(resp) < 14 or resp[0] not in (0x65, 0x66):
        raise ValueError("invalid HID type-3 handshake response")
    return resp[0] - 1


def get_header():
    return struct.pack('<BBHHH', 0x69, 0x88, 480, 480, 0)


def encode_rgb565_le_columns(rgb, width=W, height=H):
    """encode_rgb565_le_columns() without numpy: rgb is width x height RGB888 bytes row by row.
    arr[::-1].transpose(1, 0, 2), the RGB565 masks, out[:, -1] = 0, little-endian."""
    out = bytearray()
    for x in range(width):
        for j in range(height):
            if j == height - 1:
                out += b"\x00\x00"
                continue
            i = ((height - 1 - j) * width + x) * 3
            v = ((rgb[i] & 0xF8) << 8) | ((rgb[i + 1] & 0xFC) << 3) | (rgb[i + 2] >> 3)
            out += v.to_bytes(2, "little")
    return bytes(out)


def _prepare_frame_packets(img_bytes, chunk_size=CHUNK):
    frame_packets = []
    for i in range(0, len(img_bytes), chunk_size):
        chunk = img_bytes[i:i + chunk_size]
        if len(chunk) < chunk_size:
            chunk += b"\x00" * (chunk_size - len(chunk))
        frame_packets.append(REPORT_ID + chunk)
    return frame_packets


def frame(rgb):
    """What send() writes for one picture (encode_and_cache_frame(), then _prepare_frame_packets())."""
    return _prepare_frame_packets(get_header() + encode_rgb565_le_columns(rgb))


def picture(n, black_top=False):
    """A smooth test picture (red across, green down, shifted by n) as RGB888 rows."""
    out = bytearray()
    for y in range(H):
        for x in range(W):
            out += bytes((0, 0, 0)) if black_top and y == 0 else \
                bytes(((x * 255 // (W - 1) + 4 * n) & 0xFF, y * 255 // (H - 1), 0x60))
    return bytes(out)


def capture(path, card=True):
    """The handshake, then the test card (labelled) and four pictures (no labels), each frame one
    run of 901 interrupt OUT reports. card=False: the four pictures only, the last one labelled."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x0418, 0x5304)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    w.out(t, EP_OUT, (REPORT_ID + _T3_INIT)[1:], xtype=1)   # hidapi: report id 0 is not sent
    w.in_(t + 0.004, EP_IN, REPLY)
    t += 0.5
    shows = ([("test card", card_rgb(W, H))] if card else []) + [(None, picture(n)) for n in range(4)]
    if not card:
        shows[-1] = ("picture 3", shows[-1][1])
    marks = []
    for label, rgb in shows:
        start = t
        for i, p in enumerate(frame(rgb)):
            w.out(t + 0.0004 * i, EP_OUT, p[1:], xtype=1)
        t += 0.0004 * 901 + 0.3
        if label:
            marks.append({"label": label, "start": start, "end": t - 0.01})
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "thermalright_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("thermalright_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    dev.read.return_value = REPLY
    return mod.Device(dev), dev


def test_reference_port_matches_numpy_encoder():
    np = pytest.importorskip("numpy")
    rgb = picture(5)
    arr = np.frombuffer(rgb, dtype=np.uint8).reshape(H, W, 3)
    # encode_rgb565_le_columns() from image_encoder.py, as is
    arr_t = np.ascontiguousarray(arr[::-1].transpose(1, 0, 2))
    out = (arr_t[..., 0].astype(np.uint16) & 0xF8) << 8
    out |= (arr_t[..., 1].astype(np.uint16) & 0xFC) << 3
    out |= arr_t[..., 2].astype(np.uint16) >> 3
    out[:, -1] = 0
    assert out.astype('<u2').tobytes() == encode_rgb565_le_columns(rgb)
    assert parse_hid_t3_response(REPLY) == 100


def test_thermalright_ali_stream(tmp_path):
    p = analyze(capture(tmp_path / "ali.pcap"))
    assert (p.vid, p.pid) == (0x0418, 0x5304)
    assert p.commands == []          # every host->device message is the handshake or a frame
    [s] = p.streams
    assert (s["raw"], s["format"], s["endpoint"], s["xfer_type"]) == (True, "rgb565", EP_OUT, 1)
    assert (s["size"], s["frame_bytes"], s["byteorder"], s["channel_order"]) == ([W, H], W * H * 2, "little", "rgb")
    assert (s["frames"], s["regions"], s["chunk"], s["padded"]) == (5, 0, CHUNK, True)
    assert s["packets_per_frame"] == [901, 901] and s["ack"] is None
    # the 8-byte header at the start of the first report, width and height as 16-bit little-endian
    assert s["header_inline"] and s["header_packet"] == "69 88 ww ww hh hh 00 00"
    assert s["region"] == {"layout": "wh", "offset": 2, "endian": "little"}
    # flipped top to bottom, then column by column: read off the test card
    assert s["scan"] == {"columns": True, "flip_x": False, "flip_y": True}
    text = render(p)
    assert "Scan order: column by column, left to right, each column bottom to top" in text
    assert "`69 88 ww ww hh hh 00 00`" in text


def test_thermalright_ali_handshake(tmp_path):
    p = analyze(capture(tmp_path / "ali.pcap"))
    [step] = p.handshake
    assert (step["endpoint"], step["xfer_type"], step["reply_endpoint"]) == (EP_OUT, 1, EP_IN)
    assert bytes.fromhex(step["request"]) == _T3_INIT and bytes.fromhex(step["reply"]) == REPLY
    # a zero-padded reply is not taken for a checksum over zeros
    assert step["reply_checksum"] is None and step["request_checksum"] is None


def test_thermalright_ali_generated_driver(tmp_path):
    from PIL import Image
    p = analyze(capture(tmp_path / "ali.pcap"))
    d, dev = _driver(p, tmp_path)
    # open() replays the F5 handshake exactly as _probe_hid_t3() writes it
    assert [(c.args[0], bytes(c.args[1])) for c in dev.write.call_args_list] == [(EP_OUT, _T3_INIT)]
    # a picture never captured, upright as Pillow holds it: turned, flipped, cut and padded like
    # the reference. The reference also zeroes the last pixel of each column (the top row), which
    # the driver cannot know, so this picture has a black top row and matches byte for byte
    dev.write.reset_mock()
    rgb = picture(9, black_top=True)
    d.send_image(Image.frombytes("RGB", (W, H), rgb))
    sent = [(c.args[0], bytes(c.args[1])) for c in dev.write.call_args_list]
    assert sent == [(EP_OUT, x[1:]) for x in frame(rgb)]
    # with a coloured top row only those 480 pixels differ
    dev.write.reset_mock()
    rgb = picture(11)
    d.send_image(Image.frombytes("RGB", (W, H), rgb))
    got = b"".join(bytes(c.args[1]) for c in dev.write.call_args_list)
    want = b"".join(x[1:] for x in frame(rgb))
    assert len(got) == len(want) == 901 * CHUNK
    top_row = {8 + 2 * (x * H + H - 1) + b for x in range(W) for b in (0, 1)}
    diff = {i for i in range(len(got)) if got[i] != want[i]}
    assert diff and diff <= top_row


def test_thermalright_ali_without_test_card(tmp_path):
    # no test card: the header length still comes out right (the pictures share their first
    # pixel byte, so the common start of the frames is 9 bytes; RGB565 pixels end on an even byte)
    p = analyze(capture(tmp_path / "ali.pcap", card=False))
    [s] = p.streams
    assert s["header_packet"] == "69 88 ww ww hh hh 00 00" and s["frames"] == 4
    # but neither the scan order nor the channel order can be told
    assert s["scan"] is None and s["channel_order"] is None
