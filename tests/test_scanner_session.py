"""A scanner session like the one a user recorded with scanimage: 4 DPI values, number first."""
import json

from usb_rea.actions import load_markers
from usb_rea.cli import main
from usb_rea.model import split_label
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.synth import UsbmonWriter

T0 = 1_700_000_000.0


def scanner_session(tmp_path):
    w = UsbmonWriter()
    marks = []
    for i, v in enumerate((50, 75, 100, 150)):
        ts = T0 + 2 + i * 10
        marks.append({"label": f"{v} DPI scan", "start": ts - 0.2, "end": None})
        w.bus, w.dev = 1, 5
        for j in range(12):
            w.out(ts + j * 0.01, 0x01, bytes([0x1B, j, v & 0xFF, v >> 8]))
            w.in_(ts + j * 0.01 + 0.002, 0x81, bytes([0x00, j]), xtype=3)
        for k in range(40):
            w.in_(ts + 0.5 + k * 0.01, 0x81, bytes(16384), xtype=3)
        # unrelated mouse and hub on the same bus
        w.bus, w.dev = 1, 3
        for k in range(20):
            w.in_(ts + 1 + k * 0.05, 0x82, bytes([0, 1, 0, 0]))
        w.bus, w.dev = 1, 1
        w.in_(ts + 2, 0x81, b"\x02")
    cap = tmp_path / "scanner.pcap"
    w.save(cap)
    m = tmp_path / "scanner.pcap.actions.json"
    m.write_text(json.dumps(marks))
    return cap, m


def test_number_anywhere_in_label():
    assert split_label("50 DPI scan") == ("dpi scan", 50.0)
    assert split_label("DPI 50") == ("dpi", 50.0)
    assert split_label("scan at 75 dpi") == ("scan at dpi", 75.0)


def test_last_marker_with_null_end_runs_to_the_end(tmp_path):
    cap, m = scanner_session(tmp_path)
    marks = load_markers(m)
    assert marks[0]["end"] == marks[1]["start"]
    assert marks[-1]["end"] == float("inf")


def test_scanner_session_groups_four_values_and_summarizes_image(tmp_path):
    cap, m = scanner_session(tmp_path)
    proto = analyze(cap, m)
    assert (proto.bus, proto.address) == (1, 5)
    names = [c.name for c in proto.commands]
    assert names == ["dpi scan"]
    head = proto.commands[0]
    assert len({label for label, _, _ in head.samples}) == 4
    assert not any("fewer than 3 samples" in n for c in proto.commands for s in (c, *c.steps) for n in s.notes)
    assert proto.bulk_data and proto.bulk_data[0]["bytes"] == 4 * 40 * 16384
    text = render(proto, str(cap))
    assert "Data transfer (2621440 bytes, likely image/print data)" in text
    assert "0000:0000" not in text
    assert text.count("fewer than 3 samples") == 0


def test_repeated_notes_are_collapsed(tmp_path):
    cap, m = scanner_session(tmp_path)
    marks = json.loads(m.read_text())
    for mk, label in zip(marks, ("scan one", "scan two", "scan three", "scan four")):
        mk["label"] = label
    m.write_text(json.dumps(marks))
    out = tmp_path / "report.md"
    assert main(["report", str(cap), "-m", str(m), "-o", str(out)]) == 0
    text = out.read_text()
    assert text.count("fewer than 3 samples") <= 2
    if "fewer than 3 samples" in text:
        assert "Why confidence is low" in text


def test_note_repeated_hundreds_of_times_is_shown_once():
    from usb_rea.report import _collapse_notes
    note = "> Note: fewer than 3 samples: record more values of this action to raise confidence"
    out = _collapse_notes(["# usb-rea protocol report", "", "Frame numbers match", ""] + [note, ""] * 446)
    assert sum(line.startswith(note) for line in out) == 1
    assert any("repeated 446 times" in line for line in out)
    assert out[2].startswith("Why confidence is low")
