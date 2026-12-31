"""Case study: Corsair Hydro H100i/H115i/H150i Pro (1b1c:0c15, 0c13, 0c12), from liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/asetek_pro.py
(GPL-3.0-or-later). The packets below are written from what HydroPro describes, not copied
from it:
* USBXpress vendor control OUT (EP0, bmRequestType=0x40, bRequest=0x02, wLength=0):
  - wValue=0x02: clear to send; wValue=0x01: flush buffers.
* Bulk OUT (EP 0x01) and Bulk IN (EP 0x81):
  - Init: pump mode [0x32, 0x01] -> 5-byte reply, firmware [0xaa] -> 7-byte reply.
  - Status polls:
    - [0xa9] -> 6 bytes, liquid_temp = byte 3 + byte 4 / 10
    - [0x41, 0x00] -> 6 bytes, fan1_rpm = u16be at bytes 4-5
    - [0x41, 0x01] -> 6 bytes, fan2_rpm = u16be at bytes 4-5
    - [0x33] -> 4 bytes, pump_mode at byte 3 (0=quiet, 1=balanced, 2=performance)
    - [0x31] -> 5 bytes, pump_rpm = u16be at bytes 3-4
  - Fan fixed speed: [0x42, fan_index, duty] -> 32-byte reply.
  - Pump mode: [0x32, mode_index] -> 5-byte reply.
  - Fixed color (2 packets): [0x56, 0x02, r, g, b, r, g, b] + [0x55, 0x01].
  - Pulse color (3 packets): [0x56, 0x01, r, g, b] + [0x53, speed] + [0x52, 0x01].
See docs/case-studies/corsair-hydro-pro.md.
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

VID, PID = 0x1B1C, 0x0C15
OUT_EP, IN_EP = 0x01, 0x81
SETUP_CTS = struct.pack("<BBHHH", 0x40, 0x02, 0x02, 0x0000, 0)
SETUP_FLUSH = struct.pack("<BBHHH", 0x40, 0x02, 0x01, 0x0000, 0)

PUMP_MODES = ["quiet", "balanced", "performance"]

POLLS = [
    (29, 3, 920, 950, 1, 2160),
    (30, 8, 1210, 1180, 0, 1140),
    (32, 4, 1540, 1490, 2, 2850),
    (31, 1, 1080, 1110, 1, 2180),
    (33, 6, 1620, 1580, 2, 2910),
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

    def post(out_b: list[int], in_b: list[int]) -> None:
        nonlocal t
        w.out(t, OUT_EP, bytes(out_b), 3)
        t += 0.003
        w.in_(t, IN_EP, bytes(in_b), 3)
        t += 0.015

    # Connect handshake + firmware query
    w.control_out(t, SETUP_CTS, b"")
    t += 0.01
    w.control_out(t, SETUP_FLUSH, b"")
    t += 0.01
    post([0x32, 0x01], [0x32, 0x12, 0x34, 0x01, 0x00])
    post([0xAA], [0xAA, 0x12, 0x34, 1, 0, 4, 0])
    t += 0.5

    # Periodic status polls
    for ti, td, f1, f2, pm, pr in POLLS:
        post([0xA9], [0xA9, 0x12, 0x34, ti, td, 0x00])
        post([0x41, 0x00], [0x41, 0x12, 0x34, 0x00, f1 >> 8, f1 & 0xFF])
        post([0x41, 0x01], [0x41, 0x12, 0x34, 0x01, f2 >> 8, f2 & 0xFF])
        post([0x33], [0x33, 0x12, 0x34, pm])
        post([0x31], [0x31, 0x12, 0x34, pr >> 8, pr & 0xFF])
        mark(f"seen liquid_temp {ti}.{td}")
        mark(f"seen fan1_rpm {f1}")
        mark(f"seen fan2_rpm {f2}")
        mark(f"seen pump_mode {PUMP_MODES[pm]}")
        mark(f"seen pump_rpm {pr}")
        t += 0.5

    # Fan fixed speed (channel 1 and channel 2)
    for ch, duty in [(1, 25), (1, 50), (1, 75), (1, 100), (2, 30), (2, 60), (2, 90)]:
        mark(f"fan {ch} {duty}")
        post([0x42, ch - 1, duty], [0x42, 0x12, 0x34] + [0] * 29)
        t += 0.3

    # Pump mode
    for idx, mode in enumerate(PUMP_MODES):
        mark(f"pump {mode}")
        post([0x32, idx], [0x32, 0x12, 0x34, idx, 0x00])
        t += 0.3

    # Fixed color using #RRGGBB hex labels (duplicated RGB + commit)
    for r, g, b in [(255, 0, 0), (0, 255, 0), (0, 0, 255), (18, 52, 86), (200, 100, 50)]:
        mark(f"color #{r:02x}{g:02x}{b:02x}")
        post([0x56, 0x02, r, g, b, r, g, b], [0x56, 0x12, 0x34])
        post([0x55, 0x01], [0x55, 0x12, 0x34])
        t += 0.3

    # Pulse color (3-packet transaction: color + normal speed 0x37 + commit 0x52 0x01)
    for r, g, b in [(255, 0, 0), (0, 255, 0), (0, 0, 255), (100, 200, 50)]:
        mark(f"pulse #{r:02x}{g:02x}{b:02x}")
        post([0x56, 0x01, r, g, b], [0x56, 0x12, 0x34])
        post([0x53, 0x37], [0x53, 0x12, 0x34])
        post([0x52, 0x01], [0x52, 0x12, 0x34])
        t += 0.3

    w.save(path)
    marks_path = path.with_suffix(path.suffix + ".actions.json")
    marks_path.write_text(json.dumps(marks), encoding="utf-8")
    return path


def test_corsair_hydro_pro(tmp_path):
    cap = build_capture(tmp_path / "hydro_pro.pcap")
    proto = analyze(cap)

    # Handshake: USBXpress CTS, flush, firmware read (0xaa)
    assert len(proto.handshake) >= 3
    assert any(h.get("setup") == SETUP_CTS.hex() for h in proto.handshake)
    assert any(h.get("setup") == SETUP_FLUSH.hex() for h in proto.handshake)
    assert any(h.get("request") == "aa" for h in proto.handshake)

    cmds = {c.name: c for c in proto.commands}
    assert {"fan", "color", "pulse", "pump quiet", "pump balanced", "pump performance"} <= set(cmds)

    # Fan: channel 1/2 -> byte 1 = ch - 1, duty -> byte 2
    assert cmds["fan"].encode(1, 42) == bytes([0x42, 0x00, 42])
    assert cmds["fan"].encode(2, 85) == bytes([0x42, 0x01, 85])
    # Unseen channel 3 (H150i Pro) works via the linear channel formula
    assert cmds["fan"].encode(3, 60) == bytes([0x42, 0x02, 60])

    # Fixed color: duplicated RGB + 0x55 0x01 commit
    color_pkts = cmds["color"].encode_all(0x12, 0xAB, 0xCD)
    assert color_pkts == [
        bytes([0x56, 0x02, 0x12, 0xAB, 0xCD, 0x12, 0xAB, 0xCD]),
        bytes([0x55, 0x01]),
    ]

    # Pulse color: 3-packet transaction
    pulse_pkts = cmds["pulse"].encode_all(0x33, 0x66, 0x99)
    assert pulse_pkts == [
        bytes([0x56, 0x01, 0x33, 0x66, 0x99]),
        bytes([0x53, 0x37]),
        bytes([0x52, 0x01]),
    ]

    # All 5 status readings decoded from the 5 distinct polls
    readings = {f.name: (r, f) for r in proto.responses for f in r.fields if f.name}
    assert set(readings) == {"liquid_temp", "fan1_rpm", "fan2_rpm", "pump_mode", "pump_rpm"}
    r_temp, f_temp = readings["liquid_temp"]
    assert r_temp.query_payload == "a9"
    assert (f_temp.offset, f_temp.width, f_temp.frac) == (3, 2, 10)
    r_f1, f_f1 = readings["fan1_rpm"]
    assert r_f1.query_payload == "41 00"
    assert (f_f1.offset, f_f1.width, f_f1.endian) == (4, 2, "be")
    r_f2, f_f2 = readings["fan2_rpm"]
    assert r_f2.query_payload == "41 01"
    assert (f_f2.offset, f_f2.width, f_f2.endian) == (4, 2, "be")
    r_pm, f_pm = readings["pump_mode"]
    assert r_pm.query_payload == "33"
    assert f_pm.offset == 3
    assert f_pm.table == {0: "quiet", 1: "balanced", 2: "performance"}
    r_pr, f_pr = readings["pump_rpm"]
    assert r_pr.query_payload == "31"
    assert (f_pr.offset, f_pr.width, f_pr.endian) == (3, 2, "be")

    # Report renders cleanly
    md = render(proto)
    assert "pump_mode" in md and "liquid_temp" in md and "fan1_rpm" in md

    # Generated driver runs and produces exact wire bytes on unseen values
    drv_path = tmp_path / "driver.py"
    drv_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("drv_hydro_pro", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["drv_hydro_pro"] = mod
    spec.loader.exec_module(mod)

    sent = []
    dev = mock.MagicMock()
    dev.is_kernel_driver_active.return_value = False
    dev.write.side_effect = lambda ep, data, *a, **kw: sent.append((ep, bytes(data)))
    dev.read.return_value = bytes([0xAA, 0x12, 0x34, 1, 0, 4, 0])
    drv = mod.Device(dev)
    drv.open()
    assert (OUT_EP, bytes([0xAA])) in sent
    sent.clear()
    drv.set_fan(3, 73)
    drv.set_color(0x10, 0x20, 0x30)
    drv.set_pulse(0xFE, 0xDC, 0xBA)
    assert sent == [
        (OUT_EP, bytes([0x42, 0x02, 73])),
        (OUT_EP, bytes([0x56, 0x02, 0x10, 0x20, 0x30, 0x10, 0x20, 0x30])),
        (OUT_EP, bytes([0x55, 0x01])),
        (OUT_EP, bytes([0x56, 0x01, 0xFE, 0xDC, 0xBA])),
        (OUT_EP, bytes([0x53, 0x37])),
        (OUT_EP, bytes([0x52, 0x01])),
    ]

    # Parse unseen replies through the generated driver
    assert mod.parse(mod.POLL_1_REPLY, bytes([0xA9, 0x12, 0x34, 34, 7, 0x00]))["liquid_temp"] == 34.7
    assert mod.parse(mod.POLL_2_REPLY, bytes([0x41, 0x12, 0x34, 0x00, 0x05, 0xDC]))["fan1_rpm"] == 1500
    assert mod.parse(mod.POLL_3_REPLY, bytes([0x41, 0x12, 0x34, 0x01, 0x06, 0x40]))["fan2_rpm"] == 1600
    assert mod.parse(mod.POLL_4_REPLY, bytes([0x33, 0x12, 0x34, 0x02]))["pump_mode"] == "performance"
    assert mod.parse(mod.POLL_5_REPLY, bytes([0x31, 0x12, 0x34, 0x0A, 0xF0]))["pump_rpm"] == 2800

    # Lookup knows all three Hydro Pro PIDs
    for pid in (0x0C12, 0x0C13, 0x0C15):
        info = lookup(0x1B1C, pid)
        assert info["status"] == "documented"
