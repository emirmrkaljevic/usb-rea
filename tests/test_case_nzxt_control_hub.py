"""Case study: NZXT Control Hub (1e71:2022), as described by liquidctl's control_hub.py.

Reference: https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/control_hub.py
(GPL-3.0-or-later, class ControlHub). The packets below are written from that driver:
* interrupt OUT writes, padded with zeros to 64 bytes
* _write_fixed_duty(cid, duty): 62 01 <1 << cid> and the duty percent at byte 3 + cid
* fixed colour (_build_mode_packet, type fixed): 26 04 <channel byte> 00, then the colour 24 times
  in GRB order, 76 bytes in all. Channel bytes: led1 02, led2 01, led3 04, led4 08, led5 10
* _apply_color_settings: 26 06 <channel byte> 00 01 00 00 18 00 00 80 00 32 00 00 01 00 00, padded to 64
* status report 67 02: fan modes at 16, rpm as u16le from 24, duty from 40, noise at 56
See docs/case-studies/nzxt-control-hub.md.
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

VID, PID = 0x1E71, 0x2022

OUT, IN = 0x01, 0x81
CHMAP = {0: 0x02, 1: 0x01, 2: 0x04, 3: 0x08, 4: 0x10}

def pad(b):
    return bytes(b) + bytes(max(0, 64 - len(b)))

def fixed_duty(fan, duty):
    cid = fan - 1
    m = [0x62, 0x01, 1 << cid, 0, 0, 0, 0, 0]
    m[cid + 3] = duty
    return pad(m)

def fixed_color(led, r, g, b):
    return pad([0x26, 0x04, CHMAP[led - 1], 0x00] + [g, r, b] * 24)

def apply(led):
    return pad([0x26, 0x06, CHMAP[led - 1], 0x00, 0x01, 0x00, 0x00, 0x18, 0x00, 0x00, 0x80, 0x00, 0x32, 0x00, 0x00, 0x01, 0x00, 0x00])

def status(rpms, duties, noise):
    s = bytearray(64)
    s[0:2] = [0x67, 0x02]
    s[16:21] = bytes([2, 2, 2, 0, 0])
    for i, rpm in enumerate(rpms):
        s[24 + 2 * i:26 + 2 * i] = struct.pack("<H", rpm)
    s[40:45] = bytes(duties)
    s[56] = noise
    return bytes(s)

INIT = [pad([0x60, 0x02, 0x01, 0xE8, 0x01, 0x01, 0xE8, 0x01]), pad([0x66, 0x01]), pad([0x10, 0x02]), pad([0x20, 0x03])]
FANS = [(n, d) for d, n in zip([60, 80, 30, 45, 70, 25, 55, 90, 35, 50, 100, 20, 65, 40, 85], [1, 2, 3, 4, 5] * 3)]
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160))

def capture(path):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x1E71, 0x2022)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.2
    for i, p in enumerate(INIT):
        w.out(t + 0.01 * i, OUT, p, xtype=1)
    w.in_(t + 0.05, IN, pad([0x11, 0x02] + [0] * 15 + [1, 2, 3]))
    info = bytearray(64); info[0:2], info[14] = [0x21, 0x03], 5
    w.in_(t + 0.06, IN, bytes(info))
    t += 0.5
    acts = [(f"fan {n} {d}", [fixed_duty(n, d)], (n, d)) for n, d in FANS]
    acts += [(f"led {n} color {r} {g} {b}", [fixed_color(n, r, g, b), apply(n)], None) for n in (1, 2, 3, 4, 5) for r, g, b in COLORS]
    marks, outs = [], []
    for label, pkts, duty in acts:
        marks.append({"label": label, "start": t, "end": t + 0.9})
        for j, pkt in enumerate(pkts):
            outs.append((t + 0.3 + 0.01 * j, pkt, duty))
        t += 1.5
    end = t
    duties, reports = [40] * 5, []
    t, k, nxt = 1_760_000_000.0 + 0.7 + 0.25, 0, 0
    while t < end + 2:
        while nxt < len(outs) and outs[nxt][0] <= t:
            if outs[nxt][2]:
                duties[outs[nxt][2][0] - 1] = outs[nxt][2][1]
            nxt += 1
        rpms = [300 + 15 * duties[0] + (k * 13) % 40, 280 + 14 * duties[1] + (k * 7) % 30, 320 + 13 * duties[2] + (k * 5) % 25, 0, 0]
        noise = 30 + (k * 3) % 9
        reports.append((t, rpms, list(duties), noise))
        w.in_(t, IN, status(rpms, duties, noise))
        t += 0.5
        k += 1
    for ts, pkt, _ in outs:
        w.out(ts, OUT, pkt, xtype=1)
    for ts, rpms, d, noise in reports[3::5]:
        marks.append({"label": "seen " + ", ".join(f"fan{i+1} rpm {rpms[i]}" for i in range(3)) + ", " + ", ".join(f"fan{i+1} duty {d[i]}" for i in range(5)) + f", noise {noise} dB", "start": ts + 0.1, "end": ts + 0.1})
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path



def _driver(proto, tmp_path):
    path = tmp_path / "control_hub_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("control_hub_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def _writes(dev):
    return [bytes(c.args[1]) for c in dev.mock_calls if c[0] == "write"]


def test_control_hub_commands(tmp_path):
    p = analyze(capture(tmp_path / "hub.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["fan", "led color"]
    fan = {f.offset: f for f in c["fan"].fields}
    assert (fan[0].const, fan[1].const) == (0x62, 0x01)
    for n in range(1, 6):
        for duty in (0, 37, 100):
            assert c["fan"].encode(n, duty) == fixed_duty(n, duty)
    led = c["led color"]
    assert len(led.steps) == 1
    first = {f.offset: f for f in led.fields}
    assert (first[0].const, first[1].const) == (0x26, 0x04)
    assert first[2].kind == "lookup"
    assert first[2].table == {1.0: 0x02, 2.0: 0x01, 3.0: 0x04, 4.0: 0x08, 5.0: 0x10}
    assert len(led.template()) == 76
    for off in range(4, 76):
        assert first[off].kind == "value" and first[off].index == (2, 1, 3)[(off - 4) % 3]


def test_control_hub_status(tmp_path):
    p = analyze(capture(tmp_path / "hub.pcap"))
    assert len(p.responses) == 1
    got = {f.name: f for f in p.responses[0].fields if f.name}
    want = {"fan1 rpm": (24, 2), "fan2 rpm": (26, 2), "fan3 rpm": (28, 2),
            "fan1 duty": (40, 1), "fan2 duty": (41, 1), "fan3 duty": (42, 1),
            "fan4 duty": (43, 1), "fan5 duty": (44, 1), "noise": (56, 1)}
    assert set(got) == set(want)
    for name, (off, width) in want.items():
        assert (got[name].offset, got[name].width) == (off, width)
        if width == 2:
            assert got[name].endian == "le"


def test_control_hub_driver_matches_liquidctl(tmp_path):
    p = analyze(capture(tmp_path / "hub.pcap"))
    d, dev = _driver(p, tmp_path)
    for n in range(1, 6):
        d.set_fan(n, 10 * n)
    d.set_fan(2, 37)                  # never captured
    for n in range(1, 6):
        d.set_led_color(n, 0x12, 0x34, 0x56)
    d.set_led_color(3, 9, 8, 7)       # never captured
    want = [fixed_duty(n, 10 * n) for n in range(1, 6)] + [fixed_duty(2, 37)]
    for n in range(1, 6):
        want += [fixed_color(n, 0x12, 0x34, 0x56), apply(n)]
    want += [fixed_color(3, 9, 8, 7), apply(3)]
    assert _writes(dev) == want
    rpms = [1234, 987, 1501, 0, 0]
    duties = [33, 44, 55, 66, 77]
    dev.read.return_value = status(rpms, duties, 41)
    decoded = d.read_status_report_1()
    for i in range(3):
        assert decoded[f"fan{i + 1}_rpm"] == rpms[i]
    for i in range(5):
        assert decoded[f"fan{i + 1}_duty"] == duties[i]
    assert decoded["noise"] == 41


def test_control_hub_lookup():
    hit = lookup(VID, PID)
    assert hit is not None and "Control Hub" in hit["product"]
    assert any("nzxt-control-hub" in p.get("url", "") for p in hit["projects"])
