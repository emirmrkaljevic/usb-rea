"""Case study: Corsair Void Wireless (1b1c:1b27), as described by HeadsetControl.

References (GPL-3.0):
* https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/corsair_void_rich.hpp
* https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/corsair_device.hpp
* map() in https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/device_utils.hpp
The packets below are written from what those files describe, not copied from them:
* sidetone: a 64-byte HID feature report ff 0b 00 ff 04 0e ff 05 01 04 00 <mapped>, zero padded.
  The app level 0..128 is mapped to 200..255 with integer maths: 200 + level * 55 // 128
* lights: c8 <00 on / 01 off> 00 (inverted: 0x00 is on)
* notification sound: ca 02 <sound id 0 or 1> (3 bytes)
* battery: request c9 64, 5-byte reply 64 00 <level> b1 <status>. Byte 2 is the level in bits 0-6
  and the microphone-up flag in bit 7. Byte 4 is 1 normal, 2 low, 4 or 5 charging, 0 disconnected.
The transport is not part of the reference: here the sidetone is a SET_REPORT control transfer
(feature report 0xff on interface 0) and the other writes are interrupt OUT on endpoint 0x03.
The reply comes on interrupt IN endpoint 0x83.
See docs/case-studies/corsair-void.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x1B1C, 0x1B27
LEVELS = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120)
PCTS = (90, 60, 35, 80, 20, 55, 100)
STATUSES = (1, 2, 1, 4, 5, 1, 2)


def mapped(level):
    return 200 + (level * 55) // 128


def sidetone(level):
    return bytes([0xFF, 0x0B, 0x00, 0xFF, 0x04, 0x0E, 0xFF, 0x05, 0x01, 0x04, 0x00, mapped(level)]) + bytes(52)


def set_feature(data):
    return bytes([0x21, 0x09, 0xFF, 0x03, 0x00, 0x00, len(data), 0])


def lights(on):
    return bytes([0xC8, 0x00 if on else 0x01, 0x00])


def notification(sound_id):
    return bytes([0xCA, 0x02, sound_id])


def battery_reply(pct, status, mic_up):
    return bytes([0x64, 0x00, pct | (0x80 if mic_up else 0), 0xB1, status])


def capture(path):
    """Sidetone, lights and notification sound as labelled actions, while the app asks for the
    battery once a second. Some battery replies have the microphone-up bit set."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    acts = [(f"sidetone {lv}", sidetone(lv)) for lv in LEVELS]
    acts += [("lights on", lights(True)), ("lights off", lights(False))]
    acts += [("notification sound 0", notification(0)), ("notification sound 1", notification(1))]
    for label, pkt in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        if pkt[0] == 0xFF:
            w.control_out(t + 0.1, set_feature(pkt), pkt)
        else:
            w.out(t + 0.1, 0x03, pkt, xtype=1)
        t += 1.0
    end = t
    t = 1_760_000_000.0 + 0.5 + 0.6
    k = 0
    while t < end:
        pct = PCTS[k % len(PCTS)]
        w.out(t, 0x03, bytes([0xC9, 0x64]), xtype=1)
        w.in_(t + 0.01, 0x83, battery_reply(pct, STATUSES[k % len(STATUSES)], mic_up=(k % 4 == 2)))
        if k % 2 == 0:
            marks.append({"label": f"seen battery {pct}", "start": t + 0.1, "end": t + 0.1})
        t += 1.0
        k += 1
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


def _load(src, tmp_path, name):
    path = tmp_path / f"{name}.py"
    path.write_text(src, encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev), dev


def test_corsair_void_sidetone_matches_headsetcontrol(tmp_path):
    p = analyze(capture(tmp_path / "void.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {x.name: x for x in p.commands}
    assert sorted(c) == ["lights", "notification sound", "sidetone"]
    s = c["sidetone"]
    f = next(x for x in s.fields if x.offset == 11)
    # the top two bits of the byte are always set (the device range starts at 200), so the
    # level sits in the low 6 bits: bits[0:6] = level * 55 // 128 + 8
    assert f.kind == "bitfield" and (f.bit_offset, f.bit_width) == (0, 6)
    assert (f.scale, f.bias) == (55 / 128, 7.5)
    for level in range(129):
        assert s.encode_all(level) == [sidetone(level)]
    assert c["lights"].encode(1) == lights(True) and c["lights"].encode(0) == lights(False)
    assert c["notification sound"].encode(0) == notification(0)
    assert c["notification sound"].encode(1) == notification(1)


def test_corsair_void_battery_low_seven_bits(tmp_path):
    p = analyze(capture(tmp_path / "void.pcap"))
    r = p.responses[0]
    assert r.query == "poll 1" and r.length == 5
    bat = next(f for f in r.fields if f.name == "battery")
    assert (bat.offset, bat.bit_offset, bat.bit_width) == (2, 0, 7)
    assert all(o["matched"] for o in p.observations if o["name"] == "battery")


def test_corsair_void_driver(tmp_path):
    p = analyze(capture(tmp_path / "void.pcap"))
    dev, usb = _load(generate(p), tmp_path, "void_driver")
    dev.set_sidetone(70)
    dev.set_lights(1)
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in usb.ctrl_transfer.call_args_list]
    assert sent == [(0x21, 0x09, 0x03FF, 0x0000, sidetone(70))]
    writes = [(x.args[0], bytes(x.args[1])) for x in usb.write.call_args_list]
    assert writes == [(0x03, lights(True))]
