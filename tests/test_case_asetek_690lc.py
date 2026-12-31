"""Case study: Asetek 690LC / EVGA CLC (2433:b200), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/asetek.py
(GPL-3.0-or-later). The packets below are written from what Modern690Lc describes, not copied
from it:
* USBXpress vendor control OUT (EP0, bmRequestType=0x40, bRequest=0x02, wLength=0):
  - wValue=0x02: clear to send (connect handshake)
  - wValue=0x01: flush buffers (begin every transaction)
* Bulk OUT (EP 0x02) and 32-byte Bulk IN (EP 0x82):
  - Status poll: [0x14, 0, 0, 0] -> fan_rpm (u16be at 0-1), pump_rpm (u16be at 8-9),
    liquid_temp = byte 10 + byte 14 / 10, firmware at 23-26.
  - Pump fixed speed (50..100%): [0x13, 0x32 + round((duty - 50) / 50 * 16)].
  - Fan fixed speed (flat 6-point profile):
    [0x11, 0, 0, 59, 60, 60, 60, 60, duty, duty, 100, 100, 100, 100].
  - LED fixed color: 19-byte 0x10 config packet + [0x23, 0x00].
  - LED rainbow speed (1..6): [0x23, speed] + 19-byte 0x10 config packet.
  - LED blackout: 19-byte 0x10 config packet with byte 13 = 0x00.
See docs/case-studies/asetek-690lc.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter

VID, PID = 0x2433, 0xB200
OUT_EP, IN_EP = 0x02, 0x82
SETUP_CTS = struct.pack("<BBHHH", 0x40, 0x02, 0x02, 0x0000, 0)
SETUP_FLUSH = struct.pack("<BBHHH", 0x40, 0x02, 0x01, 0x0000, 0)


def _reply(fan_rpm: int, pump_rpm: int, temp_c: float, fw=(2, 1, 1, 0)) -> bytes:
    whole = int(temp_c)
    tenths = round((temp_c - whole) * 10)
    b = bytearray(32)
    b[0], b[1] = (fan_rpm >> 8) & 0xFF, fan_rpm & 0xFF
    b[8], b[9] = (pump_rpm >> 8) & 0xFF, pump_rpm & 0xFF
    b[10] = whole
    b[14] = tenths
    b[23:27] = bytes(fw)
    return bytes(b)


def _config_pkt(c1=(0, 0, 0), c2=(0, 0, 0), c3=(255, 0, 0), alert_temp=45,
                i1=0, i2=0, blackout=False, fading=False, blinking=False,
                enable_alert=True) -> bytes:
    return bytes([0x10, *c1, *c2, *c3, alert_temp, i1, i2,
                  int(not blackout), int(fading), int(blinking), int(enable_alert), 0x00, 0x01])


def _pump_code(duty: int) -> int:
    return 0x32 + round((duty - 50) / 50 * 16)


POLLS = [
    (920, 2040, 28.4),
    (1180, 2310, 30.2),
    (1150, 2290, 31.5),
    (1490, 2650, 32.7),
    (1720, 2880, 35.1),
]


def build_capture(path: Path) -> Path:
    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, VID, PID, 0x0100, 1, 2, 3, 1)
    w = UsbmonWriter()
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", desc)
    marks = []
    t = 1.0

    def mark(label: str) -> None:
        nonlocal t
        marks.append({"start": t, "label": label})
        t += 0.005

    def begin_tx() -> None:
        nonlocal t
        w.control_out(t, SETUP_FLUSH, b"")
        t += 0.003

    def send(data: bytes) -> None:
        nonlocal t
        w.out(t, OUT_EP, data, 3)
        t += 0.003

    def recv(data: bytes) -> None:
        nonlocal t
        w.in_(t, IN_EP, data, 3)
        t += 0.015

    # Connect handshake: USBXpress clear_to_send
    w.control_out(t, SETUP_CTS, b"")
    t += 0.02
    # Initialize
    begin_tx()
    send(_config_pkt())
    recv(_reply(1100, 2100, 29.4))
    t += 0.5

    # Periodic status polls with observations
    for fan, pump, temp in POLLS:
        begin_tx()
        send(bytes([0x14, 0, 0, 0]))
        recv(_reply(fan, pump, temp))
        mark(f"seen fan_rpm {fan}")
        mark(f"seen pump_rpm {pump}")
        mark(f"seen liquid_temp {temp}")
        t += 0.5

    # Pump fixed speed (50..100%)
    for duty in (50, 62, 75, 88, 100):
        mark(f"pump_duty {duty}")
        begin_tx()
        send(bytes([0x13, _pump_code(duty)]))
        recv(_reply(1200, 2400, 31.0))
        t += 0.8

    # Fan fixed speed (flat 6-point profile)
    for duty in (20, 40, 60, 80, 100):
        mark(f"fan_duty {duty}")
        begin_tx()
        send(bytes([0x11, 0, 0, 59, 60, 60, 60, 60, duty, duty, 100, 100, 100, 100]))
        recv(_reply(1200, 2400, 31.0))
        t += 0.8

    # LED fixed color
    for r, g, b in ((255, 0, 0), (0, 255, 0), (0, 0, 255), (128, 64, 32)):
        mark(f"led_color {r} {g} {b}")
        begin_tx()
        send(_config_pkt(c1=(r, g, b)))
        send(bytes([0x23, 0]))
        recv(_reply(1200, 2400, 31.0))
        t += 0.8

    # LED rainbow speed (1..6)
    for spd in (1, 2, 4, 6):
        mark(f"led_rainbow {spd}")
        begin_tx()
        send(bytes([0x23, spd]))
        send(_config_pkt())
        recv(_reply(1200, 2400, 31.0))
        t += 0.8

    # LED blackout (single sample)
    mark("led_blackout")
    begin_tx()
    send(_config_pkt(blackout=True))
    recv(_reply(1200, 2400, 31.0))
    t += 0.8

    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def test_asetek_690lc_handshake_commands_and_responses(tmp_path):
    cap = build_capture(tmp_path / "asetek.pcap")
    proto = analyze(cap)

    assert (proto.vid, proto.pid) == (VID, PID)

    # Handshake: USBXpress clear_to_send
    assert len(proto.handshake) >= 1
    assert proto.handshake[0]["setup"] == SETUP_CTS.hex()
    assert proto.handshake[0]["request"] == ""

    # Commands: all prefixed with USBXpress flush_buffers
    by_name = {c.name: c for c in proto.commands}
    assert {"pump_duty", "fan_duty", "led_color", "led_rainbow", "led_blackout"} <= set(by_name)
    for name in ("pump_duty", "fan_duty", "led_color", "led_rainbow", "led_blackout"):
        assert by_name[name].xfer_type == 2
        assert by_name[name].setup == SETUP_FLUSH
        assert by_name[name].length == 0

    assert len(by_name["led_color"].steps) == 2
    assert len(by_name["led_rainbow"].steps) == 2
    assert len(by_name["led_blackout"].steps) == 1

    # Status poll reply: fan_rpm, pump_rpm, and non-adjacent split-decimal liquid_temp
    polls = [r for r in proto.responses if r.source == "background"]
    assert len(polls) == 1
    named = {f.name: f for f in polls[0].fields if f.name}
    assert set(named) == {"fan_rpm", "pump_rpm", "liquid_temp"}
    assert (named["fan_rpm"].offset, named["fan_rpm"].width, named["fan_rpm"].endian) == (0, 2, "be")
    assert (named["pump_rpm"].offset, named["pump_rpm"].width, named["pump_rpm"].endian) == (8, 2, "be")
    lt = named["liquid_temp"]
    assert (lt.offset, lt.width, lt.frac, lt.frac_offset) == (10, 1, 10, 14)

    md = render(proto)
    assert "byte 10 + byte 14 / 10" in md
    assert "bytes 10, 14" in md

    info = lookup(VID, PID)
    assert info is not None
    assert any("asetek-690lc.md" in p["url"] for p in info["projects"])


def test_asetek_690lc_generated_driver(tmp_path):
    cap = build_capture(tmp_path / "asetek.pcap")
    proto = analyze(cap)
    drv_path = tmp_path / "driver.py"
    drv_path.write_text(generate(proto), encoding="utf-8")

    spec = importlib.util.spec_from_file_location("asetek_drv", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["asetek_drv"] = mod
    spec.loader.exec_module(mod)

    sent_ctrl = []
    sent_bulk = []
    fake_dev = mock.MagicMock()
    fake_dev.is_kernel_driver_active.return_value = False
    fake_dev.ctrl_transfer.side_effect = lambda bm, req, wv, wi, data=None, *a, **kw: (
        sent_ctrl.append((bm, req, wv, wi, bytes(data) if isinstance(data, (bytes, bytearray)) else data))
    )
    fake_dev.write.side_effect = lambda ep, data, *a, **kw: sent_bulk.append((ep, bytes(data)))
    fake_dev.read.return_value = _reply(1360, 2510, 34.9)

    drv = mod.Device(fake_dev)
    drv.open()
    assert (0x40, 0x02, 0x02, 0, b"") in sent_ctrl

    # Unseen fan duty: 55%
    sent_ctrl.clear()
    sent_bulk.clear()
    drv.set_fan_duty(55)
    assert sent_ctrl == [(0x40, 0x02, 0x01, 0, b"")]
    assert sent_bulk == [(OUT_EP, bytes([0x11, 0, 0, 59, 60, 60, 60, 60, 55, 55, 100, 100, 100, 100]))]

    # Unseen LED color: (10, 200, 99)
    sent_ctrl.clear()
    sent_bulk.clear()
    drv.set_led_color(10, 200, 99)
    assert sent_ctrl == [(0x40, 0x02, 0x01, 0, b"")]
    assert sent_bulk == [(OUT_EP, _config_pkt(c1=(10, 200, 99))), (OUT_EP, bytes([0x23, 0]))]

    # Unseen rainbow speed: 3
    sent_ctrl.clear()
    sent_bulk.clear()
    drv.set_led_rainbow(3)
    assert sent_ctrl == [(0x40, 0x02, 0x01, 0, b"")]
    assert sent_bulk == [(OUT_EP, bytes([0x23, 3])), (OUT_EP, _config_pkt())]

    # Unseen status reply decoding
    parsed = mod.parse(mod.POLL_1_REPLY, _reply(1360, 2510, 34.9))
    assert parsed["fan_rpm"] == 1360
    assert parsed["pump_rpm"] == 2510
    assert parsed["liquid_temp"] == 34.9
