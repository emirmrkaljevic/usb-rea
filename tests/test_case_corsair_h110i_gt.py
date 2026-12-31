"""Case study: Corsair H110i GT (1b1c:0c04), as described by liquidctl's coolit.py.

Reference: https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/coolit.py
(GPL-3.0-or-later, class Coolit). The packets below are written from what that driver sends, not
copied from it:
* a data package is <sequence> <opcode> <command> <params>; sequence numbers run 1..31 and roll
  over to 1 (_sequence)
* _send_command(): one package, length byte = len(package) in front. Assigning the package into
  buf[1:] of a 64-byte bytearray shrinks it, so these writes are 5 bytes on the wire
* _send_commands(): several packages in one 64-byte report, length byte = total length
* set_fixed_speed('fanN', duty) rewrites both fans from stored state: for each fan, select
  (06 10 <index>), mode (06 12 02 = fixed duty), duty (06 13 <fraction_of_byte(duty)>), then one
  64-byte report with select pump (06 10 02) and pump rpm (08 14 2e 09, quiet default)
* get_status() sends one 64-byte report (length 0x18) with seven packages: read temperature
  (09 0e), and for fan 1, fan 2 and the pump select (06 10 <i>) then read rpm (09 16)
See docs/case-studies/corsair-h110i-gt.md.
"""
import importlib.util
import itertools
import json
import struct
import sys
from pathlib import Path
from unittest import mock

from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x1B1C, 0x0C04
OUT, IN = 0x01, 0x81


def frac(p):
    return round(p * 255 / 100)


class Seq:
    def __init__(self):
        self._it = ((n % 31) + 1 for n in itertools.count(1))

    def __call__(self):
        return next(self._it)


def build(seq):
    stored = {"fan1": 100, "fan2": 100}

    def cmd(opcode, command, params=()):
        return bytes([4 + len(params), seq(), opcode, command, *params])

    def set_fan(fan, duty):
        stored[fan] = duty
        pk = []
        for idx, name in ((0, "fan1"), (1, "fan2")):
            pk.append(cmd(0x06, 0x10, [idx]))
            pk.append(cmd(0x06, 0x12, [0x02]))
            pk.append(cmd(0x06, 0x13, [frac(stored[name])]))
        body = bytes([seq(), 0x06, 0x10, 0x02, seq(), 0x08, 0x14, 0x2E, 0x09])
        pk.append(bytes([len(body)]) + body + bytes(64 - 1 - len(body)))
        return pk

    def status_poll():
        parts = [bytes([seq(), 0x09, 0x0E])]
        for i in (0, 1, 2):
            parts += [bytes([seq(), 0x06, 0x10, i]), bytes([seq(), 0x09, 0x16])]
        body = b"".join(parts)
        return bytes([len(body)]) + body + bytes(64 - 1 - len(body))

    return set_fan, status_poll


def status_reply(temp, f1, f2, pump):
    r = bytearray(64)
    whole = int(temp)
    r[2], r[3] = round((temp - whole) * 255), whole
    r[8:10] = struct.pack("<H", f1)
    r[14:16] = struct.pack("<H", f2)
    r[20:22] = struct.pack("<H", pump)
    return bytes(r)


ACTS = [("fan1", 50), ("fan2", 30), ("fan1", 80), ("fan2", 65), ("fan1", 20), ("fan2", 90),
        ("fan1", 35), ("fan2", 45), ("fan1", 100), ("fan2", 25), ("fan1", 65), ("fan2", 75),
        ("fan1", 50), ("fan2", 90), ("fan1", 20), ("fan2", 30), ("fan2", 45), ("fan1", 80),
        ("fan1", 35), ("fan2", 65), ("fan2", 25)]


def capture(path):
    seq = Seq()
    set_fan, status_poll = build(seq)
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    marks, k = [], 0
    cur = {"fan1": 40, "fan2": 40}
    for label, duty in ACTS:
        marks.append({"label": f"{label} {duty}", "start": t, "end": t + 0.3})
        for j, p in enumerate(set_fan(label, duty)):
            w.out(t + 0.1 + 0.01 * j, OUT, p, xtype=1)
            w.in_(t + 0.105 + 0.01 * j, IN, bytes(64))
        cur[label] = duty
        for s in range(2):
            t += 0.5
            w.out(t, OUT, status_poll(), xtype=1)
            temp = 28 + 0.25 * k + s * 0.1
            f1 = 400 + 12 * cur["fan1"] + (k * 7) % 23
            f2 = 380 + 11 * cur["fan2"] + (k * 5) % 19
            w.in_(t + 0.004, IN, status_reply(temp, f1, f2, 2400 + k % 5))
            k += 1
        t += 1.2
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def _driver(proto, tmp_path):
    path = tmp_path / "h110i_gt_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("h110i_gt_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    return mod.Device(dev, handshake=False), dev


def test_h110i_gt_sequence_counter_wraps(tmp_path):
    p = analyze(capture(tmp_path / "h110i.pcap"))
    assert (p.vid, p.pid) == (VID, PID)
    c = {c.name: c for c in p.commands}
    assert sorted(c) == ["fan1", "fan2"]
    for name in ("fan1", "fan2"):
        steps = [c[name], *c[name].steps]
        assert len(steps) == 7
        for s in steps:
            f = {x.offset: x for x in s.fields}
            assert f[1].kind == "counter" and f[1].step == 1 and f[1].wrap == (1, 31) and f[1].bias == 1
        last = {x.offset: x for x in steps[6].fields}
        assert last[5].kind == "counter" and last[5].wrap == (1, 31) and last[5].bias == 2
    f = {x.offset: x for x in c["fan1"].steps[1].fields}
    assert f[4].kind == "value" and f[4].scale == 2.55
    assert "wraps 1..31" in render(p)


def test_h110i_gt_driver_sequence_and_duty(tmp_path):
    p = analyze(capture(tmp_path / "h110i.pcap"))
    dev, usb = _driver(p, tmp_path)

    calls = [("fan1", 45), ("fan2", 60), ("fan1", 10), ("fan2", 85), ("fan1", 100), ("fan2", 0)]
    for name, d in calls:
        getattr(dev, "set_" + name)(d)
    sent = [bytes(x.args[1]) for x in usb.write.call_args_list]
    assert len(sent) == 7 * len(calls)
    seqs = [b[1] for b in sent]
    # starts at 2 like the capture, counts up by one per packet and rolls over from 31 to 1
    assert seqs[:8] == [2, 3, 4, 5, 6, 7, 8, 9]
    assert all(b == a % 31 + 1 for a, b in zip(seqs, seqs[1:]))
    assert 31 in seqs and 1 in seqs
    for b in sent:
        if len(b) == 64:
            assert b[5] == b[1] % 31 + 1
    stored = {"fan1": 100, "fan2": 100}
    for n, (name, d) in enumerate(calls):
        stored[name] = d
        pk = sent[7 * n:7 * n + 7]
        if name == "fan1":
            assert pk[2][4] == frac(stored["fan1"])
        else:
            assert pk[5][4] == frac(stored["fan2"])
        assert [len(x) for x in pk] == [5, 5, 5, 5, 5, 5, 64]
        assert pk[6][0] == 0x09 and pk[6][2:5] == bytes([0x06, 0x10, 0x02])
        assert pk[6][6:10] == bytes([0x08, 0x14, 0x2E, 0x09])
    # fan2 duty is a near-linear fit: within one of fraction_of_byte on every duty
    c = {c.name: c for c in p.commands}
    for d in range(101):
        assert abs(c["fan2"].encode_all(d)[5][4] - frac(d)) <= 1
        assert abs(c["fan1"].encode_all(d)[2][4] - frac(d)) <= 1


def test_h110i_gt_lookup():
    hit = lookup(VID, PID)
    assert hit is not None and "H110i GT" in hit["product"]
    assert any("corsair-h110i-gt" in p.get("url", "") for p in hit["projects"])
