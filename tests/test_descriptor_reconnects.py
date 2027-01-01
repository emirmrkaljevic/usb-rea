"""Reconnects in imported captures that contain device descriptors but no sidecar."""
import json
import struct

import pytest

from usb_rea import devices
from usb_rea.pcap import read_transfers
from usb_rea.pipeline import analyze
from usb_rea.synth import UsbmonWriter

T0 = 1_700_000_000.0


def scanner_capture(tmp_path, mode="sequential", missing_initial=False):
    w = UsbmonWriter()
    marks = []
    for i, dpi in enumerate((50, 75, 100, 150)):
        ts = T0 + i * 10
        marks.append({"label": f"dpi {dpi}", "start": ts - 0.1, "end": ts + 2})
        w.bus, w.dev = 1, 7 + i
        if not (missing_initial and i == 0):
            desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64,
                               0x05D8, 0x4002, 0x0100, 0, 0, 0, 1)
            w.control_in(ts, struct.pack("<BBHHH", 0x80, 6, 0x0100, 0, 18), desc)
        w.out(ts + 0.1, 0x02, bytes([0x1B, 0x01, dpi, 0]))
        w.bus, w.dev = 1, 3
        w.in_(ts + 0.2, 0x81, bytes([0, 0, 0, 0]), xtype=1)
    if mode == "overlap":
        w.bus, w.dev = 1, 7
        w.out(T0 + 31, 0x02, bytes([0x1B, 0x01, 50, 0]))
    path = tmp_path / "scanner.pcap"
    w.save(path)
    (tmp_path / "scanner.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


@pytest.mark.parametrize("selector", [None, "05d8:4002", "1.7", "1.9", 10])
def test_imported_capture_groups_scanner_reconnects(tmp_path, selector):
    path = scanner_capture(tmp_path)
    ts = read_transfers(path)
    kept, chosen, note = devices.select_for_analysis(path, ts, selector)
    assert (chosen.vid, chosen.pid, chosen.address) == (0x05D8, 0x4002, 7)
    assert len(kept) == len([t for t in ts if t.device >= 7])
    assert {t.device for t in kept} == {7}
    assert "Combined 4 connections" in note

    p = analyze(path, device=selector)
    assert [c.name for c in p.commands] == ["dpi"]
    c = p.commands[0]
    assert c.confidence == 1.0
    assert {label for label, _, _ in c.samples} == {"dpi 50", "dpi 75", "dpi 100", "dpi 150"}
    assert not any("ignored" in n for n in c.notes)
    assert c.encode(120) == bytes([0x1B, 0x01, 120, 0])


def test_identical_devices_active_at_the_same_time_stay_separate(tmp_path):
    path = scanner_capture(tmp_path, mode="overlap")
    ts = read_transfers(path)
    with pytest.raises(devices.AmbiguousDevice):
        devices.select_for_analysis(path, ts, "05d8:4002")
    for selector in (None, "1.8"):
        kept, chosen, note = devices.select_for_analysis(path, ts, selector)
        assert {t.device for t in kept} == {chosen.address}
        assert "Combined" not in note


def test_initial_connection_without_descriptor_is_included(tmp_path):
    path = scanner_capture(tmp_path, missing_initial=True)
    p = analyze(path)
    assert (p.vid, p.pid) == (0x05D8, 0x4002)
    assert {label for label, _, _ in p.commands[0].samples} == {
        "dpi 50", "dpi 75", "dpi 100", "dpi 150"
    }


def test_snapshot_of_two_identical_devices_prevents_combining(tmp_path):
    path = scanner_capture(tmp_path)
    devices.write_sidecar(path, [
        {"vid": 0x05D8, "pid": 0x4002, "bus": 1, "devnum": n} for n in (7, 8)
    ])
    with pytest.raises(devices.AmbiguousDevice):
        devices.select_for_analysis(path, read_transfers(path), "05d8:4002")


def test_same_model_on_different_buses_is_not_combined(tmp_path):
    w = UsbmonWriter()
    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64,
                       0x05D8, 0x4002, 0x0100, 0, 0, 0, 1)
    for i in range(2):
        w.bus, w.dev = i + 1, 7 + i
        w.control_in(T0 + i * 3, struct.pack("<BBHHH", 0x80, 6, 0x0100, 0, 18), desc)
        w.out(T0 + i * 3 + 0.1, 0x02, bytes([0x1B, 1, 50 + i, 0]))
    path = tmp_path / "buses.pcap"
    w.save(path)
    with pytest.raises(devices.AmbiguousDevice):
        devices.select_for_analysis(path, read_transfers(path), "05d8:4002")
