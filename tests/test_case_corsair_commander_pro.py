"""Case study: Corsair Commander Pro (1b1c:0c10), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/commander_pro.py
(GPL-3.0-or-later). The packets below are written from what that file describes, not copied from it:
* 64-byte HID interrupt OUT (EP 0x01) / 16-byte HID interrupt IN (EP 0x81) exchanges, zero-padded.
* Opening initialization handshake:
  - 0x02 GET_FIRMWARE -> [0x00, maj, min, patch, ...]
  - 0x06 GET_BOOTLOADER -> [0x00, maj, min, ...]
  - 0x10 GET_TEMP_CONFIG -> [0x00, t1, t2, t3, t4, ...]
  - 0x20 GET_FAN_MODES -> [0x00, f1..f6, ...]
* Status polls:
  - 0x11 <probe_idx> -> [0x00, temp_hi, temp_lo, ...] (u16be / 100 in C)
  - 0x21 <fan_idx>   -> [0x00, rpm_hi, rpm_lo, ...] (u16be RPM)
  - 0x12 <rail_idx>  -> [0x00, mv_hi, mv_lo, ...] (u16be / 1000 in V: +12V, +5V, +3.3V)
* Commands (each answered by a 16-byte 0x00 ACK):
  - Fixed fan duty: [0x23, fan_idx, duty] (0..100%)
  - Fan control mode: [0x28, 0x02, fan_idx, mode] (0x00 off, 0x01 DC, 0x02 PWM)
  - Fixed LED color (5-packet transaction):
      1) [0x37, ch] (reset LED channel)
      2) [0x34, ch] (begin LED effect)
      3) [0x38, ch, 0x01] (hardware channel state)
      4) [0x35, ch, start_led, num_leds, 0x04, 0x01, 0x01, 0x00, 0xFF, r, g, b] (LED effect)
      5) [0x33, 0xFF] (commit)
  - LED off (4-packet transaction, no 0x35 effect packet):
      1) [0x37, 0x00], 2) [0x34, 0x00], 3) [0x38, 0x00, 0x01], 4) [0x33, 0xFF].
See docs/case-studies/corsair-commander-pro.md.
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

VID, PID = 0x1B1C, 0x0C10
OUT_EP, IN_EP = 0x01, 0x81


def pad64(data: bytes) -> bytes:
    return data + bytes(64 - len(data))


def pad16(data: bytes) -> bytes:
    return data + bytes(16 - len(data))


# (temp1_c, temp2_c, fan1_rpm, fan2_rpm, rail_12v, rail_5v, rail_3v3)
SAMPLES = [
    (28.45, 31.10, 1120,  840, 12.042, 5.018, 3.312),
    (28.90, 31.65, 1185,  910, 12.035, 5.012, 3.308),
    (29.35, 32.20, 1260,  990, 12.021, 5.005, 3.301),
    (30.10, 33.05, 1340, 1080, 12.010, 4.998, 3.296),
    (30.85, 33.90, 1450, 1190, 11.995, 4.991, 3.289),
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

    def xact(out_data: bytes, in_data: bytes = b"\x00") -> None:
        nonlocal t
        w.out(t, OUT_EP, pad64(out_data), 1)
        t += 0.003
        w.in_(t, IN_EP, pad16(in_data), 1)
        t += 0.015

    # Opening initialization handshake
    xact(bytes([0x02]), bytes([0x00, 0x00, 0x09, 0xD4]))
    xact(bytes([0x06]), bytes([0x00, 0x00, 0x04]))
    xact(bytes([0x10]), bytes([0x00, 0x01, 0x01, 0x00, 0x00]))
    xact(bytes([0x20]), bytes([0x00, 0x02, 0x02, 0x01, 0x00, 0x00, 0x00]))
    t += 0.5

    # 5 status poll cycles with 'seen' markers
    for t1, t2, r1, r2, v12, v5, v33 in SAMPLES:
        mark(f"seen temp1 {t1}")
        xact(bytes([0x11, 0x00]), b"\x00" + round(t1 * 100).to_bytes(2, "big"))
        mark(f"seen temp2 {t2}")
        xact(bytes([0x11, 0x01]), b"\x00" + round(t2 * 100).to_bytes(2, "big"))
        mark(f"seen fan1_rpm {r1}")
        xact(bytes([0x21, 0x00]), b"\x00" + r1.to_bytes(2, "big"))
        mark(f"seen fan2_rpm {r2}")
        xact(bytes([0x21, 0x01]), b"\x00" + r2.to_bytes(2, "big"))
        mark(f"seen rail_12v {v12}")
        xact(bytes([0x12, 0x00]), b"\x00" + round(v12 * 1000).to_bytes(2, "big"))
        mark(f"seen rail_5v {v5}")
        xact(bytes([0x12, 0x01]), b"\x00" + round(v5 * 1000).to_bytes(2, "big"))
        mark(f"seen rail_3v3 {v33}")
        xact(bytes([0x12, 0x02]), b"\x00" + round(v33 * 1000).to_bytes(2, "big"))
        t += 1.5

    # Fixed fan duty across channels 1 and 2
    for ch, duty in ((0, 25), (0, 50), (0, 75), (0, 100), (1, 30), (1, 60), (1, 90)):
        mark(f"fan {ch + 1} {duty}")
        xact(bytes([0x23, ch, duty]))
        t += 0.4

    # Fan control modes on channel 1
    for label, mode_val in (("fan1_dc", 1), ("fan1_pwm", 2), ("fan1_off", 0)):
        mark(label)
        xact(bytes([0x28, 0x02, 0x00, mode_val]))
        t += 0.4

    # 5-packet LED color transactions across LED channels 1 and 2
    for ch, r, g, b in (
        (0, 255, 0, 0),
        (0, 0, 255, 0),
        (0, 0, 0, 255),
        (0, 128, 64, 32),
        (1, 200, 100, 50),
    ):
        mark(f"led_color {ch + 1} {r} {g} {b}")
        xact(bytes([0x37, ch]))
        xact(bytes([0x34, ch]))
        xact(bytes([0x38, ch, 0x01]))
        xact(bytes([0x35, ch, 0x00, 0x1E, 0x04, 0x01, 0x01, 0x00, 0xFF, r, g, b]))
        xact(bytes([0x33, 0xFF]))
        t += 0.5

    # Single-sample 4-packet LED off transaction (no 0x35 effect packet)
    mark("led1_off")
    xact(bytes([0x37, 0x00]))
    xact(bytes([0x34, 0x00]))
    xact(bytes([0x38, 0x00, 0x01]))
    xact(bytes([0x33, 0xFF]))
    t += 0.5

    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def test_corsair_commander_pro_case_study(tmp_path):
    cap = build_capture(tmp_path / "commander_pro.pcap")
    proto = analyze(cap)

    # Known device lookup links back to this case study
    hit = lookup(VID, PID)
    assert hit is not None and "Commander Pro" in hit["product"]
    assert any("corsair-commander-pro.md" in p["url"] for p in hit["projects"])

    # 4-step opening handshake
    assert [h["request"][:2] for h in proto.handshake] == ["02", "06", "10", "20"]

    # Commands recovered
    cmds = {c.name: c for c in proto.commands}
    assert {"fan", "fan1_dc", "fan1_pwm", "fan1_off", "led_color", "led1_off"} <= set(cmds)

    # Fan duty: 2 arguments (channel - 1, duty)
    assert cmds["fan"].encode_all(2, 65) == [pad64(bytes([0x23, 0x01, 65]))]

    # 5-packet LED color transaction encodes unseen channel + RGB
    assert cmds["led_color"].steps and len(cmds["led_color"].steps) == 4
    expected_led = [
        pad64(bytes([0x37, 0x01])),
        pad64(bytes([0x34, 0x01])),
        pad64(bytes([0x38, 0x01, 0x01])),
        pad64(bytes([0x35, 0x01, 0x00, 0x1E, 0x04, 0x01, 0x01, 0x00, 0xFF, 10, 20, 30])),
        pad64(bytes([0x33, 0xFF])),
    ]
    assert cmds["led_color"].encode_all(2, 10, 20, 30) == expected_led

    # Single-sample 4-packet LED off transaction keeps all 4 packets
    assert len(cmds["led1_off"].steps) == 3
    expected_off = [
        pad64(bytes([0x37, 0x00])),
        pad64(bytes([0x34, 0x00])),
        pad64(bytes([0x38, 0x00, 0x01])),
        pad64(bytes([0x33, 0xFF])),
    ]
    assert cmds["led1_off"].encode_all() == expected_off

    # All 7 background sensor polls decoded as exact zero-bias u16be at offset 1
    by_name = {f.name: f for r in proto.responses if r.source == "background" for f in r.fields if f.name}
    expected_scales = {
        "temp1": 100.0,
        "temp2": 100.0,
        "fan1_rpm": 1.0,
        "fan2_rpm": 1.0,
        "rail_12v": 1000.0,
        "rail_5v": 1000.0,
        "rail_3v3": 1000.0,
    }
    assert set(expected_scales) <= set(by_name)
    for name, scale in expected_scales.items():
        f = by_name[name]
        assert (f.offset, f.width, f.endian, f.scale, f.bias) == (1, 2, "be", scale, 0.0)

    # Report mentions handshake, multi-packet LED commands, and all 7 sensors
    md = render(proto, str(cap))
    for needle in ("multi-packet transaction: 5 packets", "multi-packet transaction: 4 packets", *expected_scales):
        assert needle in md

    # Scaffolded driver runs against a mock USB device on unseen values
    drv_path = tmp_path / "commander_pro_drv.py"
    drv_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("commander_pro_drv", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["commander_pro_drv"] = mod
    spec.loader.exec_module(mod)

    sent = []
    unseen_replies = {
        bytes([0x02, 0x00]): pad16(bytes([0x00, 0x00, 0x09, 0xD4])),
        bytes([0x06, 0x00]): pad16(bytes([0x00, 0x00, 0x04])),
        bytes([0x10, 0x00]): pad16(bytes([0x00, 0x01, 0x01, 0x00, 0x00])),
        bytes([0x20, 0x00]): pad16(bytes([0x00, 0x02, 0x02, 0x01, 0x00, 0x00, 0x00])),
        bytes([0x11, 0x00]): pad16(b"\x00" + (3725).to_bytes(2, "big")),
        bytes([0x11, 0x01]): pad16(b"\x00" + (4150).to_bytes(2, "big")),
        bytes([0x21, 0x00]): pad16(b"\x00" + (1850).to_bytes(2, "big")),
        bytes([0x21, 0x01]): pad16(b"\x00" + (1420).to_bytes(2, "big")),
        bytes([0x12, 0x00]): pad16(b"\x00" + (11880).to_bytes(2, "big")),
        bytes([0x12, 0x01]): pad16(b"\x00" + (4950).to_bytes(2, "big")),
        bytes([0x12, 0x02]): pad16(b"\x00" + (3270).to_bytes(2, "big")),
    }
    last_out = [b""]

    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data, *a, **kw: (sent.append(bytes(data)), last_out.__setitem__(0, bytes(data)), len(data))[2]
    fake.read.side_effect = lambda ep, length, *a, **kw: unseen_replies.get(last_out[0][:2], pad16(b"\x00"))

    dev = mod.Device(fake)
    assert len(sent) == 4
    assert [p[:1] for p in sent] == [b'\x02', b'\x06', b'\x10', b'\x20']

    sent.clear()
    dev.set_fan(2, 65)
    assert sent == [pad64(bytes([0x23, 0x01, 65]))]

    sent.clear()
    dev.set_led_color(2, 10, 20, 30)
    assert sent == expected_led

    sent.clear()
    dev.set_led1_off()
    assert sent == expected_off

    readings = {}
    for attr in dir(dev):
        if attr.startswith("query_poll_"):
            readings.update(getattr(dev, attr)())
    assert readings["temp1"] == 37.25
    assert readings["temp2"] == 41.5
    assert readings["fan1_rpm"] == 1850
    assert readings["fan2_rpm"] == 1420
    assert readings["rail_12v"] == 11.88
    assert readings["rail_5v"] == 4.95
    assert readings["rail_3v3"] == 3.27
