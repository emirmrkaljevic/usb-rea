"""Case study: ASUS ROG Ryujin II 360 / Ryujin III (0b05:1988), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl (GPL-3.0-or-later), liquidctl/driver/asus_ryujin.py.
The packets below are written from that driver:
* 65-byte HID interrupt OUT/IN reports starting with report id 0xec (EP 0x02 OUT, EP 0x81 IN)
* handshake: firmware query [0xec, 0x82] -> reply [0xec, 0x02, ..., ASCII version at bytes 3..17]
* four periodic status polls (get_status):
  - cooler duty:       [0xec, 0x9a] -> [0xec, 0x1a, 0, 0, pump_duty, pump_fan_duty]
  - cooler status:     [0xec, 0x99] -> [0xec, 0x19, 0, temp_int, temp_tenths, pump_rpm u16le, fan_rpm u16le]
  - controller duty:   [0xec, 0xa1] -> [0xec, 0x21, 0, 0, round(duty * 255 / 100)]
  - controller speeds: [0xec, 0xa0] -> [0xec, 0x20, 0, fan4 u16le, fan1 u16le, fan2 u16le, fan3 u16le]
* read-modify-write commands for pump and embedded pump-fan duty:
  read [0xec, 0x9a] -> [0xec, 0x1a, ...], then write [0xec, 0x1a, duty_channel, pump_duty, fan_duty]
* external controller fan duty:
  write [0xec, 0x21, 0x00, 0x00, round(duty * 255 / 100)]
See docs/case-studies/asus-ryujin.md.
"""
import json
import struct

from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

EP_OUT, EP_IN = 0x02, 0x81
REPORT_LEN = 65


def pad(data):
    return bytes(data).ljust(REPORT_LEN, b"\x00")


def frac_byte(pct):
    return round(pct / 100 * 255)


FW_QUERY = pad([0xEC, 0x82])
FW_REPLY = pad(b"\xec\x02\x00RYUJIN2-01.02.03")

SAMPLES = [
    (28, 4, 40, 30, 1850, 920, 35, (810, 825, 840, 795)),
    (29, 7, 50, 40, 2120, 1180, 50, (1050, 1070, 1090, 1015)),
    (31, 2, 65, 55, 2480, 1460, 70, (1320, 1350, 1380, 1290)),
    (32, 9, 80, 70, 2760, 1790, 85, (1580, 1610, 1640, 1520)),
    (34, 5, 95, 85, 3050, 2080, 100, (1840, 1875, 1910, 1780)),
    (30, 1, 55, 35, 2210, 1040, 45, (930, 960, 990, 905)),
]


def capture(path, pid=0x1988):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x0B05, pid)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.2

    # Initialization handshake: firmware version query
    w.out(t, EP_OUT, FW_QUERY, xtype=1)
    w.in_(t + 0.01, EP_IN, FW_REPLY, xtype=1)
    t += 0.5

    marks = []

    def emit_poll(tw, tf, pd, fd, pr, fr, ed, er):
        nonlocal t
        ts = t
        w.out(t, EP_OUT, pad([0xEC, 0x9A]), xtype=1)
        w.in_(t + 0.005, EP_IN, pad([0xEC, 0x1A, 0, 0, pd, fd]), xtype=1)
        t += 0.02
        w.out(t, EP_OUT, pad([0xEC, 0x99]), xtype=1)
        w.in_(t + 0.005, EP_IN, pad([0xEC, 0x19, 0, tw, tf, pr & 0xFF, pr >> 8, fr & 0xFF, fr >> 8]), xtype=1)
        t += 0.02
        w.out(t, EP_OUT, pad([0xEC, 0xA1]), xtype=1)
        w.in_(t + 0.005, EP_IN, pad([0xEC, 0x21, 0, 0, frac_byte(ed)]), xtype=1)
        t += 0.02
        r1, r2, r3, r4 = er
        w.out(t, EP_OUT, pad([0xEC, 0xA0]), xtype=1)
        w.in_(t + 0.005, EP_IN, pad([
            0xEC, 0x20, 0,
            r4 & 0xFF, r4 >> 8,
            r1 & 0xFF, r1 >> 8,
            r2 & 0xFF, r2 >> 8,
            r3 & 0xFF, r3 >> 8,
        ]), xtype=1)
        t += 0.02
        for name, val in [
            ("liquid_temp", f"{tw}.{tf}"),
            ("pump_duty", pd),
            ("pump_fan_duty", fd),
            ("pump_speed", pr),
            ("pump_fan_speed", fr),
            ("external_fan_duty", ed),
            ("external_fan1_speed", r1),
            ("external_fan2_speed", r2),
            ("external_fan3_speed", r3),
            ("external_fan4_speed", r4),
        ]:
            marks.append({"label": f"seen {name} {val}", "start": ts + 0.04, "end": ts + 0.04})

    cur_pump, cur_fan = 60, 45
    for idx, val in enumerate([30, 50, 70, 90, 100]):
        emit_poll(*SAMPLES[idx % len(SAMPLES)])
        t += 0.9
        start = t
        t += 0.05
        w.out(t, EP_OUT, pad([0xEC, 0x9A]), xtype=1)
        w.in_(t + 0.005, EP_IN, pad([0xEC, 0x1A, 0, 0, cur_pump, cur_fan]), xtype=1)
        t += 0.02
        w.out(t, EP_OUT, pad([0xEC, 0x1A, 0, val, cur_fan]), xtype=1)
        cur_pump = val
        marks.append({"label": f"pump {val}", "start": start, "end": t + 0.05})
        t += 0.9

    for idx, val in enumerate([25, 45, 65, 85, 100]):
        emit_poll(*SAMPLES[(idx + 1) % len(SAMPLES)])
        t += 0.9
        start = t
        t += 0.05
        w.out(t, EP_OUT, pad([0xEC, 0x9A]), xtype=1)
        w.in_(t + 0.005, EP_IN, pad([0xEC, 0x1A, 0, 0, cur_pump, cur_fan]), xtype=1)
        t += 0.02
        w.out(t, EP_OUT, pad([0xEC, 0x1A, 0, cur_pump, val]), xtype=1)
        cur_fan = val
        marks.append({"label": f"pump_fan {val}", "start": start, "end": t + 0.05})
        t += 0.9

    for idx, val in enumerate([20, 40, 60, 80, 100]):
        emit_poll(*SAMPLES[(idx + 2) % len(SAMPLES)])
        t += 0.9
        start = t
        t += 0.05
        w.out(t, EP_OUT, pad([0xEC, 0x21, 0, 0, frac_byte(val)]), xtype=1)
        marks.append({"label": f"external_fans {val}", "start": start, "end": t + 0.05})
        t += 0.9

    w.save(path)
    mp = path.with_name(path.name + ".actions.json")
    mp.write_text(json.dumps(marks), encoding="utf-8")
    return path, mp


def test_asus_ryujin(tmp_path):
    cap, mp = capture(tmp_path / "ryujin.pcapng")
    proto = analyze(cap, mp)

    assert proto.vid == 0x0B05 and proto.pid == 0x1988
    assert len(proto.handshake) == 1
    assert proto.handshake[0]["request"].startswith("ec 82")
    assert proto.handshake[0]["expect"].startswith("ec 02")

    # All four background status polls recovered despite 0xec 0x9a reuse inside pump/pump_fan
    bg_cmds = sorted(b["payload"][:5] for b in proto.background)
    assert bg_cmds == ["ec 99", "ec 9a", "ec a0", "ec a1"]

    # Commands: 2-step read-modify-write pump & pump_fan, plus 0..255 scaled external_fans
    cmds = {c.name: c for c in proto.commands}
    assert set(cmds) == {"pump", "pump_fan", "external_fans"}
    assert len(cmds["pump"].steps) == 1
    assert cmds["pump"].encode_all(42) == [pad([0xEC, 0x9A]), pad([0xEC, 0x1A, 0, 42, 45])]
    assert len(cmds["pump_fan"].steps) == 1
    assert cmds["pump_fan"].encode_all(68) == [pad([0xEC, 0x9A]), pad([0xEC, 0x1A, 0, 100, 68])]
    assert cmds["external_fans"].encode_all(75) == [pad([0xEC, 0x21, 0, 0, frac_byte(75)])]

    # All 10 status readings decoded across the 4 background polls
    readings = {}
    for r in proto.responses:
        if r.source == "background":
            for f in r.fields:
                if f.kind == "reading" and f.name:
                    readings[f.name] = (r.query_payload[:5], f.offset, f.width, f.frac)
    assert readings["pump_duty"] == ("ec 9a", 4, 1, None)
    assert readings["pump_fan_duty"] == ("ec 9a", 5, 1, None)
    assert readings["liquid_temp"] == ("ec 99", 3, 2, 10)
    assert readings["pump_speed"] == ("ec 99", 5, 2, None)
    assert readings["pump_fan_speed"] == ("ec 99", 7, 2, None)
    assert readings["external_fan_duty"] == ("ec a1", 4, 1, None)
    assert readings["external_fan4_speed"] == ("ec a0", 3, 2, None)
    assert readings["external_fan1_speed"] == ("ec a0", 5, 2, None)
    assert readings["external_fan2_speed"] == ("ec a0", 7, 2, None)
    assert readings["external_fan3_speed"] == ("ec a0", 9, 2, None)

    # Generated standalone driver compiles cleanly and exposes all commands
    driver_src = generate(proto)
    ns = {}
    exec(compile(driver_src, "ryujin_driver.py", "exec"), ns)
    assert ns["VID"] == 0x0B05 and ns["PID"] == 0x1988
    assert "external_fans" in driver_src and "pump_fan" in driver_src and "liquid_temp" in driver_src
