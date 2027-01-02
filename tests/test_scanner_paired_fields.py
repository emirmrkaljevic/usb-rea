"""Adjacent 16-bit scanner dimensions should not be combined into one 32-bit field."""
import importlib.util
import json
import struct
from pathlib import Path

import pytest

from usb_rea.infer import infer
from usb_rea.model import Action, Transfer
from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter


def scanner(tmp_path, resolutions):
    w = UsbmonWriter(bus=1, dev=7)
    marks = []
    for i, dpi in enumerate(resolutions):
        ts = 1_700_000_000.0 + i * 5
        p = bytearray(32)
        p[:2] = b"\x20\x01"
        struct.pack_into("<H", p, 12, dpi)
        struct.pack_into("<HH", p, 16, ((dpi * 8 + 63) // 64) * 64, dpi * 11)
        struct.pack_into("<H", p, 22, dpi)
        w.out(ts, 0x02, bytes(p))
        marks.append({"label": f"dpi {dpi}", "start": ts - 0.1, "end": ts + 1})
    path = tmp_path / "scan.pcap"
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return analyze(path)


@pytest.mark.parametrize("resolutions", [(50, 75, 100, 150), (40, 80, 120, 160)])
def test_scanner_dimensions_and_higher_resolutions(tmp_path, resolutions):
    p = scanner(tmp_path, resolutions)
    c = p.commands[0]
    fields = [(f.offset, f.width, f.endian) for f in c.fields if f.kind == "value"]
    assert fields == [(12, 2, "le"), (16, 2, "le"), (18, 2, "le"), (22, 2, "le")]

    path = tmp_path / "driver.py"
    path.write_text(generate(p), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("paired_scanner_driver", path)
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    for dpi in (*resolutions, 300, 600):
        encoded = c.encode(dpi)
        assert drv.encode(drv.DPI, (dpi,)) == encoded
        assert struct.unpack_from("<H", encoded, 12)[0] == dpi
        assert struct.unpack_from("<H", encoded, 18)[0] == dpi * 11
        assert struct.unpack_from("<H", encoded, 22)[0] == dpi
    for _, hx, _ in c.samples:
        captured = bytes.fromhex(hx)
        assert c.encode(struct.unpack_from("<H", captured, 12)[0]) == captured


@pytest.mark.parametrize("endian", ["little", "big"])
@pytest.mark.parametrize("scale", [1, 70001])
def test_real_32_bit_values_remain_one_field(endian, scale):
    values = ([0x01020304, 0x0A0B0C0D, 0x10203040, 0x7F7F7F7F]
              if scale == 1 else [1003, 2007, 3011, 5017, 7019])
    acts = []
    for i, v in enumerate(values):
        data = bytes([0xCC, 0x01]) + (v * scale).to_bytes(4, endian)
        t = Transfer(i + 1, float(i), 1, 3, 1, 3, None, data)
        acts.append(Action(f"position {v}", i - 0.1, i + 0.1, [t]))
    c = infer(acts).commands[0]
    fields = [f for f in c.fields if f.kind == "value"]
    assert any(f.offset == 2 and f.width == 4 for f in fields), [
        (f.offset, f.kind, f.width, f.describe()) for f in c.fields
    ]
    v = values[-1] + 1
    assert c.encode(v)[2:6] == (v * scale).to_bytes(4, endian)
