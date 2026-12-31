"""Case study: HyperX Cloud Alpha Wireless (03f0:098d), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/hyperx_cloud_alpha_wireless.hpp
(GPL-3.0). The packets below are written from what that device class sends, not copied from it:
* every message is a 31-byte HID output report 21 bb <command> [<value>], zero padded
* sidetone: 21 bb 10 00 for 0; for any other level 21 bb 10 01 (on), then 21 bb 11 <level>, 1..128
* inactive time: 21 bb 12 <minutes>
* voice prompts: 21 bb 13 <01 on / 00 off>
* battery: three queries in a row, each answered before the next one goes out: 21 bb 03
  (connected?), 21 bb 0c (charging?) and 21 bb 0b (level). HeadsetControl reads byte 3 of each
  reply: 01 for "not connected" or "charging", the percentage for the level.
The transport and the first three reply bytes are not part of the reference: here the writes are
interrupt OUT on endpoint 0x04, the replies come on interrupt IN endpoint 0x84 and start with
21 bb <command>, like the query.
See docs/case-studies/hyperx-cloud-alpha-wireless.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x03F0, 0x098D
OUT, IN = 0x04, 0x84
LEVELS = (128, 96, 64, 0, 32, 16, 100, 50, 8, 120)
MINUTES = (10, 30, 0, 90, 5, 20)
PCTS = (90, 60, 35, 80, 20, 55, 100)


def msg(command, value=None):
    return bytes([0x21, 0xBB, command] + ([] if value is None else [value])) + bytes(31 - 3 - (value is not None))


def sidetone(level):
    return [msg(0x10, 0)] if level == 0 else [msg(0x10, 1), msg(0x11, level)]


def capture(path):
    """Sidetone, inactive time and voice prompts as labelled actions, while the app asks
    "connected?", "charging?" and "battery level?" back to back once a second."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    acts = [(f"sidetone {lv}", sidetone(lv)) for lv in LEVELS]
    acts += [(f"inactive time {m}", [msg(0x12, m)]) for m in MINUTES]
    acts += [("voice prompts on", [msg(0x13, 1)]), ("voice prompts off", [msg(0x13, 0)])]
    for label, pkts in acts:
        marks.append({"label": label, "start": t, "end": t + 0.5})
        for i, pkt in enumerate(pkts):
            w.out(t + 0.1 + 0.02 * i, OUT, pkt, xtype=1)
        t += 1.0
    end = t
    t = 1_760_000_000.0 + 0.5 + 0.6
    k = 0
    while t < end:
        pct = PCTS[k % len(PCTS)]
        for i, (q, v) in enumerate(((0x03, 0x02), (0x0C, 0x00), (0x0B, pct))):
            w.out(t + 0.02 * i, OUT, msg(q), xtype=1)
            w.in_(t + 0.02 * i + 0.01, IN, msg(q, v))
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


def test_cloud_alpha_commands_match_headsetcontrol(tmp_path):
    p = analyze(capture(tmp_path / "alpha.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {x.name: x for x in p.commands}
    assert sorted(c) == ["inactive time", "sidetone", "voice prompts"]
    s = c["sidetone"]
    on = next(f for f in s.fields if f.offset == 3)
    assert on.kind == "lookup" and on.table == {0.0: 0} and on.other == 1   # on flag
    assert len(s.steps) == 1 and s.steps[0].skip_zero
    for level in range(129):
        assert s.encode_all(level) == sidetone(level)
    for m in (0, 1, 15, 45, 255):
        assert c["inactive time"].encode(m) == msg(0x12, m)
    assert c["voice prompts"].encode(1) == msg(0x13, 1) and c["voice prompts"].encode(0) == msg(0x13, 0)


def test_cloud_alpha_poll_cycle(tmp_path):
    p = analyze(capture(tmp_path / "alpha.pcap"))
    assert sorted(bytes.fromhex(b["payload"])[2] for b in p.background) == [0x03, 0x0B, 0x0C]
    assert [r.source for r in p.responses] == ["background"] * 3
    bat = next(r for r in p.responses if r.query_payload.startswith("21 bb 0b"))
    f = next(x for x in bat.fields if x.offset == 3)
    assert f.name == "battery" and (f.scale, f.bias) == (1, 0)
    assert all(o["matched"] for o in p.observations if o["name"] == "battery")
    md = render(p)
    assert "Status report" not in md and "for 0 the app sent only packet 1 of 2" in md


def test_cloud_alpha_driver(tmp_path):
    p = analyze(capture(tmp_path / "alpha.pcap"))
    dev, usb = _load(generate(p), tmp_path, "alpha_driver")
    dev.set_sidetone(0)
    dev.set_sidetone(77)
    dev.set_inactive_time(15)
    writes = [(x.args[0], bytes(x.args[1])) for x in usb.write.call_args_list]
    assert writes == [(OUT, pkt) for pkt in sidetone(0) + sidetone(77) + [msg(0x12, 15)]]
    usb.read.return_value = msg(0x0B, 73)
    usb.write.reset_mock()
    got = dev.query_poll_3()
    assert bytes(usb.write.call_args.args[1]) == msg(0x0B)
    assert got["ok"] and got["battery"] == 73
