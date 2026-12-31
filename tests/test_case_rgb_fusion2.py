"""Case study: Gigabyte RGB Fusion 2.0 (048d:5702 / 048d:8297), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/rgb_fusion2.py
(GPL-3.0-or-later). The packets below are written from what that file describes, not copied from it.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.dissector import generate as dissector
from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x048D, 0x5702
SET_FEATURE = bytes([0x21, 0x09, 0xCC, 0x03, 0x00, 0x00]) + struct.pack("<H", 64)
GET_FEATURE = bytes([0xA1, 0x01, 0xCC, 0x03, 0x00, 0x00]) + struct.pack("<H", 64)

CHANNELS = {1: (0x20, 0x01), 2: (0x21, 0x02), 3: (0x22, 0x04), 4: (0x23, 0x08),
            5: (0x24, 0x10), 6: (0x25, 0x20), 7: (0x26, 0x40), 8: (0x27, 0x80)}
MODES = {
    # name: (value, pulses, flash_count, cycle_count, max_brightness, takes_color)
    "off": (0x01, 0, 0, 0, 0, False),
    "fixed": (0x01, 0, 0, 0, 90, True),
    "pulse": (0x02, 1, 0, 0, 90, True),
    "flash": (0x03, 1, 1, 0, 100, True),
    "double-flash": (0x03, 1, 2, 0, 100, True),
    "color-cycle": (0x04, 0, 0, 7, 100, False),
}
SPEEDS = {
    "pulse": {"slowest": (0x40, 0x06, 0x40, 0x06, 0x20, 0x03), "slower": (0x78, 0x05, 0x78, 0x05, 0xBC, 0x02),
              "normal": (0xB0, 0x04, 0xB0, 0x04, 0xF4, 0x01), "faster": (0xE8, 0x03, 0xE8, 0x03, 0xF4, 0x01),
              "fastest": (0x84, 0x03, 0x84, 0x03, 0xC2, 0x01), "ludicrous": (0x20, 0x03, 0x20, 0x03, 0x90, 0x01)},
    "flash": {"slowest": (0x64, 0x00, 0x64, 0x00, 0x60, 0x09), "slower": (0x64, 0x00, 0x64, 0x00, 0x90, 0x08),
              "normal": (0x64, 0x00, 0x64, 0x00, 0xD0, 0x07), "faster": (0x64, 0x00, 0x64, 0x00, 0x08, 0x07),
              "fastest": (0x64, 0x00, 0x64, 0x00, 0x40, 0x06), "ludicrous": (0x64, 0x00, 0x64, 0x00, 0x78, 0x05)},
    "double-flash": {"slowest": (0x64, 0x00, 0x64, 0x00, 0x28, 0x0A), "slower": (0x64, 0x00, 0x64, 0x00, 0x60, 0x09),
                     "normal": (0x64, 0x00, 0x64, 0x00, 0x90, 0x08), "faster": (0x64, 0x00, 0x64, 0x00, 0xD0, 0x07),
                     "fastest": (0x64, 0x00, 0x64, 0x00, 0x08, 0x07), "ludicrous": (0x64, 0x00, 0x64, 0x00, 0x40, 0x06)},
    "color-cycle": {"slowest": (0x78, 0x05, 0xB0, 0x04, 0x00, 0x00), "slower": (0x7E, 0x04, 0x1A, 0x04, 0x00, 0x00),
                    "normal": (0x52, 0x03, 0xEE, 0x02, 0x00, 0x00), "faster": (0xF8, 0x02, 0x94, 0x02, 0x00, 0x00),
                    "fastest": (0x26, 0x02, 0xC2, 0x01, 0x00, 0x00), "ludicrous": (0xCC, 0x01, 0x68, 0x01, 0x00, 0x00)},
}


def pad(data):
    return bytes(data).ljust(64, b"\0")


def color_report(channel, mode, rgb=(0, 0, 0), speed="normal"):
    value, pulses, flash, cycle, maxb, takes = MODES[mode]
    r, g, b = rgb if takes else (0, 0, 0)
    data = [0xCC, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, value, min(100, maxb), 0, b, g, r, 0, 0, 0, 0, 0]
    data += list(SPEEDS[mode][speed]) if mode in SPEEDS else [0] * 6
    data += [0, 0, cycle, pulses, flash]
    data[1:3] = CHANNELS[channel]
    return pad(data)


def execute_report():
    return pad([0xCC, 0x28, 0xFF])


def reset_report(channel):
    return pad([0xCC, CHANNELS[channel][0], 0])


def init_reply():
    b = bytearray(64)
    b[0] = 0xCC
    b[1] = 0x01
    b[4:8] = bytes([1, 0, 3, 0])
    b[12:12 + 8] = b"IT8297BX"
    return bytes(b)


def build_capture(path: Path) -> Path:
    w = UsbmonWriter()
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", bytes(desc))
    marks = []
    t = [1.0]

    def mark(label, dur=0.4):
        marks.append({"start": t[0], "end": t[0] + dur, "label": label})

    def set_feature(data):
        w.control_out(t[0] + 0.05, SET_FEATURE, data)
        t[0] += 0.01

    # initialize
    set_feature(pad([0xCC, 0x60]))
    w.control_in(t[0] + 0.05, GET_FEATURE, init_reply())
    t[0] += 0.5

    def apply(channel, mode, rgb=(0, 0, 0), speed="normal"):
        set_feature(color_report(channel, mode, rgb, speed))
        set_feature(execute_report())
        t[0] += 1.0

    for ch, rgb in ((1, (255, 0, 0)), (1, (0, 255, 0)), (2, (0, 0, 255)), (2, (128, 64, 32)),
                    (3, (10, 200, 99)), (3, (255, 255, 0))):
        mark(f"led {ch} color {rgb[0]} {rgb[1]} {rgb[2]}")
        apply(ch, "fixed", rgb)

    for ch in (1, 2, 3, 1):
        mark("reset")
        for c in range(1, 9):
            set_feature(reset_report(c))
        set_feature(execute_report())
        t[0] += 1.0

    for ch, rgb in ((1, (255, 0, 0)), (2, (0, 0, 255)), (3, (0, 255, 0))):
        mark(f"pulse {ch}")
        apply(ch, "pulse", rgb)

    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path




def _load(tmp_path, proto):
    drv_path = tmp_path / "fusion_driver.py"
    drv_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("fusion_driver", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fusion_driver"] = mod
    spec.loader.exec_module(mod)
    sent = []
    dev = mock.MagicMock()
    dev.is_kernel_driver_active.return_value = False

    def ct(bm, req, wv, wi, data=None, *a, **k):
        if bm & 0x80:
            return init_reply()
        sent.append(bytes(data))
    dev.ctrl_transfer.side_effect = ct
    return mod, mod.Device(dev), sent


def test_rgb_fusion2_handshake_and_commands(tmp_path):
    proto = analyze(build_capture(tmp_path / "fusion.pcap"))
    assert (proto.vid, proto.pid) == (VID, PID)
    # the reset burst is a command, not a counter-carrying background poll
    assert proto.background == []
    assert [h["request"][:5] for h in proto.handshake] == ["cc 60", ""]
    assert proto.handshake[1]["setup"] == GET_FEATURE.hex()

    cmds = {c.name: c for c in proto.commands}
    assert set(cmds) == {"led color", "reset", "pulse"}
    color = cmds["led color"]
    assert color.setup == SET_FEATURE and color.length == 64
    assert len(color.steps) == 1 and color.steps[0].template() == execute_report()
    f = {x.offset: x for x in color.fields if x.kind == "value"}
    assert (f[1].scale, f[1].bias) == (1.0, 31.0)          # channel address 0x20 + channel - 1
    assert f[2].pow2  # channel bit mask 1 << (channel - 1)
    assert (f[14].index, f[15].index, f[16].index) == (3, 2, 1)  # blue, green, red

    reset = cmds["reset"]
    assert len(reset.steps) == 8
    assert [reset.template()] + [s.template() for s in reset.steps] == \
        [reset_report(c) for c in range(1, 9)] + [execute_report()]
    assert len(cmds["pulse"].steps) == 1
    assert "multi-packet transaction: 9 packets" in render(proto)

    info = lookup(VID, PID)
    assert info is not None and any("rgb-fusion2.md" in p["url"] for p in info["projects"])


def test_rgb_fusion2_generated_driver(tmp_path):
    proto = analyze(build_capture(tmp_path / "fusion.pcap"))
    mod, drv, sent = _load(tmp_path, proto)
    assert sent == [pad([0xCC, 0x60])]
    for ch, rgb in ((1, (7, 8, 9)), (4, (1, 2, 3)), (8, (200, 100, 50))):   # channels 4 and 8 never captured
        sent.clear()
        drv.set_led_color(ch, *rgb)
        assert sent == [color_report(ch, "fixed", rgb), execute_report()]
    sent.clear()
    drv.set_reset()
    assert sent == [reset_report(c) for c in range(1, 9)] + [execute_report()]


def test_rgb_fusion2_dissector(tmp_path):
    lua = dissector(analyze(build_capture(tmp_path / "fusion.pcap")))
    assert "led color" in lua and "reset" in lua
