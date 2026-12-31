"""Case study: Corsair Commander Core (1b1c:0c1c), from liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/commander_core.py
(GPL-3.0-or-later). The packets below are written from what CommanderCore describes, not copied
from it:
* Interrupt OUT (EP 0x01, 96 bytes, zero-padded; byte 0 is always 0x08 after report ID 0x00)
  and Interrupt IN (EP 0x81, 96 bytes, zero-padded; reply starts with 00 <cmd[0]> 00).
* Session wake/firmware handshake:
  - Wake: 08 01 03 00 02 -> 00 01 00
  - Get firmware: 08 02 13 -> 00 02 00 <major> <minor> <patch>
* Endpoint-based reads/writes (open -> read/write -> close):
  - Open endpoint: 08 0d 00 <mode...> -> 00 0d 00
  - Read initial: 08 08 00 01 -> 00 08 00 <data_type 2B> <payload...>
  - Write: 08 06 00 <len u16le> 00 00 <data_type 2B> <payload...> -> 00 06 00
  - Close endpoint: 08 05 01 00 -> 00 05 00
* Speeds (mode 0x17, data_type 06 00): <count=7> followed by 7 x u16le RPMs (pump, fan1..fan6).
* Hardware speed mode (mode 60 6d, data_type 03 00): <count=7> followed by 7 mode bytes
  (0x00 fixed percent, 0x02 curve percent).
* Fixed duty writes (mode 61 6d, data_type 04 00): <count=7> followed by 7 x u16le duties (0..100).
* Sleep: 08 01 03 00 01 -> 00 01 00.
See docs/case-studies/corsair-commander-core.md.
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

VID, PID = 0x1B1C, 0x0C1C
OUT_EP, IN_EP = 0x01, 0x81

SPEED_SAMPLES = [
    (2150, 920, 1080),
    (2380, 1180, 1260),
    (2610, 1460, 1510),
    (2840, 1690, 1740),
    (2490, 1310, 1390),
    (2260, 1050, 1150),
]


def _cmd(command: list[int], data: bytes = b"") -> bytes:
    buf = bytearray(96)
    buf[0] = 0x08
    buf[1:1 + len(command)] = bytes(command)
    buf[1 + len(command):1 + len(command) + len(data)] = data
    return bytes(buf)


def _reply(cmd0: int, payload: bytes = b"") -> bytes:
    buf = bytearray(96)
    buf[0] = 0x00
    buf[1] = cmd0
    buf[2] = 0x00
    buf[3:3 + len(payload)] = payload
    return bytes(buf)


def _speeds_reply(pump_rpm: int, fan1_rpm: int, fan2_rpm: int) -> bytes:
    rpms = [pump_rpm, fan1_rpm, fan2_rpm, 0, 0, 0, 0]
    payload = bytes([0x06, 0x00, len(rpms)]) + b"".join(r.to_bytes(2, "little") for r in rpms)
    return _reply(0x08, payload)


def _write_pkt(data_type: bytes, body: bytes) -> bytes:
    hdr = (len(body) + len(data_type)).to_bytes(2, "little") + b"\x00\x00" + data_type
    return _cmd([0x06, 0x00], hdr + body)


def _fixed_write(pump: int, fan1: int, fan2: int) -> bytes:
    duties = [pump, fan1, fan2, 50, 50, 50, 50]
    body = bytes([len(duties)]) + b"".join(d.to_bytes(2, "little") for d in duties)
    return _write_pkt(bytes([0x04, 0x00]), body)


def _mode_write(fan1_mode: int) -> bytes:
    modes = [0x00, fan1_mode, 0x00, 0x00, 0x00, 0x00, 0x00]
    return _write_pkt(bytes([0x03, 0x00]), bytes([len(modes), *modes]))


def build_capture(path: Path) -> Path:
    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, VID, PID, 0x0100, 1, 2, 3, 1)
    w = UsbmonWriter()
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", desc)
    marks = []

    def xfer(ts: float, out_pkt: bytes, in_pkt: bytes) -> float:
        w.out(ts, OUT_EP, out_pkt, 1)
        w.in_(ts + 0.004, IN_EP, in_pkt, 1)
        return ts + 0.012

    # Initialization handshake: wake + get firmware (2.6.201)
    t = 0.2
    t = xfer(t, _cmd([0x01, 0x03, 0x00, 0x02]), _reply(0x01))
    t = xfer(t, _cmd([0x02, 0x13]), _reply(0x02, bytes([2, 6, 201])))

    # Periodic speed polls (every 1.0 s) with 'seen' observations
    for i in range(20):
        pt = 1.0 + i * 1.0
        pump_rpm, fan1_rpm, fan2_rpm = SPEED_SAMPLES[i % len(SPEED_SAMPLES)]
        xfer(pt, _cmd([0x08, 0x00, 0x01]), _speeds_reply(pump_rpm, fan1_rpm, fan2_rpm))
        if i < len(SPEED_SAMPLES):
            marks.append({"start": pt + 0.02, "label": f"seen pump_rpm {pump_rpm}"})
            marks.append({"start": pt + 0.03, "label": f"seen fan1_rpm {fan1_rpm}"})
            marks.append({"start": pt + 0.04, "label": f"seen fan2_rpm {fan2_rpm}"})

    t = 2.3

    def act(label: str, pairs: list[tuple[bytes, bytes]]) -> None:
        nonlocal t
        marks.append({"start": t, "label": label})
        t += 0.005
        for out_p, in_p in pairs:
            t = xfer(t, out_p, in_p)
        t += 0.35

    open_mode = (_cmd([0x0D, 0x00, 0x60, 0x6D]), _reply(0x0D))
    open_fixed = (_cmd([0x0D, 0x00, 0x61, 0x6D]), _reply(0x0D))
    close_ep = (_cmd([0x05, 0x01, 0x00]), _reply(0x05))

    # Hardware speed mode for fan1 (mode 60 6d): fixed (0x00) vs curve (0x02)
    for label, mbyte in [("fixed", 0x00), ("curve", 0x02), ("fixed", 0x00), ("curve", 0x02)]:
        act(f"fan1_mode {label}", [open_mode, (_mode_write(mbyte), _reply(0x06)), close_ep])

    # Pump fixed duty (channel 0, u16le)
    for duty in [30, 55, 80, 100]:
        act(f"pump {duty}%", [open_fixed, (_fixed_write(duty, 50, 50), _reply(0x06)), close_ep])

    # Fan 1 fixed duty (channel 1, u16le)
    for duty in [20, 45, 70, 95]:
        act(f"fan1 {duty}%", [open_fixed, (_fixed_write(50, duty, 50), _reply(0x06)), close_ep])

    # Fan 2 fixed duty (channel 2, u16le)
    for duty in [25, 50, 75, 100]:
        act(f"fan2 {duty}%", [open_fixed, (_fixed_write(50, 50, duty), _reply(0x06)), close_ep])

    # Sleep command
    act("sleep", [(_cmd([0x01, 0x03, 0x00, 0x01]), _reply(0x01))])

    w.save(path)
    Path(f"{path}.actions.json").write_text(json.dumps(marks, indent=1), encoding="utf-8")
    return path


def _load_driver(code: str, name: str):
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader=None))
    sys.modules[name] = mod
    exec(code, mod.__dict__)
    return mod


def test_corsair_commander_core_case_study(tmp_path):
    cap = build_capture(tmp_path / "commander_core.pcap")
    proto = analyze(str(cap))
    assert (proto.vid, proto.pid) == (VID, PID)

    # Handshake: wake + firmware query
    assert len(proto.handshake) == 2
    assert bytes.fromhex(proto.handshake[0]["request"])[:5] == bytes([0x08, 0x01, 0x03, 0x00, 0x02])
    assert bytes.fromhex(proto.handshake[1]["request"])[:3] == bytes([0x08, 0x02, 0x13])

    # Commands recovered: 3-packet transactions (open -> write -> close) + sleep
    by = {c.name: c for c in proto.commands}
    for name in ("fan1_mode fixed", "fan1_mode curve", "pump", "fan1", "fan2", "sleep"):
        assert name in by, f"missing command {name} (got {list(by)})"
    for name in ("fan1_mode fixed", "fan1_mode curve", "pump", "fan1", "fan2"):
        assert len(by[name].steps) == 2, f"{name} should have 3 packets (open/write/close)"

    # Status poll readings: pump_rpm, fan1_rpm, fan2_rpm (u16le)
    poll_resps = [r for r in proto.responses if r.source == "background"]
    assert poll_resps, "expected background speed poll response"
    named = {f.name: f for r in poll_resps for f in r.fields if f.kind == "reading" and f.name}
    assert {"pump_rpm", "fan1_rpm", "fan2_rpm"} <= set(named)

    # Generated driver produces exact wire packets for unseen duties/modes and decodes unseen RPMs
    code = generate(proto)
    mod = _load_driver(code, "commander_core_driver_test")
    sent = []

    class FakeDev:
        def __iter__(self): return iter([])
        def is_kernel_driver_active(self, _): return False
        def set_configuration(self): pass
        def write(self, ep, data): sent.append((ep, bytes(data)))
        def read(self, ep, size, timeout=1000):
            last_cmd = sent[-1][1][1] if sent else 0
            if last_cmd == 0x02:
                return _reply(0x02, bytes([2, 6, 201]))
            if last_cmd == 0x08:
                return _speeds_reply(2700, 1400, 1550)
            return _reply(last_cmd)

    with mock.patch("usb.core.find", return_value=FakeDev()):
        dev = mod.Device()
        sent.clear()
        dev.set_fan1_mode_curve()
        assert [p for _, p in sent] == [
            _cmd([0x0D, 0x00, 0x60, 0x6D]),
            _mode_write(0x02),
            _cmd([0x05, 0x01, 0x00]),
        ]
        sent.clear()
        dev.set_pump(62)
        assert [p for _, p in sent] == [
            _cmd([0x0D, 0x00, 0x61, 0x6D]),
            _fixed_write(62, 50, 50),
            _cmd([0x05, 0x01, 0x00]),
        ]
        sent.clear()
        dev.set_fan1(83)
        assert sent[1][1] == _fixed_write(50, 83, 50)
        sent.clear()
        dev.set_fan2(41)
        assert sent[1][1] == _fixed_write(50, 50, 41)
        sent.clear()
        dev.set_sleep()
        assert sent == [(OUT_EP, _cmd([0x01, 0x03, 0x00, 0x01]))]

        qname = next(m for m in dir(dev) if m.startswith("query_poll"))
        reading = getattr(dev, qname)()
        assert reading["pump_rpm"] == 2700
        assert reading["fan1_rpm"] == 1400
        assert reading["fan2_rpm"] == 1550

    md = render(proto, str(cap), "0" * 64)
    assert "pump_rpm" in md and "fan1_rpm" in md and "fan2_rpm" in md

    # Lookup knows Commander Core IDs
    hit = lookup(VID, PID)
    assert hit["status"] == "documented"
