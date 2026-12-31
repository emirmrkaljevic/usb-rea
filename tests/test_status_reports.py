"""Status reports the device sends on its own, readings split into a whole-number byte and a tenths
byte, and one value written to several bytes of a command."""
import json
import struct
from pathlib import Path

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.responses import find_reports
from usb_rea.synth import UsbmonWriter, device_descriptor


def _capture(path, period=0.25, polled=False, seen=True):
    w = UsbmonWriter()
    t0 = t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x1234, 0x5678)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    for v in (10, 40, 25, 90, 60):   # 'level' goes into bytes 2..5, all four the same
        w.out(t + 0.3, 0x01, bytes([0x5A, 0x01, v, v, v, v, 0x00, 0x00]), xtype=1)
        marks.append({"label": f"level {v}", "start": t, "end": t + 0.8})
        t += 1.2
    k, reports = 0, []
    r = t0 + 0.6
    while r < t + 1:
        temp, rpm = 251 + (k * 13) % 97, 900 + (k * 29) % 300
        rep = bytes([0xC1, 0x00]) + bytes(divmod(temp, 10)) + struct.pack("<H", rpm) + bytes(2)
        if polled:
            w.out(r - 0.002, 0x01, bytes([0x33, 0x00, 0, 0, 0, 0, 0, 0]), xtype=1)
        w.in_(r, 0x81, rep)
        reports.append((r, temp, rpm))
        r += period
        k += 1
    if seen:
        for ts, temp, rpm in reports[2::6]:
            marks.append({"label": f"seen temp {temp / 10:.1f}, rpm {rpm}", "start": ts + 0.05, "end": ts + 0.05})
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


def test_reports_found_and_decoded(tmp_path):
    p = analyze(_capture(tmp_path / "r.pcap"))
    assert [r.source for r in p.responses] == ["report"]
    r = p.responses[0]
    assert r.period_ms == 250.0 and r.endpoint == 0x81
    f = {x.offset: x for x in r.fields}
    assert f[2].name == "temp" and f[2].frac == 10 and f[2].width == 2
    assert f[4].name == "rpm" and (f[4].width, f[4].endian) == (2, "le")
    md = render(p)
    assert "(sent by the device on its own)" in md and "about every 250 ms" in md
    assert "`temp` (bytes 2-3) = byte 2 + byte 3 / 10" in md


def test_polled_replies_are_not_reports(tmp_path):
    p = analyze(_capture(tmp_path / "r.pcap", polled=True))
    assert "report" not in [r.source for r in p.responses]
    assert any(r.source == "background" for r in p.responses)


def test_reports_need_a_steady_rhythm():
    from usb_rea.model import Transfer

    def ins(times):
        return [Transfer(i + 1, t, 1, 5, 0x81, 1, None, bytes([0xC1, i])) for i, t in enumerate(times)]
    assert len(find_reports(ins([0.5 * i for i in range(10)]))) == 1
    assert find_reports(ins([0.0, 0.1, 0.9, 1.0, 2.7, 2.8, 4.9, 5.0, 7.4, 7.5])) == []   # bursts
    assert find_reports(ins([0.5 * i for i in range(7)])) == []                          # too few
    # three replies 20 ms apart once a second: the median gap is 20 ms, but that is a burst
    triple = [k + d for k in range(6) for d in (0.0, 0.02, 0.04)]
    assert find_reports(ins(triple)) == []


def test_one_value_in_several_bytes(tmp_path):
    p = analyze(_capture(tmp_path / "r.pcap"))
    c = p.commands[0]
    f = {x.offset: x for x in c.fields}
    assert all(f[i].kind == "value" and f[i].width == 1 for i in range(2, 6))
    assert not any(x.kind == "checksum" for x in c.fields)
    assert c.encode(33) == bytes([0x5A, 0x01, 33, 33, 33, 33, 0, 0])
    assert any("4 bytes (2-5) all carry the same value" in n for n in c.notes)
