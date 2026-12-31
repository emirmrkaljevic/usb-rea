"""Case study: Aquacomputer D5 Next (0c70:f00e), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/aquacomputer.py
(GPL-3.0-or-later). The packets below are written from what that file describes, not copied from it:
* Unsolicited 158-byte (0x9E) HID interrupt IN status reports sent every second on EP 0x81,
  with big-endian u16 readings:
  - +12V rail at 0x37 (* 0.01 V), +5V rail at 0x39 (* 0.01 V)
  - liquid temperature at 0x57 (* 0.01 C)
  - fan sensors at 0x5F (+0x08 rpm) and pump sensors at 0x6C (+0x02 voltage * 0.01 V,
    +0x04 current * 0.001 A, +0x06 power * 0.01 W, +0x08 rpm).
* Fixed pump/fan speed via 809-byte (0x329) HID Feature SET_REPORT 0x03 (wValue=0x0303):
  - pump control at 0x96 (mode=0, duty * 100 as u16be at 0x97..0x98)
  - fan control at 0x41 (mode=0, duty * 100 as u16be at 0x42..0x43)
  - trailing CRC-16/USB (u16be at bytes 807..808) over bytes 1..807.
See docs/case-studies/aquacomputer-d5next.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.checksums import compute
from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x0C70, 0xF00E
STATUS_LEN = 0x9E  # 158 bytes
CTRL_LEN = 0x329   # 809 bytes
IN_EP = 0x81


def make_ctrl(pump_duty: int, fan_duty: int) -> bytes:
    buf = bytearray(CTRL_LEN)
    buf[0] = 0x03
    buf[1:5] = b"\x01\x02\x03\x04"
    buf[0x96] = 0
    buf[0x97:0x99] = (pump_duty * 100).to_bytes(2, "big")
    buf[0x41] = 0
    buf[0x42:0x44] = (fan_duty * 100).to_bytes(2, "big")
    crc = compute("crc16_usb", buf[1 : CTRL_LEN - 2])
    buf[CTRL_LEN - 2 : CTRL_LEN] = crc.to_bytes(2, "big")
    return bytes(buf)


def make_status(
    temp_c: float,
    v12: float,
    v5: float,
    pump_rpm: int,
    pump_w: float,
    pump_v: float,
    pump_a: float,
    fan_rpm: int,
) -> bytes:
    buf = bytearray(STATUS_LEN)
    buf[0] = 0x01
    buf[0x03:0x05] = (12345).to_bytes(2, "big")
    buf[0x05:0x07] = (54321).to_bytes(2, "big")
    buf[0x0D:0x0F] = (1030).to_bytes(2, "big")
    buf[0x37:0x39] = round(v12 * 100).to_bytes(2, "big")
    buf[0x39:0x3B] = round(v5 * 100).to_bytes(2, "big")
    buf[0x57:0x59] = round(temp_c * 100).to_bytes(2, "big")
    buf[0x6C + 0x02 : 0x6C + 0x04] = round(pump_v * 100).to_bytes(2, "big")
    buf[0x6C + 0x04 : 0x6C + 0x06] = round(pump_a * 1000).to_bytes(2, "big")
    buf[0x6C + 0x06 : 0x6C + 0x08] = round(pump_w * 100).to_bytes(2, "big")
    buf[0x6C + 0x08 : 0x6C + 0x0A] = pump_rpm.to_bytes(2, "big")
    buf[0x5F + 0x08 : 0x5F + 0x0A] = fan_rpm.to_bytes(2, "big")
    return bytes(buf)


READINGS = [
    (28.45, 12.08, 4.98, 2400, 6.24, 9.20, 0.520, 1100),
    (29.10, 12.05, 4.99, 3100, 9.80, 9.45, 0.815, 1350),
    (30.25, 11.98, 5.01, 3850, 14.40, 9.72, 1.204, 1600),
    (31.80, 12.02, 4.97, 4500, 19.12, 9.95, 1.592, 1850),
    (33.05, 11.95, 5.00, 2800, 8.10, 9.35, 0.678, 1220),
    (27.80, 12.10, 5.02, 2100, 5.15, 9.05, 0.428, 950),
    (32.40, 11.99, 4.96, 4200, 16.90, 9.88, 1.411, 1740),
    (29.65, 12.06, 5.03, 3400, 11.20, 9.55, 0.931, 1480),
    (31.15, 12.01, 4.95, 3950, 15.05, 9.78, 1.255, 1660),
    (28.90, 12.07, 4.99, 2650, 7.35, 9.28, 0.612, 1180),
]


def capture(path: Path) -> Path:
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 1.0
    marks = []

    for idx, r in enumerate(READINGS):
        t += 1.0
        w.in_(t, IN_EP, make_status(*r), xtype=1)
        if idx < 6:
            marks.append({"label": f"seen liquid_temp {r[0]:.2f}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen v12 {r[1]:.2f}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen v5 {r[2]:.2f}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen pump_rpm {r[3]}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen pump_power {r[4]:.2f}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen pump_voltage {r[5]:.2f}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen pump_current {r[6]:.3f}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen fan_rpm {r[7]}", "start": t + 0.02, "end": t + 0.02})

    set_setup = bytes([0x21, 0x09, 0x03, 0x03, 0x00, 0x00]) + struct.pack("<H", CTRL_LEN)
    get_setup = bytes([0xA1, 0x01, 0x03, 0x03, 0x00, 0x00]) + struct.pack("<H", CTRL_LEN)

    for duty in (0, 25, 50, 75, 100):
        t += 1.0
        marks.append({"label": f"pump {duty}", "start": t, "end": t + 0.5})
        w.control_in(t + 0.05, get_setup, make_ctrl(50, 50))
        w.control_out(t + 0.30, set_setup, make_ctrl(duty, 50))

    for duty in (0, 20, 60, 100):
        t += 1.0
        marks.append({"label": f"fan {duty}", "start": t, "end": t + 0.5})
        w.control_in(t + 0.05, get_setup, make_ctrl(50, 50))
        w.control_out(t + 0.30, set_setup, make_ctrl(50, duty))

    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    cap = capture(tmp_path_factory.mktemp("d5next") / "d5next.pcap")
    proto = analyze(cap)
    return proto, render(proto)


def test_d5next_commands_and_crc16_usb(result):
    proto, md = result
    assert (proto.vid, proto.pid) == (VID, PID)
    cmds = {c.name: c for c in proto.commands}
    assert {"pump", "fan"} <= cmds.keys()

    pump = cmds["pump"]
    assert pump.length == CTRL_LEN
    pf = {f.offset: f for f in pump.fields if f.kind != "const"}
    assert pf[0x97].kind == "value" and pf[0x97].width == 2 and pf[0x97].endian == "be"
    assert pf[0x97].scale == 100.0 and pf[0x97].bias == 0.0
    assert pf[CTRL_LEN - 2].kind == "checksum" and pf[CTRL_LEN - 2].algo == "crc16_usb"
    assert pf[CTRL_LEN - 2].width == 2 and pf[CTRL_LEN - 2].endian == "be"
    assert pf[CTRL_LEN - 2].covers == (1, CTRL_LEN - 2)
    assert pump.encode(33) == make_ctrl(33, 50)

    fan = cmds["fan"]
    assert fan.length == CTRL_LEN
    ff = {f.offset: f for f in fan.fields if f.kind != "const"}
    assert ff[0x42].kind == "value" and ff[0x42].width == 2 and ff[0x42].endian == "be"
    assert ff[0x42].scale == 100.0 and ff[0x42].bias == 0.0
    assert ff[CTRL_LEN - 2].kind == "checksum" and ff[CTRL_LEN - 2].algo == "crc16_usb"
    assert fan.encode(67) == make_ctrl(50, 67)
    assert "crc16_usb" in md


def test_d5next_status_report_and_const_high_byte_voltages(result):
    proto, _ = result
    reports = [r for r in proto.responses if r.source == "report"]
    assert len(reports) == 1
    r = reports[0]
    assert r.length == STATUS_LEN and r.answered == len(READINGS) and r.period_ms == 1000.0
    by_name = {f.name: f for f in r.fields if f.name}
    expected = {
        "v12": (0x37, 100.0),
        "v5": (0x39, 100.0),
        "liquid_temp": (0x57, 100.0),
        "fan_rpm": (0x67, 1.0),
        "pump_voltage": (0x6E, 100.0),
        "pump_current": (0x70, 1000.0),
        "pump_power": (0x72, 100.0),
        "pump_rpm": (0x74, 1.0),
    }
    assert set(by_name) == set(expected)
    for name, (off, scale) in expected.items():
        f = by_name[name]
        assert f.offset == off and f.width == 2 and f.endian == "be"
        assert f.scale == scale and f.bias == 0.0
    assert all(o["matched"] for o in proto.observations)


def test_d5next_generated_driver(result, tmp_path):
    proto, _ = result
    mod_path = tmp_path / "d5next_driver.py"
    mod_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("d5next_driver", mod_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["d5next_driver"] = mod
    spec.loader.exec_module(mod)

    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.ctrl_transfer.side_effect = lambda bm, req, val, idx, data: sent.append((bm, req, val, idx, bytes(data)))
    # Unseen status report where v12, v5 and pump_voltage roll over to new high bytes (0x05, 0x02, 0x05)
    unseen = make_status(35.42, 12.85, 5.15, 4120, 16.45, 12.80, 1.285, 1540)
    fake.read.return_value = unseen

    d = mod.Device(fake)
    d.set_pump(33)
    d.set_fan(67)
    assert sent[0] == (0x21, 0x09, 0x0303, 0, make_ctrl(33, 50))
    assert sent[1] == (0x21, 0x09, 0x0303, 0, make_ctrl(50, 67))

    out = d.read_status_report_1()
    assert out["liquid_temp"] == 35.42
    assert out["v12"] == 12.85
    assert out["v5"] == 5.15
    assert out["pump_rpm"] == 4120
    assert out["pump_power"] == 16.45
    assert out["pump_voltage"] == 12.8
    assert out["pump_current"] == 1.285
    assert out["fan_rpm"] == 1540


def test_aquacomputer_lookup():
    for pid in (0xF00E, 0xF00A, 0xF010, 0xF011, 0xF00D):
        hit = lookup(VID, pid)
        assert hit is not None and "Aquacomputer" in hit["product"]
