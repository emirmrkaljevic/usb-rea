"""Imported captures where an already connected device is replugged only once."""
import json
import struct

import pytest

from usb_rea import devices
from usb_rea.pcap import read_transfers
from usb_rea.pipeline import analyze
from usb_rea.synth import UsbmonWriter

T0 = 1_700_000_000.0


def identify(w, ts, vid=0x05D8, pid=0x4002):
    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64,
                       vid, pid, 0x0100, 0, 0, 0, 1)
    w.control_in(ts, struct.pack("<BBHHH", 0x80, 6, 0x0100, 0, 18), desc)


def make_capture(tmp_path, mode="single"):
    w = UsbmonWriter()
    marks = []
    if mode == "firmware":
        w.bus, w.dev = 1, 7
        for k in range(80):
            w.control_out(T0 - 5 + k * 0.01,
                          struct.pack("<BBHHH", 0x40, 1, 0x2009, k * 64, 64),
                          bytes([k + 1]) * 64)
    for i, dpi in enumerate((50, 75, 100, 150)):
        ts = T0 + i * 10
        marks.append({"label": f"dpi {dpi}", "start": ts - 0.1, "end": ts + 2})
        after = i >= 2 or mode == "firmware"
        w.bus, w.dev = (1, 8 if after else 7)
        if mode == "different bus" and after:
            w.bus = 2
        if i == 2 and mode != "firmware" or i == 0 and mode == "firmware":
            identify(w, ts)
            if mode == "ambiguous":
                w.bus, w.dev = 1, 9
                identify(w, ts + 0.01, vid=0x1234, pid=0x5678)
                w.bus, w.dev = 1, 8
        opcode = 0x55 if mode == "unrelated" and after else 0x1B
        if mode == "firmware":
            w.control_out(ts + 0.1, struct.pack("<BBHHH", 0x40, 1, 0x2010, 0x3F40, 4),
                          bytes([opcode, 1, dpi, 0]))
        else:
            w.out(ts + 0.1, 0x02, bytes([opcode, 1, dpi, 0]))
            if mode == "ambiguous" and after:
                w.bus, w.dev = 1, 9
                w.out(ts + 0.2, 0x02, bytes([opcode, 1, dpi, 0]))
    if mode == "overlap":
        w.bus, w.dev = 1, 7
        w.out(T0 + 31, 0x02, bytes([0x1B, 1, 50, 0]))
    path = tmp_path / "single.pcap"
    w.save(path)
    (tmp_path / "single.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


@pytest.mark.parametrize("selector", [None, "05d8:4002", "1.7", "1.8"])
def test_single_replug_keeps_actions_before_and_after(tmp_path, selector):
    path = make_capture(tmp_path)
    ts = read_transfers(path)
    kept, chosen, note = devices.select_for_analysis(path, ts, selector)
    assert len(kept) == len(ts)
    assert (chosen.vid, chosen.pid) == (0x05D8, 0x4002)
    assert "Combined 2 connections" in note
    proto = analyze(path, device=selector)
    assert [c.name for c in proto.commands] == ["dpi"]
    command = proto.commands[0]
    assert {label for label, _, _ in command.samples} == {
        "dpi 50", "dpi 75", "dpi 100", "dpi 150"
    }
    assert command.encode(120) == bytes([0x1B, 1, 120, 0])


@pytest.mark.parametrize("mode", ["unrelated", "different bus", "overlap", "ambiguous"])
def test_single_recorded_connection_does_not_absorb_other_devices(tmp_path, mode):
    path = make_capture(tmp_path, mode)
    ts = read_transfers(path)
    kept, chosen, note = devices.select_for_analysis(path, ts, "2.8" if mode == "different bus" else "1.8")
    assert chosen.address == 8
    assert {t.device for t in kept} == {8}
    assert "Combined" not in note


def test_scanner_firmware_upload_before_single_recorded_restart(tmp_path):
    path = make_capture(tmp_path, "firmware")
    ts = read_transfers(path)
    kept, chosen, note = devices.select_for_analysis(path, ts)
    assert len(kept) == len(ts)
    assert (chosen.vid, chosen.pid) == (0x05D8, 0x4002)
    proto = analyze(path)
    assert proto.firmware
    assert sum(upload["bytes"] for upload in proto.firmware) == 80 * 64
    assert {label for label, _, _ in proto.commands[0].samples} == {
        "dpi 50", "dpi 75", "dpi 100", "dpi 150"
    }
