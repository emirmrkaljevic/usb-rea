"""Case study: NZXT Smart Device V2 (1e71:2006), as documented by liquidctl's smart_device.py.

Reference: https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/smart_device.py
(GPL-3.0-or-later, class SmartDevice2). The packets below are written from what that driver sends,
not copied from it:
* every write is padded with zeros to 64 bytes (_write)
* initialize(): 60 02 01 e8 01 01 e8 01 (fan reports every 0.5 s), 60 03, 10 01 (firmware info),
  20 03 (lighting info); replies start 11 01 and 21 03 (byte 14 = LED channel count)
* set_fixed_speed('fan<n>', duty): 62 01, the channel as a bit (1 << (n - 1)), then one duty byte
  per fan: the duty in byte 2 + n, the other two 0; duty clamped to 0..100
* set_color('led<n>', mode, colors, speed): 28 03, the channel as a bit, 00, the mode value, the
  animation speed (slowest 0 .. fastest 4, normal 2), moving flag, direction, colour count, LED size,
  then the colours as g r b. 'fixed' is mode 0 with one colour; 'spectrum-wave' is mode 2 and sends
  one black colour
* the device sends fan reports starting 67 02 on its own: fan n rpm = bytes 24 + 2(n - 1) and
  25 + 2(n - 1) little-endian, fan n duty = byte 40 + n - 1, fan n control mode = byte 16 + n - 1,
  noise level in dB = byte 56 (_get_status_directly). The other bytes are taken from SAMPLE_STATUS
  in liquidctl's tests/test_smart_device2.py, with bytes 7-13 (an ASCII string that looks like a
  unit id) replaced by a placeholder.
See docs/case-studies/nzxt-smart-device-v2.md.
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

OUT, IN = 0x01, 0x81   # HID interrupt endpoints (not part of the reference; hidapi picks them)
SAMPLE = bytearray.fromhex(
    "67023a003f00185732533230312003000200000000000000fc03000000000000"
    "0000000000000000322828000000000032282800000000003000000000000000")
SAMPLE[7:14] = b"XXXXXXX"
SAMPLE = bytes(SAMPLE)
NORMAL = 2


def pad(b):
    return bytes(b) + bytes(64 - len(b))


def fixed_duty(fan, duty):
    m = [0x62, 0x01, 1 << (fan - 1), 0, 0, 0]
    m[2 + fan] = max(0, min(100, duty))
    return pad(m)


def color(led, mode, speed, rgb=(0, 0, 0)):
    r, g, b = rgb
    return pad([0x28, 0x03, 1 << (led - 1), 0x00, mode, speed, 0x00, 0x00, 1, 0x00, g, r, b])


def fixed_color(led, r, g, b):
    return color(led, 0x00, NORMAL, (r, g, b))


def spectrum_wave(speed):
    return color(1, 0x02, speed)


def status(rpms, duties, noise, modes=(2, 0, 0)):
    s = bytearray(SAMPLE)
    s[16:19] = bytes(modes)
    for i, rpm in enumerate(rpms):
        s[24 + 2 * i:26 + 2 * i] = struct.pack("<H", rpm)
    s[40:43] = bytes(duties)
    s[56] = noise
    return bytes(s)


INIT = [pad([0x60, 0x02, 0x01, 0xE8, 0x01, 0x01, 0xE8, 0x01]), pad([0x60, 0x03]), pad([0x10, 0x01]),
        pad([0x20, 0x03])]
FANS = [(1, 60), (2, 80), (3, 30), (1, 25), (2, 55), (3, 90), (1, 100), (2, 20), (3, 70), (1, 45), (2, 35), (3, 50)]
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 128, 0), (40, 200, 160))


def capture(path, seen=True, channel_in_name=False):
    """initialize(), then per-channel fan duties, LED colours on both channels and the spectrum wave
    at three speeds as labelled actions, while the device sends a fan report every 0.5 s. A fan is on
    channels 1 and 2 (PWM), nothing on channel 3. Each fan's reported duty follows the last one set,
    its rpm follows the duty, and the noise level drifts."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x1E71, 0x2006)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.2
    for i, p in enumerate(INIT):
        w.out(t + 0.01 * i, OUT, p, xtype=1)
    w.in_(t + 0.05, IN, pad([0x11, 0x01] + [0] * 15 + [1, 1, 5]))
    info = bytearray(64)
    info[0:2], info[14], info[15 + 6], info[15 + 12] = [0x21, 0x03], 2, 0x10, 0x11
    w.in_(t + 0.06, IN, bytes(info))
    t += 0.5
    acts = [(f"fan {n} {d}", fixed_duty(n, d), (n, d)) for n, d in FANS]
    led = "led {} color" if channel_in_name else "led{} color"
    acts += [(f"{led.format(n)} {r} {g} {b}", fixed_color(n, r, g, b), None) for n in (1, 2) for r, g, b in COLORS]
    acts += [(f"led1 spectrum wave speed {s}", spectrum_wave(s), None) for s in (0, 2, 4)]
    marks, outs = [], []
    for label, pkt, duty in acts:
        marks.append({"label": label, "start": t, "end": t + 0.9})
        outs.append((t + 0.3, pkt, duty))
        t += 1.5
    end = t
    duties, reports = [40, 40, 40], []
    t, k, nxt = 1_760_000_000.0 + 0.7 + 0.25, 0, 0
    while t < end + 2:
        while nxt < len(outs) and outs[nxt][0] <= t:
            if outs[nxt][2]:
                duties[outs[nxt][2][0] - 1] = outs[nxt][2][1]
            nxt += 1
        rpms = [300 + 15 * duties[0] + (k * 13) % 40, 280 + 14 * duties[1] + (k * 7) % 30, 0]
        noise = 30 + (k * 3) % 9
        reports.append((t, rpms, list(duties), noise))
        w.in_(t, IN, status(rpms, duties, noise))
        t += 0.5
        k += 1
    for ts, pkt, _ in outs:
        w.out(ts, OUT, pkt, xtype=1)
    if seen:
        for ts, rpms, d, noise in reports[3::5]:
            marks.append({"label": f"seen fan1 rpm {rpms[0]}, fan2 rpm {rpms[1]}, fan1 duty {d[0]}, "
                                   f"fan2 duty {d[1]}, fan3 duty {d[2]}, noise {noise} dB",
                          "start": ts + 0.1, "end": ts + 0.1})
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "smart_device_v2_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("smart_device_v2_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_smart_device_v2_fan_duty_per_channel(tmp_path):
    p = analyze(capture(tmp_path / "sd2.pcap"))
    assert (p.vid, p.pid) == (0x1E71, 0x2006)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["fan", "led1 color", "led1 spectrum wave speed", "led2 color"]
    f = {x.offset: x for x in c["fan"].fields}
    assert (f[0].const, f[1].const) == (0x62, 0x01)
    # the channel is a bit in byte 2 and picks which of bytes 3-5 carries the duty
    assert f[2].kind == "value" and f[2].pow2 and (f[2].index, f[2].scale, f[2].bias) == (0, 1, -1)
    assert f[3].kind == "value" and (f[3].index, f[3].select, f[3].stride, f[3].origin) == (1, 0, 1, 1)
    assert 4 not in f and 5 not in f and c["fan"].confidence == 1.0
    for n, d in ((1, 0), (2, 37), (3, 99), (2, 100)):              # never captured
        assert c["fan"].encode(n, d) == fixed_duty(n, d)
    md = render(p)
    assert "| 2 | value | `1 << round(value * 1 + -1)` |" in md
    assert "| 3 | value | `round(value[1] * 1 + 0) at byte 3 + (value - 1), the other bytes 0` |" in md


def test_smart_device_v2_colors_and_speed(tmp_path):
    p = analyze(capture(tmp_path / "sd2.pcap"))
    c = {c.name: c for c in p.commands}
    for n in (1, 2):
        col = {x.offset: x for x in c[f"led{n} color"].fields}
        assert [col[i].const for i in range(10)] == [0x28, 0x03, 1 << (n - 1), 0, 0, NORMAL, 0, 0, 1, 0]
        assert [col[i].index for i in (10, 11, 12)] == [1, 0, 2]            # sent as g, r, b
        assert c[f"led{n} color"].encode(12, 34, 56) == fixed_color(n, 12, 34, 56)
    wave = {x.offset: x for x in c["led1 spectrum wave speed"].fields}
    assert wave[4].const == 0x02 and wave[5].kind == "value" and (wave[5].scale, wave[5].bias) == (1, 0)
    for s in (1, 3):                                                         # never captured
        assert c["led1 spectrum wave speed"].encode(s) == spectrum_wave(s)
    # nothing in a command is copied from the firmware or lighting reply: their zeros are not a token
    assert all(s["tokens"] == [] for s in p.handshake)
    assert not any("session token" in n for cmd in p.commands for n in cmd.notes)
    dev, usb = _driver(p, tmp_path)
    dev.set_fan(2, 64)
    dev.set_fan(3, 5)
    dev.set_led2_color(200, 10, 90)
    dev.set_led1_spectrum_wave_speed(3)
    sent = [bytes(x.args[1]) for x in usb.write.call_args_list]
    assert sent == [fixed_duty(2, 64), fixed_duty(3, 5), fixed_color(2, 200, 10, 90), spectrum_wave(3)]


def test_smart_device_v2_fan_reports(tmp_path):
    p = analyze(capture(tmp_path / "sd2.pcap"))
    assert [r.source for r in p.responses] == ["report"]
    r = p.responses[0]
    assert (r.endpoint, r.length, r.period_ms) == (IN, 64, 500.0) and r.answered >= 50
    f = {x.offset: x for x in r.fields}
    assert f[24].name == "fan1 rpm" and (f[24].width, f[24].endian) == (2, "le")
    assert f[26].name == "fan2 rpm" and (f[26].width, f[26].endian) == (2, "le")
    assert [f[o].name for o in (40, 41, 42)] == ["fan1 duty", "fan2 duty", "fan3 duty"]
    assert f[56].name == "noise" and f[56].width == 1
    assert (f[0].const, f[1].const, f[16].const) == (0x67, 0x02, 2)
    md = render(p)
    assert "### Status report 1 (sent by the device on its own)" in md
    dev, usb = _driver(p, tmp_path)
    # the lighting info reply first, then a report with values never captured
    usb.read.side_effect = [pad([0x21, 0x03]), status((1840, 655, 0), (88, 27, 64), 41)]
    out = dev.read_status_report_1()
    assert out["ok"]
    assert (out["fan1_rpm"], out["fan2_rpm"], out["fan1_duty"], out["fan2_duty"], out["fan3_duty"], out["noise"]) \
        == (1840, 655, 88, 27, 64, 41)


def test_smart_device_v2_without_markers(tmp_path):
    p = analyze(capture(tmp_path / "sd2.pcap", seen=False))
    assert [r.source for r in p.responses] == ["report"]
    f = {x.offset: x for x in p.responses[0].fields}
    assert all(f[o].kind == "reading" and not f[o].name for o in (24, 26, 40, 41, 42, 56))


def test_smart_device_v2_channel_inside_the_label(tmp_path):
    """'led 1 color 255 0 0' gives one 'led color' command with the channel as its first value."""
    p = analyze(capture(tmp_path / "sd2.pcap", seen=False, channel_in_name=True))
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["fan", "led color", "led1 spectrum wave speed"]
    col = {x.offset: x for x in c["led color"].fields}
    assert col[2].kind == "value" and col[2].index == 0
    assert [col[i].index for i in (10, 11, 12)] == [2, 1, 3]                # sent as g, r, b
    for n in (1, 2):
        assert c["led color"].encode(n, 12, 34, 56) == fixed_color(n, 12, 34, 56)
    dev, usb = _driver(p, tmp_path)
    dev.set_led_color(2, 200, 10, 90)
    assert bytes(usb.write.call_args_list[0].args[1]) == fixed_color(2, 200, 10, 90)
