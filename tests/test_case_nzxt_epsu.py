"""Case study: NZXT E-series PSU (7793:5911 E500, 7793:5912 E650, 7793:2500 E850),
as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/nzxt_epsu.py
and https://github.com/liquidctl/liquidctl/blob/main/liquidctl/pmbus.py (GPL-3.0-or-later).
The packets below are written from what those files describe, not copied from them:
* 64-byte HID interrupt OUT (EP 0x01) / IN (EP 0x81) frames over a PIC16F1455 PMBus/HID bridge.
* Direct PMBus reads: [0xAD, 0x00, data_len + 1, 0x01, 0x60, cmd] -> [0xAA, data_len + 1, ...data, pec].
  - 0xFC MFR_SPECIFIC_FC (firmware version: minor, major ASCII)
  - 0x8E READ_TEMPERATURE_2 (PMBus LINEAR11)
  - 0x90 READ_FAN_SPEED_1 (PMBus LINEAR11)
* Per-rail PAGE_PLUS_READ (rails 0..4: +12V peripherals, +12V EPS/ATX12V, +12V motherboard/PCI-e,
  +5V combined, +3.3V combined):
  [0xAD, 0x00, data_len + 2, 0x04, 0x60, 0xD4, 0x02, page, cmd] -> [0xAA, data_len + 2, data_len, ...data, pec].
  - 0x20 VOUT_MODE (1 byte, 0x14 -> ULINEAR16 exponent -12)
  - 0x8B READ_VOUT (2 bytes, PMBus ULINEAR16 = raw / 4096)
  - 0x8C READ_IOUT (2 bytes, PMBus LINEAR11)
  - 0x96 READ_POUT (2 bytes, PMBus LINEAR11)
See docs/case-studies/nzxt-epsu.md.
"""
import importlib.util
import json
import math
import struct
import sys
from pathlib import Path

from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter

VID, PID = 0x7793, 0x5912  # NZXT E650
REPORT_LEN = 64
OUT_EP, IN_EP = 0x01, 0x81


def pad64(data: bytes) -> bytes:
    return data + bytes(REPORT_LEN - len(data))


def float_to_linear11(val: float) -> bytes:
    if val == 0:
        return b"\x00\x00"
    n = math.ceil(math.log(abs(val) / 1023, 2))
    y = round(val * (2 ** (-n)))
    if n < 0:
        n += 32
    if y < 0:
        y += 2048
    return ((n << 11) | y).to_bytes(2, "little")


def float_to_ulinear16(val: float, exp: int = -12) -> bytes:
    return round(val * (2 ** (-exp))).to_bytes(2, "little")


# (temp, fan_rpm, r0_12v_periph, r1_12v_eps, r2_12v_mb, r3_5v, r4_3v3)
SAMPLES = [
    (31.5, 0.0,    (12.05, 1.50, 18.00), (12.04, 4.25, 51.25),  (12.06, 2.00, 24.00),  (5.02, 2.50, 12.50), (3.31, 1.25, 4.125)),
    (34.0, 620.0,  (12.02, 3.00, 36.00), (12.01, 10.50, 126.00),(12.03, 5.50, 66.25),  (5.00, 3.25, 16.25), (3.30, 1.75, 5.75)),
    (37.5, 840.0,  (11.98, 4.75, 57.00), (11.97, 18.00, 215.50),(11.99, 9.25, 111.00), (4.98, 4.00, 19.875),(3.29, 2.50, 8.25)),
    (41.0, 1120.0, (11.94, 6.25, 74.50), (11.93, 26.50, 316.00),(11.95, 13.00, 155.25),(4.96, 5.25, 26.00), (3.27, 3.00, 9.75)),
    (44.5, 1380.0, (11.91, 8.00, 95.25), (11.90, 32.00, 381.00),(11.92, 16.50, 196.75),(4.95, 6.00, 29.75), (3.26, 3.50, 11.375)),
]

RAIL_NAMES = ("r12p", "r12e", "r12m", "r5", "r33")


def build_capture(path: Path) -> Path:
    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, VID, PID, 0x0100, 1, 2, 3, 1)
    w = UsbmonWriter()
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", desc)
    marks = []
    t = 1.0

    def xact(out_data: bytes, in_data: bytes) -> None:
        nonlocal t
        w.out(t, OUT_EP, pad64(out_data), 1)
        t += 0.004
        w.in_(t, IN_EP, pad64(in_data), 1)
        t += 0.01

    def read_direct(cmd: int, payload: bytes) -> None:
        xact(bytes([0xAD, 0x00, len(payload) + 1, 0x01, 0x60, cmd]),
             bytes([0xAA, len(payload) + 1]) + payload + b"\x00")

    def page_read(page: int, cmd: int, payload: bytes) -> None:
        xact(bytes([0xAD, 0x00, len(payload) + 2, 0x04, 0x60, 0xD4, 0x02, page, cmd]),
             bytes([0xAA, len(payload) + 2, len(payload)]) + payload + b"\x00")

    for temp, fan, *rails in SAMPLES:
        read_direct(0xFC, bytes([16, ord("A")]))  # firmware A016
        marks.append({"start": t, "label": f"seen temp {temp}"})
        read_direct(0x8E, float_to_linear11(temp))
        marks.append({"start": t, "label": f"seen fan_rpm {fan}"})
        read_direct(0x90, float_to_linear11(fan))
        for page, (prefix, (volts, amps, watts)) in enumerate(zip(RAIL_NAMES, rails)):
            page_read(page, 0x20, b"\x14")  # VOUT_MODE exponent -12
            marks.append({"start": t, "label": f"seen {prefix}_volts {volts}"})
            page_read(page, 0x8B, float_to_ulinear16(volts, -12))
            marks.append({"start": t, "label": f"seen {prefix}_amps {amps}"})
            page_read(page, 0x8C, float_to_linear11(amps))
            marks.append({"start": t, "label": f"seen {prefix}_watts {watts}"})
            page_read(page, 0x96, float_to_linear11(watts))
        t += 1.5

    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def test_nzxt_epsu_case_study(tmp_path):
    cap = build_capture(tmp_path / "nzxt_e650.pcap")
    proto = analyze(cap)

    hit = lookup(VID, PID)
    assert hit and "NZXT E650" in hit["product"]

    # 3 direct polls (fw, temp, fan) + 5 rails * 4 page_plus_read polls = 23 polls
    assert len(proto.responses) == 23

    by_name = {f.name: (r, f) for r in proto.responses for f in r.fields if f.name}
    expected_names = {"temp", "fan_rpm"} | {
        f"{prefix}_{metric}" for prefix in RAIL_NAMES for metric in ("volts", "amps", "watts")
    }
    assert set(by_name) == expected_names

    # Direct PMBus LINEAR11 polls
    for name in ("temp", "fan_rpm"):
        _, f = by_name[name]
        assert (f.offset, f.width, f.endian, f.linear11) == (2, 2, "le", True)

    # Per-rail PAGE_PLUS_READ polls: ULINEAR16 voltages (scale 4096) + LINEAR11 current/power
    for prefix in RAIL_NAMES:
        _, fv = by_name[f"{prefix}_volts"]
        assert (fv.offset, fv.width, fv.endian, fv.scale, fv.bias, fv.linear11) == (3, 2, "le", 4096.0, 0.0, False)
        for metric in ("amps", "watts"):
            _, fm = by_name[f"{prefix}_{metric}"]
            assert (fm.offset, fm.width, fm.endian, fm.linear11) == (3, 2, "le", True)

    # Report and scaffolded driver end-to-end
    md = render(proto)
    assert "7793:5912" in md
    assert "PMBus LINEAR11" in md
    assert "r33_volts" in md

    drv_path = tmp_path / "nzxt_e650_driver.py"
    drv_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("drv_nzxt_e650", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["drv_nzxt_e650"] = mod
    spec.loader.exec_module(mod)

    # Check decoding on a sample +3.3V ULINEAR16 reply and a LINEAR11 temp reply
    rep_33 = pad64(bytes([0xAA, 0x04, 0x02]) + float_to_ulinear16(3.29, -12) + b"\x00")
    r33_resp = by_name["r33_volts"][0]
    r33_idx = proto.responses.index(r33_resp) + 1
    parsed_33 = mod.parse(getattr(mod, f"POLL_{r33_idx}_REPLY"), rep_33)
    assert abs(parsed_33["r33_volts"] - 3.29) < 0.001

    rep_t = pad64(bytes([0xAA, 0x03]) + float_to_linear11(37.5) + b"\x00")
    t_resp = by_name["temp"][0]
    t_idx = proto.responses.index(t_resp) + 1
    parsed_t = mod.parse(getattr(mod, f"POLL_{t_idx}_REPLY"), rep_t)
    assert abs(parsed_t["temp"] - 37.5) < 0.01
