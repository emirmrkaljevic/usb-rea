"""Case study: Aquacomputer Farbwerk 360 (0c70:f010), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/aquacomputer.py
(GPL-3.0-or-later). The packets below are written from what that file describes, not copied from it:
* Unsolicited 182-byte (0xB6) HID interrupt IN status reports sent every second on EP 0x81,
  with big-endian u16 temperature readings (* 0.01 C):
  - hardware temperature sensors 1-4 at 0x32, 0x34, 0x36, 0x38
  - software (virtual) temperature sensors 1-16 at 0x3A, 0x3C, ..., 0x58.
See docs/case-studies/aquacomputer-farbwerk360.md.
"""
import importlib.util
import json
import random
import struct
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.lookup import lookup
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x0C70, 0xF010
STATUS_LEN = 0xB6  # 182 bytes
IN_EP = 0x81
TEMPS = (0x32, 0x34, 0x36, 0x38)
VIRT_TEMPS = tuple(0x3A + 2 * i for i in range(16))


def be16(buf, off, value):
    buf[off:off + 2] = int(value).to_bytes(2, "big")


def make_status(hw_temps, virt_temps):
    buf = bytearray(STATUS_LEN)
    buf[0] = 0x01
    be16(buf, 0x03, 11111)
    be16(buf, 0x05, 22222)
    be16(buf, 0x0D, 1024)
    for off, t in zip(TEMPS, hw_temps):
        be16(buf, off, round(t * 100))
    for off, t in zip(VIRT_TEMPS, virt_temps):
        be16(buf, off, round(t * 100))
    return bytes(buf)


def _make_readings():
    rng = random.Random(42)
    rows = []
    for _ in range(10):
        hw = tuple(round(rng.uniform(22.0, 42.0), 2) for _ in range(4))
        vt = tuple(round(rng.uniform(24.0, 68.0), 2) for _ in range(16))
        rows.append((hw, vt))
    return rows


READINGS = _make_readings()


def capture(path: Path) -> Path:
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    marks = []
    for idx, (hw, vt) in enumerate(READINGS):
        t += 1.0
        w.in_(t, IN_EP, make_status(hw, vt), xtype=1)
        if idx < 8:
            seen = [(f"sensor{i + 1}_temp", f"{v:.2f}") for i, v in enumerate(hw)]
            seen += [(f"soft_sensor{i + 1}_temp", f"{v:.2f}") for i, v in enumerate(vt)]
            marks += [{"label": f"seen {name} {val}", "start": t + 0.02, "end": t + 0.02}
                      for name, val in seen]
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    cap = capture(tmp_path_factory.mktemp("farbwerk360") / "farbwerk360.pcap")
    proto = analyze(cap)
    return proto, render(proto)


def test_farbwerk360_status_report_sensors(result):
    proto, md = result
    assert (proto.vid, proto.pid) == (VID, PID)
    reports = [r for r in proto.responses if r.source == "report"]
    assert len(reports) == 1
    r = reports[0]
    assert r.length == STATUS_LEN and r.answered == len(READINGS) and r.period_ms == 1000.0

    expected = {f"sensor{i + 1}_temp": off for i, off in enumerate(TEMPS)}
    expected.update({f"soft_sensor{i + 1}_temp": off for i, off in enumerate(VIRT_TEMPS)})
    got = {f.name: f for f in r.fields if f.name}
    assert set(got) == set(expected)
    for name, off in expected.items():
        f = got[name]
        assert (f.offset, f.width, f.endian, f.scale, f.bias) == (off, 2, "be", 100.0, 0.0)
    assert "sensor1_temp" in md and "soft_sensor16_temp" in md


def test_farbwerk360_driver_decodes_unseen_report(result, tmp_path):
    proto, _ = result
    path = tmp_path / "farbwerk360_driver.py"
    path.write_text(generate(proto), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("farbwerk360_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    unseen_hw = (28.35, 33.90, 26.15, 39.40)
    unseen_vt = tuple(round(30.0 + i * 1.37, 2) for i in range(16))
    dev.read.return_value = make_status(unseen_hw, unseen_vt)
    d = mod.Device(dev, handshake=False)
    decoded = d.read_status_report_1()
    for i, val in enumerate(unseen_hw, 1):
        assert decoded[f"sensor{i}_temp"] == pytest.approx(val, abs=0.01)
    for i, val in enumerate(unseen_vt, 1):
        assert decoded[f"soft_sensor{i}_temp"] == pytest.approx(val, abs=0.01)


def test_farbwerk360_lookup():
    hit = lookup(VID, PID)
    assert hit is not None and "Farbwerk 360" in hit["product"]
    assert any("aquacomputer-farbwerk360" in p.get("url", "") for p in hit["projects"])
