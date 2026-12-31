"""Case study: Lian Li GA II LCD (0416:7395), as described by liquidctl's ga2_lcd.py.

Reference: https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/ga2_lcd.py
(GPL-3.0-or-later, class GA2LCD). The packets below are written from that driver:
* interrupt OUT writes. A command with no data is 7 bytes: 01 <cmd> 00 00 00 00 00
* a command with data is 64 bytes: 01 <cmd> 00 00 00 <length>, then the data from byte 6
* fixed fan speed (_SPEED_CHANNELS fan 0x8b): data 00 <duty>
* fixed pump speed (pump 0x8a): data 00 <duty>
* status handshake: write 0x81, reply 64 bytes starting 01 81, length 7 at byte 5.
  fan rpm is big-endian at bytes 6-7, pump rpm big-endian at bytes 8-9,
  liquid temperature is byte 11 + byte 12 / 10
See docs/case-studies/lianli-ga2-lcd.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x0416, 0x7395
OUT, IN = 0x01, 0x81


def frame(cmd, data=None):
    if not data:
        return bytes([1, cmd, 0, 0, 0, 0, 0])
    p = bytearray(64)
    p[0], p[1], p[5] = 1, cmd, len(data)
    p[6:6 + len(data)] = bytes(data)
    return bytes(p)


def speed(channel, duty):
    return frame(0x8B if channel == "fan" else 0x8A, [0, duty])


def handshake_reply(fan, pump, ti, tf):
    p = bytearray(64)
    p[0], p[1], p[5] = 1, 0x81, 7
    p[6:8] = struct.pack(">H", fan)
    p[8:10] = struct.pack(">H", pump)
    p[11], p[12] = ti, tf
    return bytes(p)


DUTIES = [30, 50, 70, 90, 40, 60, 80, 100, 20, 45, 65, 85, 55, 75]


def capture(path):
    w = UsbmonWriter()
    base = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(base, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    marks = []
    fan, pump = 1200, 2400
    cmds = []
    tcmd = base + 2.2
    for i, d in enumerate(DUTIES):
        cmds.append((tcmd, "fan" if i % 2 == 0 else "pump", d))
        tcmd += 1.5
    end = tcmd + 1.0
    ci = 0
    t = base + 0.5
    k = 0
    while t < end:
        while ci < len(cmds) and cmds[ci][0] <= t:
            ct, ch, d = cmds[ci]
            marks.append({"label": f"{ch} {d}", "start": ct - 0.05, "end": ct + 0.2})
            w.out(ct, OUT, speed(ch, d), xtype=1)
            if ch == "fan":
                fan = int(2520 * d / 100)
            else:
                pump = int(3600 * d / 100)
            ci += 1
        ti, tf = 28 + (k % 7), (k * 3) % 10
        w.out(t, OUT, frame(0x81), xtype=1)
        w.in_(t + 0.01, IN, handshake_reply(fan, pump, ti, tf))
        if k % 2 == 0:
            marks.append({"label": f"seen fan rpm {fan}, pump rpm {pump}, liquid temperature {ti}.{tf}",
                          "start": t + 0.03, "end": t + 0.03})
        k += 1
        t += 0.5
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "ga2_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("ga2_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def _writes(dev):
    return [bytes(c.args[1]) for c in dev.mock_calls if c[0] == "write"]


def test_ga2_commands(tmp_path):
    p = analyze(capture(tmp_path / "ga2.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["fan", "pump"]
    for name, cmd in (("fan", 0x8B), ("pump", 0x8A)):
        f = {x.offset: x for x in c[name].fields}
        assert (f[0].const, f[1].const, f[5].const, f[6].const) == (0x01, cmd, 0x02, 0x00)
        assert f[7].kind == "value" and f[7].scale == 1.0 and f[7].bias == 0
        assert len(c[name].template()) == 64
        for d in range(0, 101):
            assert c[name].encode(d) == speed(name, d)


def test_ga2_status(tmp_path):
    p = analyze(capture(tmp_path / "ga2.pcap"))
    assert len(p.background) == 1
    assert p.background[0]["payload"].startswith("01 81")
    assert len(p.responses) == 1
    got = {f.name: f for f in p.responses[0].fields if f.name}
    assert set(got) == {"fan rpm", "pump rpm", "liquid temperature"}
    assert (got["fan rpm"].offset, got["fan rpm"].width, got["fan rpm"].endian) == (6, 2, "be")
    assert (got["pump rpm"].offset, got["pump rpm"].width, got["pump rpm"].endian) == (8, 2, "be")
    temp = got["liquid temperature"]
    assert temp.offset == 11 and temp.frac == 10


def test_ga2_driver_matches_liquidctl(tmp_path):
    p = analyze(capture(tmp_path / "ga2.pcap"))
    d, dev = _driver(p, tmp_path)
    d.set_fan(30)
    d.set_fan(37)       # never captured
    d.set_pump(80)
    d.set_pump(63)      # never captured
    assert _writes(dev) == [speed("fan", 30), speed("fan", 37), speed("pump", 80), speed("pump", 63)]
    dev.read.return_value = handshake_reply(1512, 2700, 33, 7)
    decoded = d.query_poll_1()
    assert decoded["fan_rpm"] == 1512
    assert decoded["pump_rpm"] == 2700
    assert decoded["liquid_temperature"] == 33.7


def test_ga2_lookup():
    hit = lookup(VID, PID)
    assert hit is not None and "GA II LCD" in hit["product"]
    assert any("lianli-ga2-lcd" in p.get("url", "") for p in hit["projects"])
