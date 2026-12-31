"""Case study: NZXT Kraken X53/X63/X73 (1e71:2007), as documented by liquidctl's kraken3.py.

Reference: https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/kraken3.py
(GPL-3.0-or-later). The packets below are written from what that driver sends, not copied from it:
* every write is padded with zeros to 64 bytes (_write)
* initialize(): 10 01 (firmware info), 20 03 (lighting info), 70 02 01 b8 01 (status every 0.5 s), 70 01
* set_fixed_speed(channel, duty): 72 <channel id 3 bytes> + 40 duty values, one per liquid temperature
  20..59 C, from the profile [(0, duty), (58, duty)] with the (59, 100) failsafe appended (so the last
  value is always 100); the pump is clamped to 20..100
* set_color(channel, 'fixed', [(r, g, b)]): 2a 04 cid cid 00 32 00, the colour as g r b plus 15 empty
  colours, then direction 00, colour count 01, 00, static value (8 for the ring), LED size 03
* the device sends status reports on its own: liquid temperature = byte 15 + byte 16 / 10, pump rpm =
  bytes 17-18 little-endian, pump duty = byte 19 (_get_status_directly). The other bytes are taken
  from X3_SAMPLE_STATUS in liquidctl's tests/test_kraken3.py, with bytes 7-13 (an ASCII string that
  looks like a unit id) replaced by a placeholder.
See docs/case-studies/nzxt-kraken-x3.md.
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

PUMP = [0x01, 0x00, 0x00]
RING = 0b010
STATIC_RING = 8
OUT, IN = 0x01, 0x81   # HID interrupt endpoints (not part of the reference; hidapi picks them)
SAMPLE = bytes.fromhex("7502200036000B51535834353320012101A80635350000000000000000000000") + bytes(32)
SAMPLE = SAMPLE[:7] + b"XXXXXXX" + SAMPLE[14:]


def pad(b):
    return bytes(b) + bytes(64 - len(b))


def duty_curve(duty, lo=20, hi=100):
    """40 duty values for 20..59 C: flat at duty up to 58 C, then 100 at 59 C (the failsafe)."""
    duty = max(lo, min(hi, duty))
    out = []
    for t in range(20, 60):
        v = duty if t <= 58 else duty + (100 - duty) * (t - 58)
        out.append(max(lo, min(hi, v)))
    return out


def fixed_speed(duty, cid=PUMP):
    return pad([0x72] + cid + duty_curve(duty))


def fixed_color(r, g, b, cid=RING):
    return pad([0x2A, 0x04, cid, cid, 0x00, 0x32, 0x00] + [g, r, b] + [0] * 45 + [0x00, 1, 0x00, STATIC_RING, 0x03])


def status(temp_tenths, rpm, duty):
    s = bytearray(SAMPLE)
    s[15], s[16] = divmod(temp_tenths, 10)
    s[17:19] = struct.pack("<H", rpm)
    s[19] = duty
    return bytes(s)


INIT = [pad([0x10, 0x01]), pad([0x20, 0x03]), pad([0x70, 0x02, 0x01, 0xB8, 0x01]), pad([0x70, 0x01])]


def capture(path, seen=True):
    """initialize(), then fixed pump duties and ring colours as labelled actions, while the device
    sends a status report every 0.5 s. Liquid temperature, pump rpm and duty drift on their own."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x1E71, 0x2007)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.2
    for i, p in enumerate(INIT):
        w.out(t + 0.01 * i, OUT, p, xtype=1)
    w.in_(t + 0.05, IN, pad([0x11, 0x01]))
    led = bytearray(64)
    led[0:2], led[14] = [0x21, 0x03], 2
    w.in_(t + 0.06, IN, bytes(led))
    t += 0.5
    acts = [(f"pump {d}", fixed_speed(d)) for d in (60, 80, 40, 100, 30, 70, 50)]
    acts += [(f"ring color {r} {g} {b}", fixed_color(r, g, b))
             for r, g, b in ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160))]
    marks, outs = [], []
    for label, pkt in acts:
        marks.append({"label": label, "start": t, "end": t + 0.9})
        outs.append((t + 0.3, pkt))
        t += 1.5
    end = t
    t, k, temp = 1_760_000_000.0 + 0.7 + 0.25, 0, 301
    reports = []
    while t < end + 2:
        temp = 301 + (k * 7) % 53                      # 30.1 .. 35.3 C, tenths change every report
        rpm = 1650 + (k * 37) % 400
        duty = 50 + k % 7
        reports.append((t, temp, rpm, duty))
        w.in_(t, IN, status(temp, rpm, duty))
        t += 0.5
        k += 1
    for ts, pkt in outs:
        w.out(ts, OUT, pkt, xtype=1)
    if seen:
        for ts, temp, rpm, duty in reports[3:40:4]:
            marks.append({"label": f"seen temp {temp / 10:.1f}, pump rpm {rpm}, pump duty {duty}",
                          "start": ts + 0.1, "end": ts + 0.1})
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "kraken_x3_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("kraken_x3_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_kraken_x3_duty_curve_and_color(tmp_path):
    p = analyze(capture(tmp_path / "kx3.pcap"))
    assert (p.vid, p.pid) == (0x1E71, 0x2007)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["pump", "ring color"]
    f = {x.offset: x for x in c["pump"].fields}
    assert [f[i].const for i in range(4)] == [0x72, 0x01, 0x00, 0x00]
    # one duty per temperature step: 39 copies of the value, never a checksum or a wide number
    assert all(f[i].kind == "value" and f[i].width == 1 and (f[i].scale, f[i].bias) == (1, 0) for i in range(4, 43))
    assert f[43].const == 100 and not any(x.kind == "checksum" for x in c["pump"].fields)
    assert any("39 bytes (4-42) all carry the same value" in n for n in c["pump"].notes)
    col = {x.offset: x for x in c["ring color"].fields}
    assert [col[i].index for i in (7, 8, 9)] == [1, 0, 2]          # sent as g, r, b
    assert (col[56].const, col[58].const, col[59].const) == (1, STATIC_RING, 3)
    for d in (20, 37, 55, 99):                                       # never captured
        assert c["pump"].encode(d) == fixed_speed(d)
    assert c["ring color"].encode(12, 34, 56) == fixed_color(12, 34, 56)
    dev, usb = _driver(p, tmp_path)
    dev.set_pump(45)
    dev.set_ring_color(200, 10, 90)
    sent = [bytes(x.args[1]) for x in usb.write.call_args_list]
    assert sent == [fixed_speed(45), fixed_color(200, 10, 90)]
    md = render(p)
    assert "| 4-42 | value | `round(value * 1 + 0)` (each byte) |" in md


def test_kraken_x3_status_reports(tmp_path):
    p = analyze(capture(tmp_path / "kx3.pcap"))
    # the reports come on their own, so no command takes the next one as its reply
    assert [r.source for r in p.responses] == ["report"]
    r = p.responses[0]
    assert (r.endpoint, r.length, r.period_ms) == (IN, 64, 500.0) and r.answered >= 40
    f = {x.offset: x for x in r.fields}
    assert f[15].name == "temp" and f[15].frac == 10 and f[15].width == 2
    assert f[17].name == "pump rpm" and (f[17].width, f[17].endian) == (2, "le")
    assert f[19].name == "pump duty" and f[19].width == 1
    assert f[0].const == 0x75 and f[1].const == 0x02 and r.explained == 64
    md = render(p)
    assert "### Status report 1 (sent by the device on its own)" in md
    assert "`temp = byte 15 + byte 16 / 10, seen 30.1..35.3`" in md
    dev, usb = _driver(p, tmp_path)
    # another message first (the firmware info reply), then a report with values never captured
    usb.read.side_effect = [pad([0x11, 0x01]), status(417, 2380, 64)]
    out = dev.read_status_report_1()
    assert out["ok"] and (out["temp"], out["pump_rpm"], out["pump_duty"]) == (41.7, 2380, 64)
    assert all(x.args[0] == IN for x in usb.read.call_args_list)


def test_kraken_x3_status_reports_without_markers(tmp_path):
    p = analyze(capture(tmp_path / "kx3.pcap", seen=False))
    assert [r.source for r in p.responses] == ["report"]
    f = {x.offset: x for x in p.responses[0].fields}
    assert all(f[o].kind == "reading" and not f[o].name for o in f if 15 <= o <= 19)
    assert sorted(c.name for c in p.commands) == ["pump", "ring color"]
