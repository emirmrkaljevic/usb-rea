"""Case study: Aquacomputer Octo (0c70:f011), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/aquacomputer.py
(GPL-3.0-or-later). The packets below are written from what that file describes, not copied from it:
* Unsolicited 327-byte (0x147) HID interrupt IN status reports sent every second on EP 0x81,
  with big-endian u16 readings:
  - temperature sensors 1-4 at 0x3D, 0x3F, 0x41, 0x43 (* 0.01 C)
  - fan sensor groups at 0x7D, 0x8A, 0x97, 0xA4, 0xB1, 0xBE, 0xCB, 0xD8: +0x02 voltage (* 0.01 V), +0x04 current
    (* 0.001 A), +0x06 power (* 0.01 W), +0x08 speed (rpm)
* Fixed fan speed via 1631-byte (0x65F) HID Feature GET_REPORT / SET_REPORT 0x03 (wValue=0x0303):
  - fan control blocks at 0x5A, 0xAF, 0x104, 0x159, 0x1AE, 0x203, 0x258, 0x2AD: mode byte 0 (direct percent) and
    duty * 100 as u16be in the next two bytes
  - trailing CRC-16/USB (u16be in the last two bytes) over bytes 1..1628.
See docs/case-studies/aquacomputer-octo.md.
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

VID, PID = 0x0C70, 0xF011
STATUS_LEN = 0x147  # 327 bytes
CTRL_LEN = 0x65F    # 1631 bytes
IN_EP = 0x81
TEMPS = (0x3D, 0x3F, 0x41, 0x43)
FANS = (0x7D, 0x8A, 0x97, 0xA4, 0xB1, 0xBE, 0xCB, 0xD8)
FAN_CTRL = (0x5A, 0xAF, 0x104, 0x159, 0x1AE, 0x203, 0x258, 0x2AD)


def be16(buf, off, value):
    buf[off:off + 2] = int(value).to_bytes(2, "big")


def make_ctrl(duties):
    buf = bytearray(CTRL_LEN)
    buf[0] = 0x03
    for off, duty in zip(FAN_CTRL, duties):
        buf[off] = 0  # direct percent mode
        be16(buf, off + 1, duty * 100)
    be16(buf, CTRL_LEN - 2, compute("crc16_usb", buf[1:CTRL_LEN - 2]))
    return bytes(buf)


def make_status(temps, fans):
    """fans: eight (rpm, voltage, current) tuples; power is voltage * current."""
    buf = bytearray(STATUS_LEN)
    buf[0] = 0x01
    be16(buf, 0x03, 11111)
    be16(buf, 0x05, 22222)
    be16(buf, 0x0D, 1024)
    for off, t in zip(TEMPS, temps):
        be16(buf, off, round(t * 100))
    for off, (rpm, volt, cur) in zip(FANS, fans):
        be16(buf, off + 0x02, round(volt * 100))
        be16(buf, off + 0x04, round(cur * 1000))
        be16(buf, off + 0x06, round(volt * cur * 100))
        be16(buf, off + 0x08, rpm)
    return bytes(buf)


# (temps, fans) with every sensor moving on its own
READINGS = [
    ((24.50, 31.20, 27.80, 35.10), ((620, 5.10, 0.280), (1450, 11.80, 0.410), (980, 7.40, 0.330), (1810, 9.20, 0.520), (1100, 8.60, 0.360), (760, 6.00, 0.295), (1600, 10.30, 0.540), (880, 6.70, 0.345))),
    ((25.10, 30.80, 28.60, 34.70), ((1310, 9.70, 0.470), (720, 5.60, 0.290), (1640, 10.90, 0.610), (540, 4.80, 0.265), (1870, 11.70, 0.660), (1230, 8.20, 0.430), (670, 5.30, 0.280), (1490, 9.90, 0.510))),
    ((26.40, 32.00, 27.10, 36.20), ((890, 6.80, 0.350), (1730, 11.20, 0.580), (610, 4.90, 0.270), (1220, 8.10, 0.440), (950, 7.00, 0.325), (1700, 11.10, 0.600), (1340, 9.10, 0.470), (570, 5.10, 0.270))),
    ((23.90, 31.60, 29.30, 35.60), ((1760, 11.50, 0.640), (1010, 7.10, 0.360), (1380, 9.60, 0.490), (830, 6.20, 0.310), (1420, 9.40, 0.520), (640, 5.20, 0.275), (1950, 12.00, 0.700), (1070, 7.70, 0.390))),
    ((27.20, 30.40, 28.10, 34.20), ((540, 4.70, 0.270), (1260, 8.40, 0.450), (1890, 11.90, 0.670), (1050, 7.60, 0.380), (790, 6.30, 0.300), (1560, 10.50, 0.560), (920, 6.90, 0.335), (1730, 11.30, 0.620))),
    ((25.80, 32.50, 26.70, 36.80), ((1120, 8.00, 0.390), (590, 5.00, 0.275), (760, 6.10, 0.300), (1670, 10.40, 0.590), (2010, 12.10, 0.710), (1080, 7.80, 0.400), (1450, 9.80, 0.530), (700, 5.50, 0.290))),
    ((24.20, 31.00, 29.80, 35.30), ((1530, 10.60, 0.550), (1880, 12.00, 0.690), (1150, 8.30, 0.420), (690, 5.40, 0.285), (560, 4.90, 0.265), (1370, 9.20, 0.480), (810, 6.40, 0.310), (1280, 8.70, 0.450))),
    ((26.90, 30.10, 27.50, 34.90), ((740, 5.90, 0.320), (930, 6.90, 0.340), (1510, 10.10, 0.560), (1340, 9.00, 0.480), (1680, 10.80, 0.580), (900, 6.60, 0.330), (1190, 8.00, 0.410), (1930, 11.80, 0.680))),
    ((25.50, 31.90, 28.90, 36.00), ((1980, 12.10, 0.720), (1390, 9.30, 0.500), (870, 6.50, 0.315), (1560, 10.70, 0.570), (1030, 7.50, 0.375), (1810, 11.60, 0.640), (600, 5.00, 0.270), (1160, 8.50, 0.420))),
    ((24.80, 30.60, 26.90, 35.80), ((960, 7.20, 0.370), (810, 6.30, 0.305), (1720, 11.40, 0.630), (1110, 7.90, 0.400), (1300, 8.90, 0.460), (520, 4.60, 0.260), (1770, 11.50, 0.650), (990, 7.30, 0.350))),
]

# fan2..fan5, fan7 and fan8 never see duty 0, and every duty is a multiple of 5
DUTIES = {
    1: (0, 25, 50, 75, 100),
    2: (10, 30, 60, 90),
    3: (20, 45, 70, 100),
    4: (5, 35, 65, 95),
    5: (15, 40, 55, 85),
    6: (0, 30, 50, 80),
    7: (10, 45, 65, 90),
    8: (20, 35, 60, 100),
}


def capture(path: Path) -> Path:
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    marks = []

    for idx, (temps, fans) in enumerate(READINGS):
        t += 1.0
        w.in_(t, IN_EP, make_status(temps, fans), xtype=1)
        if idx < 8:
            seen = [(f"sensor{k + 1}_temp", f"{v:.2f}") for k, v in enumerate(temps)]
            for k, (rpm, volt, cur) in enumerate(fans):
                seen += [(f"fan{k + 1}_rpm", str(rpm)), (f"fan{k + 1}_voltage", f"{volt:.2f}"),
                         (f"fan{k + 1}_current", f"{cur:.3f}"), (f"fan{k + 1}_power", f"{volt * cur:.2f}")]
            marks += [{"label": f"seen {name} {val}", "start": t + 0.02, "end": t + 0.02} for name, val in seen]

    set_setup = bytes([0x21, 0x09, 0x03, 0x03, 0x00, 0x00]) + struct.pack("<H", CTRL_LEN)
    get_setup = bytes([0xA1, 0x01, 0x03, 0x03, 0x00, 0x00]) + struct.pack("<H", CTRL_LEN)
    duties = [40] * 8
    for fan, seq in DUTIES.items():
        for duty in seq:
            t += 1.0
            marks.append({"label": f"fan{fan} {duty}", "start": t, "end": t + 0.5})
            w.control_in(t + 0.05, get_setup, make_ctrl(duties))
            duties[fan - 1] = duty
            w.control_out(t + 0.30, set_setup, make_ctrl(duties))

    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def duties_while(fan):
    """Duties of the other fans while `fan` was changed: earlier fans at their last captured duty."""
    return [DUTIES[k][-1] if k < fan else 40 for k in range(1, 9)]


def expected_ctrl(fan, duty):
    duties = duties_while(fan)
    duties[fan - 1] = duty
    return make_ctrl(duties)


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    cap = capture(tmp_path_factory.mktemp("octo") / "octo.pcap")
    proto = analyze(cap)
    return proto, render(proto)


def test_octo_fan_duties_u16be_centipercent(result):
    proto, md = result
    assert (proto.vid, proto.pid) == (VID, PID)
    cmds = {c.name: c for c in proto.commands}
    assert {f"fan{k}" for k in DUTIES} <= cmds.keys()
    for fan, off in enumerate(FAN_CTRL, start=1):
        c = cmds[f"fan{fan}"]
        assert c.length == CTRL_LEN
        fields = {f.offset: f for f in c.fields if f.kind != "const"}
        f = fields[off + 1]
        assert (f.kind, f.width, f.endian, f.scale, f.bias) == ("value", 2, "be", 100.0, 0.0)
        crc = fields[CTRL_LEN - 2]
        assert (crc.kind, crc.algo, crc.width, crc.endian, crc.covers) == ("checksum", "crc16_usb", 2, "be",
                                                                          (1, CTRL_LEN - 2))
        assert c.encode(45) == expected_ctrl(fan, 45)
    assert "crc16_usb" in md


def test_octo_status_report_sensors(result):
    proto, _ = result
    reports = [r for r in proto.responses if r.source == "report"]
    assert len(reports) == 1
    r = reports[0]
    assert r.length == STATUS_LEN and r.answered == len(READINGS) and r.period_ms == 1000.0
    expected = {f"sensor{k + 1}_temp": (off, 100.0) for k, off in enumerate(TEMPS)}
    for k, off in enumerate(FANS):
        expected[f"fan{k + 1}_voltage"] = (off + 0x02, 100.0)
        expected[f"fan{k + 1}_current"] = (off + 0x04, 1000.0)
        expected[f"fan{k + 1}_power"] = (off + 0x06, 100.0)
        expected[f"fan{k + 1}_rpm"] = (off + 0x08, 1.0)
    by_name = {f.name: f for f in r.fields if f.name}
    assert set(by_name) == set(expected)
    for name, (off, scale) in expected.items():
        f = by_name[name]
        assert (f.offset, f.width, f.endian, f.scale, f.bias) == (off, 2, "be", scale, 0.0)
    assert all(o["matched"] for o in proto.observations)


def test_octo_generated_driver(result, tmp_path):
    proto, _ = result
    mod_path = tmp_path / "octo_driver.py"
    mod_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("octo_driver", mod_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["octo_driver"] = mod
    spec.loader.exec_module(mod)

    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.ctrl_transfer.side_effect = lambda bm, req, val, idx, data: sent.append((bm, req, val, idx, bytes(data)))
    unseen = make_status((33.33, 28.75, 40.10, 22.05),
                         ((2050, 11.95, 0.705), (480, 4.65, 0.260), (1275, 8.85, 0.455), (915, 6.45, 0.335),
                          (1500, 9.55, 0.515), (660, 5.35, 0.285), (1840, 11.65, 0.655), (1090, 7.85, 0.395)))
    fake.read.return_value = unseen

    d = mod.Device(fake)
    for fan, duty in ((2, 45), (3, 15), (4, 80), (1, 55), (5, 70), (7, 25), (8, 90), (6, 60)):
        getattr(d, f"set_fan{fan}")(duty)
        assert sent[-1] == (0x21, 0x09, 0x0303, 0, expected_ctrl(fan, duty))

    out = d.read_status_report_1()
    assert out["sensor1_temp"] == 33.33 and out["sensor3_temp"] == 40.10
    assert out["fan5_rpm"] == 1500 and out["fan8_voltage"] == 7.85 and out["fan7_current"] == 0.655
    assert out["fan1_rpm"] == 2050 and out["fan1_voltage"] == 11.95 and out["fan1_current"] == 0.705
    assert abs(out["fan2_power"] - 4.65 * 0.260) < 0.006
    assert abs(out["fan6_power"] - 5.35 * 0.285) < 0.006


def test_octo_lookup():
    hit = lookup(VID, PID)
    assert hit is not None and "Octo" in hit["product"]
    assert any("aquacomputer-octo" in p.get("url", "") for p in hit["projects"])
