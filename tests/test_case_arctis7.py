"""Case study: SteelSeries Arctis 7 (1038:12ad), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/steelseries_arctis_7.hpp
(GPL-3.0). The packets below are written from what that device class and its protocol helpers
send, not copied from them:
* every setting is written as a 31-byte HID output report, report id 0x06, zero padded, and is
  followed by the save packet 06 09, also padded to 31 bytes (sendCommandWithSave and saveState in
  lib/devices/protocols/steelseries_protocol.hpp)
* sidetone: the app level 0..128 is mapped to the device range 0..18 with integer maths
  (map() in lib/devices/device_utils.hpp: level * 18 // 128); 06 35 01 00 <mapped> when the level
  is above 0, and 06 35 (off) for 0
* inactive time: 06 51 <minutes>, 0..90
* lights: 06 55 01 02 for on, 06 55 01 00 for off
* battery: query 06 18 (2 bytes, not padded), an 8-byte reply with the percentage in byte 2
The transport is not part of the reference: here the writes are SET_REPORT control transfers to
interface 5 (wValue 0x0206) and the reply comes on interrupt IN endpoint 0x84.
See docs/case-studies/steelseries-arctis-7.md.
"""
import importlib.util
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.dissector import generate as dissector
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

IFACE, IN = 5, 0x84
LEVELS = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120)
MINUTES = (10, 30, 0, 90, 5)


def pad(b):
    return bytes(b) + bytes(31 - len(b))


def set_report(data):
    return bytes([0x21, 0x09, 0x06, 0x02, IFACE, 0x00, len(data), 0])


def mapped(level):
    return level * 18 // 128


def sidetone(level):
    return pad([0x06, 0x35, 0x01, 0x00, mapped(level)]) if level > 0 else pad([0x06, 0x35])


def inactive_time(minutes):
    return pad([0x06, 0x51, minutes])


def lights(on):
    return pad([0x06, 0x55, 0x01, 0x02 if on else 0x00])


SAVE = pad([0x06, 0x09])
BATTERY = bytes([0x06, 0x18])


def battery_reply(pct):
    return bytes([0x06, 0x18, pct, 0, 0, 0, 0, 0])


def capture(path):
    """Sidetone, inactive time and lights as labelled actions, each one followed by the save
    packet, while the app asks for the battery level every second."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x1038, 0x12AD)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    acts = [(f"sidetone {lv}", sidetone(lv)) for lv in LEVELS]
    acts += [(f"inactive time {m}", inactive_time(m)) for m in MINUTES]
    acts += [("lights on", lights(True)), ("lights off", lights(False))]
    marks = []
    for label, pkt in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        w.control_out(t + 0.1, set_report(pkt), pkt)
        w.control_out(t + 0.12, set_report(SAVE), SAVE)
        t += 1.0
    end, pct = t, 97
    t = 1_760_000_000.0 + 0.5 + 0.7
    k = 0
    while t < end:
        w.control_out(t, set_report(BATTERY), BATTERY)
        w.in_(t + 0.02, IN, battery_reply(pct))
        if k % 3 == 0:
            marks.append({"label": f"seen battery {pct}", "start": t + 0.1, "end": t + 0.1})
        pct -= 1 + k % 3
        t += 1.0
        k += 1
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "arctis7_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("arctis7_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_arctis7_save_packet_is_part_of_every_command(tmp_path):
    p = analyze(capture(tmp_path / "arctis7.pcap"))
    assert (p.vid, p.pid) == (0x1038, 0x12AD)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["inactive time", "lights", "sidetone"]
    for x in c.values():
        # 06 09 is in every action; it used to be dropped as chatter, so no driver sent the save
        assert len(x.steps) == 1 and x.steps[0].template() == SAVE and x.setup == set_report(SAVE)
    # the battery query is a poll on its own rhythm, kept out of the commands
    assert [b["payload"] for b in p.background] == ["06 18"]


def test_arctis7_sidetone_on_flag_and_integer_map(tmp_path):
    p = analyze(capture(tmp_path / "arctis7.pcap"))
    s = next(c for c in p.commands if c.name == "sidetone")
    f = {x.offset: x for x in s.fields}
    assert (f[0].const, f[1].const, f[3].const) == (0x06, 0x35, 0x00)
    # byte 2: 01 while on, 00 for level 0 (off)
    assert f[2].kind == "lookup" and (f[2].table, f[2].other) == ({0.0: 0x00}, 0x01)
    # byte 4: level * 18 // 128, the -0.5 bias is the floor; round(level * 0.14) fitted the
    # captured levels too but writes 17 for 120
    assert f[4].kind == "value" and (f[4].scale, f[4].bias) == (18 / 128, -0.5) and not f[4].table
    assert s.confidence == 1.0
    for level in range(129):   # every level the app can send, 119 of them never captured
        assert s.encode_all(level) == [sidetone(level), SAVE]
    assert "`0x01 if value != 0, else 0x00 (on flag)`" in render(p)


def test_arctis7_inactive_time_lights_and_battery(tmp_path):
    p = analyze(capture(tmp_path / "arctis7.pcap"))
    c = {c.name: c for c in p.commands}
    for m in (0, 1, 45, 60, 90):
        assert c["inactive time"].encode_all(m) == [inactive_time(m), SAVE]
    assert c["lights"].encode(1) == lights(True) and c["lights"].encode(0) == lights(False)
    r = p.responses[0]
    assert r.query == "poll 1" and r.endpoint == IN and r.length == 8
    bat = next(f for f in r.fields if f.name == "battery")
    assert (bat.offset, bat.width, bat.scale, bat.bias) == (2, 1, 1.0, 0.0)


def test_arctis7_driver(tmp_path):
    p = analyze(capture(tmp_path / "arctis7.pcap"))
    dev, usb = _driver(p, tmp_path)
    dev.set_sidetone(70)
    dev.set_sidetone(0)
    dev.set_inactive_time(45)
    dev.set_lights(1)
    sent = [(x.args[0], x.args[1], x.args[2], x.args[3], bytes(x.args[4])) for x in usb.ctrl_transfer.call_args_list]
    want = [sidetone(70), SAVE, sidetone(0), SAVE, inactive_time(45), SAVE, lights(True), SAVE]
    assert sent == [(0x21, 0x09, 0x0206, IFACE, x) for x in want]
    assert sidetone(70)[4] == 9


@pytest.mark.skipif(shutil.which("tshark") is None, reason="tshark not installed")
def test_arctis7_dissector_in_tshark(tmp_path):
    cap = capture(tmp_path / "arctis7.pcap")
    lua = tmp_path / "arctis7.lua"
    lua.write_text(dissector(analyze(cap)), encoding="utf-8")
    out = subprocess.run(["tshark", "-X", f"lua_script:{lua}", "-r", str(cap), "-Y", "usbrea",
                          "-o", 'gui.column.format:"Info","%i"'], capture_output=True, text=True, timeout=60)
    assert "Lua: Error" not in out.stderr, out.stderr
    info = out.stdout.splitlines()
    # the flag, then the level. 18 levels share a byte, so the dissector shows the middle of the
    # levels that give it (a limit: 132 for 18, which the app only sends for 128)
    assert info[:10] == ["sidetone not 0 132", "sidetone not 0 96", "sidetone not 0 68", "sidetone not 0 32",
                         "sidetone not 0 18", "sidetone not 0 103", "sidetone 0 4", "sidetone not 0 53",
                         "sidetone not 0 11", "sidetone not 0 117"]
    assert info[10:] == [f"inactive time {m}" for m in MINUTES] + ["lights 1", "lights 0"]
