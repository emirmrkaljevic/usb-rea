"""Case study: Corsair HX1200i HID PSU (1b1c:1c08), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/corsair_hid_psu.py
and https://github.com/liquidctl/liquidctl/blob/main/liquidctl/pmbus.py (GPL-3.0-or-later).
The packets below are written from what those files describe, not copied from them:
* 64-byte HID interrupt OUT (EP 0x01) / IN (EP 0x81) exchanges, zero-padded.
* Opening handshake: 0xFE 0x03 -> reply echoing 0xFE 0x03 and the PSU model string.
* Status polls: [0x03, cmd, 0x00...] -> reply echoing [0x03, cmd, ...]:
  - 0x88 READ_VIN, 0x8D READ_TEMPERATURE_1 (VRM), 0x8E READ_TEMPERATURE_2 (case),
    0x90 READ_FAN_SPEED_1, 0xEE MFR_SPECIFIC_EE (output power): PMBus LINEAR11 at bytes 2..3.
  - 0xD1 MFR_SPECIFIC_D1 (total uptime in seconds): u32le at bytes 2..5.
  - 0xF0 MFR_SPECIFIC_F0 (fan control mode): 0x00 hardware, 0x01 software.
  - 0xD8 MFR_SPECIFIC_D8 (+12V OCP mode): 0x01 single_rail, 0x02 multi_rail.
* Commands: [0x02, cmd, val, 0x00...] -> echoed reply:
  - Fixed fan speed: two packets, [0x02, 0xF0, 0x01] (software mode) + [0x02, 0x3B, duty] (30..100).
  - Hardware fan mode: [0x02, 0xF0, 0x00].
  - +12V OCP mode: [0x02, 0xD8, 0x01] (single-rail) / [0x02, 0xD8, 0x02] (multi-rail).
See docs/case-studies/corsair-hid-psu.md.
"""
import importlib.util
import json
import math
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter

VID, PID = 0x1B1C, 0x1C08
REPORT_LEN = 64
OUT_EP, IN_EP = 0x01, 0x81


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


def pad64(data: bytes) -> bytes:
    return data + bytes(REPORT_LEN - len(data))


# (vin, total_uptime, vrm_temp, case_temp, fan_rpm, output_power, fan_mode, ocp_mode)
SAMPLES = [
    (228.5, 4823000, 31.25, 28.50,  840, 145.0, 0, 2),
    (229.5, 4823007, 33.75, 29.00,  960, 210.5, 1, 2),
    (230.0, 4823018, 36.50, 30.25, 1120, 340.0, 1, 1),
    (231.0, 4823025, 41.00, 32.00, 1440, 520.0, 0, 1),
    (232.0, 4823039, 44.25, 33.50, 1680, 680.5, 1, 2),
]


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
        t += 0.02

    # Opening handshake
    xact(bytes([0xFE, 0x03]), bytes([0xFE, 0x03]) + b"HX1200i")
    t += 0.5

    # Status polls (5 cycles) with 'seen' markers
    for vin, up, vrm, case_t, rpm, pout, fmode, ocp in SAMPLES:
        marks.append({"start": t, "label": f"seen vin {vin}"})
        xact(bytes([0x03, 0x88]), bytes([0x03, 0x88]) + float_to_linear11(vin))
        marks.append({"start": t, "label": f"seen total_uptime {up}"})
        xact(bytes([0x03, 0xD1]), bytes([0x03, 0xD1]) + up.to_bytes(4, "little"))
        marks.append({"start": t, "label": f"seen vrm_temp {vrm}"})
        xact(bytes([0x03, 0x8D]), bytes([0x03, 0x8D]) + float_to_linear11(vrm))
        marks.append({"start": t, "label": f"seen case_temp {case_t}"})
        xact(bytes([0x03, 0x8E]), bytes([0x03, 0x8E]) + float_to_linear11(case_t))
        marks.append({"start": t, "label": f"seen fan_rpm {rpm}"})
        xact(bytes([0x03, 0x90]), bytes([0x03, 0x90]) + float_to_linear11(rpm))
        marks.append({"start": t, "label": f"seen output_power {pout}"})
        xact(bytes([0x03, 0xEE]), bytes([0x03, 0xEE]) + float_to_linear11(pout))
        marks.append({"start": t, "label": f"seen fan_mode {'software' if fmode else 'hardware'}"})
        xact(bytes([0x03, 0xF0]), bytes([0x03, 0xF0, fmode]))
        marks.append({"start": t, "label": f"seen ocp_mode {'single_rail' if ocp == 1 else 'multi_rail'}"})
        xact(bytes([0x03, 0xD8]), bytes([0x03, 0xD8, ocp]))
        t += 1.5

    # Commands: set fixed fan duty (software mode + FAN_COMMAND_1 duty)
    for duty in (30, 50, 75, 100):
        marks.append({"start": t, "label": f"fan {duty}"})
        xact(bytes([0x02, 0xF0, 0x01]), bytes([0x02, 0xF0, 0x01]))
        xact(bytes([0x02, 0x3B, duty]), bytes([0x02, 0x3B, duty]))
        t += 0.5

    marks.append({"start": t, "label": "fan_hardware"})
    xact(bytes([0x02, 0xF0, 0x00]), bytes([0x02, 0xF0, 0x00]))
    t += 0.5

    for label, val in (("ocp_single", 1), ("ocp_multi", 2)):
        marks.append({"start": t, "label": label})
        xact(bytes([0x02, 0xD8, val]), bytes([0x02, 0xD8, val]))
        t += 0.5

    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def test_corsair_hid_psu_case_study(tmp_path):
    cap = build_capture(tmp_path / "hx1200i.pcap")
    proto = analyze(cap)

    # Known device lookup
    hit = lookup(VID, PID)
    assert hit is not None and "HX1200i" in hit["product"]
    assert any("corsair-hid-psu.md" in p["url"] for p in hit["projects"])

    # Opening handshake (0xFE 0x03)
    assert len(proto.handshake) == 1
    assert proto.handshake[0]["request"].startswith("fe 03 00")

    # Commands: fan (2 packets: 02 f0 01 + 02 3b <duty>), fan_hardware, ocp_single, ocp_multi
    cmds = {c.name: c for c in proto.commands}
    assert {"fan", "fan_hardware", "ocp_single", "ocp_multi"} <= set(cmds)
    fan_cmd = cmds["fan"]
    assert len(fan_cmd.steps) == 1
    duty_fields = [f for f in fan_cmd.steps[0].fields if f.kind == "value"]
    assert len(duty_fields) == 1 and duty_fields[0].offset == 2
    assert duty_fields[0].scale == 1.0 and duty_fields[0].bias == 0.0

    # Background polls: all 8 readings named accurately
    by_name = {f.name: (r, f) for r in proto.responses if r.source == "background" for f in r.fields if f.name}
    for lin_name in ("vin", "vrm_temp", "case_temp", "fan_rpm", "output_power"):
        assert lin_name in by_name, f"missing {lin_name}"
        assert by_name[lin_name][1].offset == 2
        assert by_name[lin_name][1].linear11 is True

    assert "total_uptime" in by_name
    up_f = by_name["total_uptime"][1]
    assert up_f.offset == 2 and up_f.width == 4 and up_f.endian == "le"
    assert up_f.scale == 1.0 and up_f.bias == 0.0

    assert by_name["fan_mode"][1].table == {0: "hardware", 1: "software"}
    assert by_name["ocp_mode"][1].table == {1: "single_rail", 2: "multi_rail"}

    # Report renders LINEAR11 description
    report_md = render(proto)
    assert "PMBus LINEAR11" in report_md
    assert "total_uptime" in report_md

    # Generated driver decodes unseen values across different LINEAR11 exponent bands + unseen uptime + fan duty
    drv_path = tmp_path / "hx1200i_driver.py"
    drv_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("hx1200i_driver", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hx1200i_driver"] = mod
    spec.loader.exec_module(mod)

    sent = []
    unseen_replies = {
        (0xFE, 0x03): pad64(bytes([0xFE, 0x03]) + b"HX1200i"),
        (0x03, 0x88): pad64(bytes([0x03, 0x88]) + float_to_linear11(115.0)),   # 115V band (unseen hi byte)
        (0x03, 0xD1): pad64(bytes([0x03, 0xD1]) + (9_500_000).to_bytes(4, "little")),
        (0x03, 0x8D): pad64(bytes([0x03, 0x8D]) + float_to_linear11(55.5)),
        (0x03, 0x8E): pad64(bytes([0x03, 0x8E]) + float_to_linear11(42.25)),
        (0x03, 0x90): pad64(bytes([0x03, 0x90]) + float_to_linear11(2200)),    # exp=2 (unseen)
        (0x03, 0xEE): pad64(bytes([0x03, 0xEE]) + float_to_linear11(950.0)),
        (0x03, 0xF0): pad64(bytes([0x03, 0xF0, 1])),
        (0x03, 0xD8): pad64(bytes([0x03, 0xD8, 1])),
    }
    last_key = [None]

    def fake_write(ep, data, *args, **kwargs):
        b = bytes(data)
        sent.append((ep, b))
        last_key[0] = (b[0], b[1])
        return len(b)

    def fake_read(ep, size, *args, **kwargs):
        key = last_key[0]
        if key in unseen_replies:
            return unseen_replies[key]
        return sent[-1][1]

    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = fake_write
    fake.read.side_effect = fake_read

    dev = mod.Device(fake)
    assert len(sent) == 1 and sent[0][1][:2] == bytes([0xFE, 0x03])
    sent.clear()
    dev.set_fan(62)
    assert len(sent) == 2
    assert sent[0][1][:3] == bytes([0x02, 0xF0, 0x01])
    assert sent[1][1][:3] == bytes([0x02, 0x3B, 62])

    # Run every poll method on the generated driver and check decoded values
    readings = {}
    for name in dir(dev):
        if name.startswith("query_poll_"):
            res = getattr(dev, name)()
            readings.update({k: v for k, v in res.items() if k not in ("ok", "raw")})

    assert abs(readings["vin"] - 115.0) <= 0.25
    assert readings["total_uptime"] == 9_500_000
    assert abs(readings["vrm_temp"] - 55.5) <= 0.1
    assert abs(readings["case_temp"] - 42.25) <= 0.1
    assert abs(readings["fan_rpm"] - 2200.0) <= 4.0
    assert abs(readings["output_power"] - 950.0) <= 1.0
    assert readings["fan_mode"] == "software"
    assert readings["ocp_mode"] == "single_rail"
