"""Case study: Razer mouse DPI over 90-byte HID feature reports (OpenRazer).

Reference (GPL-2.0, only the documented layout is used, no code copied):
https://github.com/openrazer/openrazer/tree/master/driver
- razercommon.h, struct razer_report: status, transaction id, remaining packets (2 bytes, BE),
  protocol type, data size, command class, command id, 80 argument bytes, crc, reserved = 90 bytes.
- razercommon.c, razer_calculate_crc(): XOR of bytes 2 to 87. razer_send_control_msg(): HID
  SET_REPORT (bmRequestType 0x21, bRequest 0x09, wValue 0x0300), then GET_REPORT for the answer.
- razerchromacommon.c, razer_chroma_misc_set_dpi_xy(): class 0x04, id 0x05, data size 0x07,
  arguments VARSTORE (0x01), DPI X big-endian, DPI Y big-endian, 0, 0.
- razermouse_driver.c: transaction id 0xff for the Viper Mini (1532:008a) group.
The vendor app normally sets X and Y to the same DPI. Then the two values cancel in the XOR and the
checksum byte never changes, which usb-rea now points out instead of calling it a plain constant.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

SET_REPORT = bytes([0x21, 0x09, 0x00, 0x03, 0x00, 0x00, 90, 0])
GET_REPORT = bytes([0xA1, 0x01, 0x00, 0x03, 0x00, 0x00, 90, 0])


def razer_report(tid, cls, cid, size, args):
    r = bytearray(90)
    r[1], r[5], r[6], r[7] = tid, size, cls, cid
    r[8:8 + len(args)] = bytes(args)
    crc = 0
    for b in r[2:88]:
        crc ^= b
    r[88] = crc
    return bytes(r)


def set_dpi_xy(x, y):
    return razer_report(0xFF, 0x04, 0x05, 0x07, [0x01, x >> 8, x & 0xFF, y >> 8, y & 0xFF, 0, 0])


def capture(path, pairs, split=True):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x1532, 0x008A)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    for x, y in pairs:
        marks.append({"label": f"dpi {x} {y}" if split else f"dpi {x}", "start": t, "end": t + 0.5})
        pkt = set_dpi_xy(x, y)
        w.control_out(t + 0.1, SET_REPORT, pkt)
        w.control_in(t + 0.11, GET_REPORT, bytes([0x02]) + pkt[1:])   # status 0x02: done
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "razer_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("razer_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


SPLIT = [(400, 400), (800, 1600), (1600, 800), (3200, 3200), (6400, 1200), (1200, 2400), (2000, 1000)]


def test_razer_dpi_xy_checksum_and_driver(tmp_path):
    p = analyze(capture(tmp_path / "rz.pcap", SPLIT))
    assert (p.vid, p.pid) == (0x1532, 0x008A)
    (c,) = p.commands
    assert c.setup == SET_REPORT and c.length == 90
    f = {x.offset: x for x in c.fields}
    assert [f[i].const for i in (1, 5, 6, 7, 8)] == [0xFF, 0x07, 0x04, 0x05, 0x01]
    assert (f[9].width, f[9].endian, f[9].index) == (2, "be", 0)
    assert (f[11].width, f[11].endian, f[11].index) == (2, "be", 1)
    assert f[88].kind == "checksum" and f[88].algo == "xor8" and f[88].covers == (2, 88)
    for x, y in ((450, 450), (900, 3600), (26000, 100)):           # never captured
        assert c.encode(x, y) == set_dpi_xy(x, y)
    dev, usb = _driver(p, tmp_path)
    dev.set_dpi(1800, 900)
    (call,) = usb.ctrl_transfer.call_args_list
    assert call.args[:4] == (0x21, 0x09, 0x0300, 0x0000) and bytes(call.args[4]) == set_dpi_xy(1800, 900)
    assert "| 88 | checksum | `xor8(bytes[2:88])` |" in render(p)


def test_razer_dpi_equal_axes_flags_the_hidden_checksum(tmp_path):
    p = analyze(capture(tmp_path / "rz.pcap", [(d, d) for d in (400, 800, 1600, 3200, 6400, 1200, 2000)], split=False))
    (c,) = p.commands
    f = {x.offset: x for x in c.fields}
    # X and Y are copies, so the xor over them is always 0 and byte 88 never changes
    assert f[88].kind == "const" and f[88].const == 0x07
    assert any("byte 88 stayed 0x07 but equals xor8(bytes[2:88])" in n and "9-12" in n for n in c.notes)
    for d in (450, 5000):                                            # still right while X == Y
        assert c.encode(d) == set_dpi_xy(d, d)
