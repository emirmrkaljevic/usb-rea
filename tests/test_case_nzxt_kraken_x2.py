"""Case study: NZXT Kraken X42/X52/X62/X72 (1e71:170e), from liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/kraken2.py
(GPL-3.0-or-later). The packets below are written from what Kraken2 describes, not copied
from it:
* Interrupt IN (EP 0x81, 64 bytes), unsolicited status reports every ~500 ms:
  - byte 0: 0x04
  - bytes 1-2: liquid_temp = byte 1 + byte 2 / 10
  - bytes 3-4: fan_rpm (u16be)
  - bytes 5-6: pump_rpm (u16be)
  - bytes 11-14: firmware version
* Interrupt OUT (EP 0x01, 65 bytes, zero-padded):
  - Fan instantaneous duty: [0x02, 0x4d, 0x00, 0x00, duty]
  - Pump instantaneous duty: [0x02, 0x4d, 0x40, 0x00, duty]
  - Lighting: [0x02, 0x4c, channel, mode, byte4] + logo(G, R, B) + ring(8x R, G, B)
    where channel is 0x00 (sync), 0x01 (logo), 0x02 (ring); byte4 = speed | (step << 5).
See docs/case-studies/nzxt-kraken-x2.md.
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

VID, PID = 0x1E71, 0x170E
OUT_EP, IN_EP = 0x01, 0x81

STATUS_SAMPLES = [
    (28, 4, 920, 2150),
    (29, 7, 1180, 2380),
    (31, 2, 1460, 2610),
    (32, 9, 1690, 2820),
    (30, 5, 1310, 2490),
    (29, 1, 1050, 2260),
]


def _pad65(prefix: list[int]) -> bytes:
    return bytes(prefix) + bytes(65 - len(prefix))


def _status_report(ti: int, tf: int, fan_rpm: int, pump_rpm: int) -> bytes:
    buf = bytearray(64)
    buf[0] = 0x04
    buf[1] = ti
    buf[2] = tf
    buf[3:5] = fan_rpm.to_bytes(2, "big")
    buf[5:7] = pump_rpm.to_bytes(2, "big")
    buf[0x0B] = 6
    buf[0x0E] = 2
    return bytes(buf)


def _color_payload(channel: int, mode: int, byte4: int, r: int, g: int, b: int) -> bytes:
    logo = [g, r, b]  # Kraken X2 logo LED is GRB
    ring = [r, g, b] * 8  # 8 ring LEDs are RGB
    return _pad65([0x02, 0x4C, channel, mode, byte4] + logo + ring)


def build_capture(path: Path) -> Path:
    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, VID, PID, 0x0100, 1, 2, 3, 1)
    w = UsbmonWriter()
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", desc)
    marks = []

    # Unsolicited periodic 64-byte status reports every 0.5 s
    for i in range(30):
        rt = 0.5 + i * 0.5
        ti, tf, fan_rpm, pump_rpm = STATUS_SAMPLES[i % len(STATUS_SAMPLES)]
        w.in_(rt, IN_EP, _status_report(ti, tf, fan_rpm, pump_rpm), 1)
        if i < len(STATUS_SAMPLES):
            marks.append({"start": rt + 0.02, "label": f"seen liquid_temp {ti}.{tf}"})
            marks.append({"start": rt + 0.03, "label": f"seen fan_rpm {fan_rpm}"})
            marks.append({"start": rt + 0.04, "label": f"seen pump_rpm {pump_rpm}"})

    t = 4.15

    def act(label: str, packets: list[bytes]) -> None:
        nonlocal t
        marks.append({"start": t, "label": label})
        t += 0.005
        for pkt in packets:
            w.out(t, OUT_EP, pkt, 1)
            t += 0.01
        t += 0.35

    # Fan instantaneous duty
    for duty in [25, 50, 75, 100]:
        act(f"fan {duty}%", [_pad65([0x02, 0x4D, 0x00, 0x00, duty])])

    # Pump instantaneous duty
    for duty in [50, 65, 80, 100]:
        act(f"pump {duty}%", [_pad65([0x02, 0x4D, 0x40, 0x00, duty])])

    # Sync fixed color (channel 0x00): GRB logo + 8x RGB ring
    for r, g, b in [(255, 0, 0), (0, 255, 0), (0, 0, 255), (180, 90, 40)]:
        act(f"color {r} {g} {b}", [_color_payload(0x00, 0x00, 0x02, r, g, b)])

    # Logo fixed color (channel 0x01) using #RRGGBB hex labels
    for r, g, b in [(255, 64, 32), (32, 255, 64), (64, 32, 255), (160, 120, 80)]:
        act(f"logo #{r:02x}{g:02x}{b:02x}", [_color_payload(0x01, 0x00, 0x02, r, g, b)])

    # Ring fixed color (channel 0x02)
    for r, g, b in [(255, 128, 0), (0, 200, 255), (120, 40, 220), (60, 180, 90)]:
        act(f"ring {r} {g} {b}", [_color_payload(0x02, 0x00, 0x02, r, g, b)])

    # Spectrum wave animation speed (0..4)
    for speed in [0, 1, 2, 3, 4]:
        act(f"spectrum_wave {speed}", [_pad65([0x02, 0x4C, 0x00, 0x02, speed])])

    # 2-color fading (2 packets: step 0 -> byte4=0x02, step 1 -> byte4=0x22)
    for (r1, g1, b1), (r2, g2, b2) in [
        ((255, 0, 0), (0, 0, 255)),
        ((0, 255, 0), (255, 255, 0)),
        ((128, 0, 255), (0, 200, 100)),
        ((200, 50, 10), (10, 80, 220)),
    ]:
        act(
            f"fading #{r1:02x}{g1:02x}{b1:02x} #{r2:02x}{g2:02x}{b2:02x}",
            [
                _color_payload(0x00, 0x01, 0x02, r1, g1, b1),
                _color_payload(0x00, 0x01, 0x22, r2, g2, b2),
            ],
        )

    # Lighting off
    act("off", [_pad65([0x02, 0x4C, 0x00, 0x00, 0x02])])

    w.save(path)
    marks_path = path.with_suffix(path.suffix + ".actions.json")
    marks_path.write_text(json.dumps(marks), encoding="utf-8")
    return path


def test_nzxt_kraken_x2(tmp_path):
    cap = build_capture(tmp_path / "kraken_x2.pcap")
    proto = analyze(cap)

    cmds = {c.name: c for c in proto.commands}
    assert {"fan", "pump", "color", "logo", "ring", "spectrum_wave", "fading", "off"} <= set(cmds)

    # Instantaneous fan and pump duty
    assert cmds["fan"].encode(42) == _pad65([0x02, 0x4D, 0x00, 0x00, 42])
    assert cmds["pump"].encode(73) == _pad65([0x02, 0x4D, 0x40, 0x00, 73])

    # Mixed GRB logo + 8x RGB ring on unseen colors
    assert cmds["color"].encode(0x12, 0xAB, 0xCD) == _color_payload(0x00, 0x00, 0x02, 0x12, 0xAB, 0xCD)
    assert cmds["logo"].encode(0x34, 0x56, 0x78) == _color_payload(0x01, 0x00, 0x02, 0x34, 0x56, 0x78)
    assert cmds["ring"].encode(0x9A, 0xBC, 0xDE) == _color_payload(0x02, 0x00, 0x02, 0x9A, 0xBC, 0xDE)

    # Spectrum wave speed and lighting off
    assert cmds["spectrum_wave"].encode(3) == _pad65([0x02, 0x4C, 0x00, 0x02, 3])
    assert cmds["off"].encode() == _pad65([0x02, 0x4C, 0x00, 0x00, 0x02])

    # 2-packet fading with GRB logo + 8x RGB ring in both packets
    assert cmds["fading"].encode_all(0x11, 0x22, 0x33, 0xAA, 0xBB, 0xCC) == [
        _color_payload(0x00, 0x01, 0x02, 0x11, 0x22, 0x33),
        _color_payload(0x00, 0x01, 0x22, 0xAA, 0xBB, 0xCC),
    ]

    # Unsolicited status report stream: liquid_temp, fan_rpm, pump_rpm
    assert len(proto.responses) == 1
    rep = proto.responses[0]
    assert rep.source == "report"
    assert rep.period_ms is not None and abs(rep.period_ms - 500.0) < 50.0
    readings = {f.name: f for f in rep.fields if f.name}
    assert set(readings) == {"liquid_temp", "fan_rpm", "pump_rpm"}
    assert (readings["liquid_temp"].offset, readings["liquid_temp"].width, readings["liquid_temp"].frac) == (1, 2, 10)
    assert (readings["fan_rpm"].offset, readings["fan_rpm"].width, readings["fan_rpm"].endian) == (3, 2, "be")
    assert (readings["pump_rpm"].offset, readings["pump_rpm"].width, readings["pump_rpm"].endian) == (5, 2, "be")

    # Report renders cleanly
    md = render(proto)
    assert "liquid_temp" in md and "fan_rpm" in md and "pump_rpm" in md

    # Generated driver produces exact wire bytes and decodes unseen status reports
    drv_path = tmp_path / "driver.py"
    drv_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("drv_kraken_x2", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["drv_kraken_x2"] = mod
    spec.loader.exec_module(mod)

    sent = []
    dev = mock.MagicMock()
    dev.is_kernel_driver_active.return_value = False
    dev.write.side_effect = lambda ep, data, *a, **kw: sent.append((ep, bytes(data)))
    dev.read.return_value = _status_report(34, 6, 1525, 2740)
    drv = mod.Device(dev)
    drv.open()

    drv.set_fan(68)
    drv.set_pump(82)
    drv.set_color(0x10, 0x20, 0x30)
    drv.set_fading(0x01, 0x02, 0x03, 0xFD, 0xFE, 0xFF)
    drv.set_spectrum_wave(4)
    drv.set_off()
    assert sent == [
        (OUT_EP, _pad65([0x02, 0x4D, 0x00, 0x00, 68])),
        (OUT_EP, _pad65([0x02, 0x4D, 0x40, 0x00, 82])),
        (OUT_EP, _color_payload(0x00, 0x00, 0x02, 0x10, 0x20, 0x30)),
        (OUT_EP, _color_payload(0x00, 0x01, 0x02, 0x01, 0x02, 0x03)),
        (OUT_EP, _color_payload(0x00, 0x01, 0x22, 0xFD, 0xFE, 0xFF)),
        (OUT_EP, _pad65([0x02, 0x4C, 0x00, 0x02, 4])),
        (OUT_EP, _pad65([0x02, 0x4C, 0x00, 0x00, 0x02])),
    ]

    status = drv.read_status_report_1()
    assert status["liquid_temp"] == 34.6
    assert status["fan_rpm"] == 1525
    assert status["pump_rpm"] == 2740


def test_lookup_has_case_study():
    res = lookup(VID, PID)
    urls = [p["url"] for p in res["projects"]]
    assert any(u.endswith("case-studies/nzxt-kraken-x2.md") for u in urls)
