"""Blind analysis: report/infer on a capture without markers or labels."""
import asyncio
import gzip
import json
from pathlib import Path

import pytest

from usb_rea.blind import blind, render_blind
from usb_rea.cli import main
from usb_rea.synth import UsbmonWriter, capture_from_messages

DATA = Path(__file__).parent / "data" / "asus-tuf-lc3-lcd.pcap.gz"


def lamp_like(tmp_path):
    msgs = []
    for i, v in enumerate((0x10, 0x40, 0x80, 0xBF, 0xFF, 0x20)):
        body = bytes([0xAA, 0x01, v, i])
        msgs.append((f"brightness {v}", body + bytes([sum(body) & 0xFF]), ("bulk", 0x01)))
    cap, marks = capture_from_messages(tmp_path / "lamp.pcap", msgs, 0x1234, 0x5678)
    Path(marks).unlink()
    return cap


def lc3(tmp_path):
    p = tmp_path / "lc3.pcap"
    p.write_bytes(gzip.decompress(DATA.read_bytes()))
    return p


def test_groups_counter_and_checksum(tmp_path):
    d = blind(str(lamp_like(tmp_path)))
    assert d["mode"] == "blind" and "hypotheses" in d["note"]
    assert (d["vid"], d["pid"]) == (0x1234, 0x5678)
    g = next(g for g in d["groups"] if g["prefix"] == "aa 01")
    assert g["count"] == 6 and g["varying"] == [2, 3, 4]
    assert [c["offset"] for c in g["counters"]] == [3]
    assert g["counters"][0]["step"] == 1
    assert any(c["offset"] == 4 and c["algo"] == "sum8" for c in g["checksums"])
    assert not any(c["offset"] == 3 for c in g["checksums"])


def test_cli_report_and_infer_without_labels(tmp_path, capsys):
    cap = lamp_like(tmp_path)
    assert main(["report", str(cap)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# usb-rea blind analysis (no labels)")
    assert "Candidate rolling counter: byte 3" in out and "sum8" in out
    assert main(["infer", str(cap)]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "blind"


def test_labels_and_markers_keep_the_labelled_report(tmp_path, capsys):
    msgs = [(f"brightness {v}", bytes([0xAA, 0x01, v, 0, (0xAB + v) & 0xFF]), ("bulk", 0x01))
            for v in (0x10, 0x40, 0x80)]
    cap, marks = capture_from_messages(tmp_path / "lamp.pcap", msgs, 0x1234, 0x5678)
    assert main(["report", str(cap)]) == 0
    assert capsys.readouterr().out.startswith("# usb-rea protocol report")
    Path(marks).unlink()
    assert main(["report", str(cap), "-l", "brightness 16;brightness 64;brightness 128"]) == 0
    assert capsys.readouterr().out.startswith("# usb-rea protocol report")


def test_explicit_missing_markers_still_fail(tmp_path):
    cap = lamp_like(tmp_path)
    try:
        main(["report", str(cap), "-m", str(tmp_path / "nope.json")])
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("an explicit markers path that does not exist should still fail")


def test_real_capture_without_labels(tmp_path, capsys):
    cap = lc3(tmp_path)
    d = blind(str(cap))
    assert (d["vid"], d["pid"]) == (0x0B05, 0x1C7B)
    bright = next(g for g in d["groups"] if g["prefix"] == "12 01")
    assert bright["varying"] == [4] and bright["count"] == 4
    text = render_blind(d, str(cap))
    assert "brightness" not in text.lower()
    assert main(["report", str(cap)]) == 0
    assert "blind analysis" in capsys.readouterr().out


def test_mcp_report_and_diff_actions_without_labels(tmp_path):
    pytest.importorskip("mcp")
    from usb_rea.mcp_server import build

    cap = lamp_like(tmp_path)
    app = build()

    rep = asyncio.run(app.call_tool("report", {"capture": str(cap)}))
    rep_text = str(rep)
    assert "usb-rea blind analysis (no labels)" in rep_text
    assert "Candidate rolling counter: byte 3" in rep_text

    diff = asyncio.run(app.call_tool("diff_actions", {"capture": str(cap)}))
    diff_text = diff[0].text if isinstance(diff, list) else diff.content[0].text
    parsed = json.loads(diff_text)
    assert parsed["mode"] == "blind"
    assert any(g["prefix"] == "aa 01" for g in parsed["groups"])


def test_device_to_host_groups_and_in_only_capture(tmp_path):
    # Passive sensor capture with only device->host IN reports (counter + sum8 checksum)
    import struct

    w = UsbmonWriter(bus=1, dev=5)
    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, 0x2345, 0x6789, 0x0100, 1, 2, 0, 1)
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", desc)
    for i, val in enumerate((25, 28, 31, 35, 40)):
        body = bytes([0x55, 0x04, val, i])
        w.in_(0.5 * (i + 1), 0x01, body + bytes([sum(body) & 0xFF]), xtype=1)
    cap = tmp_path / "sensor.pcap"
    w.save(cap)

    d = blind(str(cap))
    assert (d["vid"], d["pid"], d["device"]) == (0x2345, 0x6789, 5)
    assert d["host_to_device_messages"] == 0 and d["device_to_host_messages"] == 6
    assert len(d["device_groups"]) == 1
    ig = d["device_groups"][0]
    assert ig["prefix"] == "55 04" and ig["varying"] == [2, 3, 4]
    assert [c["offset"] for c in ig["counters"]] == [3]
    assert any(c["offset"] == 4 and c["algo"] == "sum8" for c in ig["checksums"])

    md = render_blind(d, str(cap))
    assert "## Device-to-host message groups" in md
    assert "prefix `55 04`" in md


def test_commit_and_leave_burst_not_flagged_as_periodic_polls(tmp_path):
    """A chain of fixed enter/commit/leave packets attached to a varying write burst is not a poll."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    enter = b"\x02\xf5\x00" + bytes(13)
    commit = b"\x02\xf1\x02\x10" + bytes(12)
    leave = b"\x02\xf5\x01" + bytes(13)
    for i in range(6):
        write = bytes([0x02, 0xF3, 0x46, 0x00, 0x01, 0, 0, 0, i + 1]) + bytes(7)
        for k, pkt in enumerate((enter, write, commit, leave)):
            w.out(t + 0.06 * k, 0x01, pkt)
        t += 1.0
    cap = tmp_path / "burst.pcap"
    w.save(cap)
    d = blind(str(cap))
    assert d["periodic_polls"] == []
