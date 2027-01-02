"""Interrupted recordings keep their complete packets; damaged recordings give clear errors."""
import asyncio
import gzip
import json
import struct

import pytest

from usb_rea import capture
from usb_rea.blind import blind, render_blind
from usb_rea.cli import main
from usb_rea.pcap import CUT_OFF_WARNING, CaptureFormatError, iter_packets, read_transfers
from usb_rea.synth import make_capture
from usb_rea.ui.server import UIState


def block(kind, body, e="<"):
    body += b"\0" * (-len(body) % 4)
    size = 12 + len(body)
    return struct.pack(e + "II", kind, size) + body + struct.pack(e + "I", size)


def classic(packets, e="<", nano=False):
    magic = 0xA1B23C4D if nano else 0xA1B2C3D4
    head = struct.pack(e + "IHHiIII", magic, 2, 4, 0, 0, 65535, 220)
    return head + b"".join(struct.pack(e + "IIII", 1, 0, len(p), len(p)) + p for p in packets)


def section(e="<", snaplen=65535, options=b""):
    return (block(0x0A0D0D0A, struct.pack(e + "IHHq", 0x1A2B3C4D, 1, 0, -1), e)
            + block(1, struct.pack(e + "HHI", 220, 0, snaplen) + options, e))


def enhanced(packet, e="<"):
    return block(6, struct.pack(e + "IIIII", 0, 0, 1000000, len(packet), len(packet)) + packet, e)


def simple(packet, original=None, e="<"):
    return block(3, struct.pack(e + "I", len(packet) if original is None else original) + packet, e)


def packets_of(path):
    raw = path.read_bytes()
    out = []
    off = 24
    while off < len(raw):
        size = struct.unpack("<I", raw[off + 8:off + 12])[0]
        out.append(raw[off + 16:off + 16 + size])
        off += 16 + size
    return out


def save(tmp_path, data, name="recording.pcap"):
    p = tmp_path / name
    p.write_bytes(data)
    return p


@pytest.fixture
def recording(tmp_path):
    cap, marks = make_capture(tmp_path / "original.pcap", noise=False)
    return cap, marks, packets_of(cap)


@pytest.mark.parametrize("e", ["<", ">"])
@pytest.mark.parametrize("nano", [False, True])
@pytest.mark.parametrize("cut", [1, 4, 15, 16, 17, 40])
def test_classic_cut_off_keeps_complete_packets(tmp_path, recording, e, nano, cut):
    _, _, packets = recording
    prefix = classic(packets[:-1], e, nano)
    last = struct.pack(e + "IIII", 1, 0, len(packets[-1]), len(packets[-1])) + packets[-1]
    p = save(tmp_path, prefix + last[:cut])
    warnings = []
    got = list(iter_packets(p, warnings=warnings))
    assert [x[3] for x in got] == packets[:-1]
    assert warnings == [CUT_OFF_WARNING]
    assert capture._count_packets(p)[0] == len(packets) - 1
    assert capture.empty_capture_message(p) is None


@pytest.mark.parametrize("e", ["<", ">"])
@pytest.mark.parametrize("cut", [1, 3, 4, 7, 8, 11, 12, 31, -1])
@pytest.mark.parametrize("kind", ["enhanced", "simple", "section"])
def test_pcapng_cut_off_keeps_complete_packets(tmp_path, recording, e, cut, kind):
    _, _, packets = recording
    prefix = section(e) + b"".join(enhanced(p, e) for p in packets[:-1])
    if kind == "enhanced":
        last = enhanced(packets[-1], e)
    elif kind == "simple":
        last = simple(packets[-1], e=e)
    else:
        last = block(0x0A0D0D0A, struct.pack(e + "IHHq", 0x1A2B3C4D, 1, 0, -1), e)
    p = save(tmp_path, prefix + last[:min(cut, len(last) - 1)] if cut >= 0 else prefix + last[cut:], "recording.pcapng")
    warnings = []
    assert [x[3] for x in iter_packets(p, warnings=warnings)] == packets[:-1]
    assert warnings == [CUT_OFF_WARNING]
    assert capture._count_packets(p)[0] == len(packets) - 1


@pytest.mark.parametrize("size", range(4, 24))
def test_incomplete_classic_file_header(tmp_path, size):
    p = save(tmp_path, classic([])[:size])
    with pytest.raises(CaptureFormatError, match="beginning of the capture"):
        read_transfers(p)


@pytest.mark.parametrize("size", range(4, 28))
def test_incomplete_pcapng_file_header(tmp_path, size):
    p = save(tmp_path, section()[:size], "recording.pcapng")
    with pytest.raises(CaptureFormatError, match="beginning of the capture"):
        read_transfers(p)


def damaged_files(packet):
    head = section()
    epb = enhanced(packet)
    bad_trailer = epb[:-4] + struct.pack("<I", 7)
    short_packet = block(6, struct.pack("<IIIII", 0, 0, 0, len(packet) + 8, len(packet) + 8) + packet)
    bad_bom = block(0x0A0D0D0A, struct.pack("<IHHq", 0x12345678, 1, 0, -1))
    return {
        "zero block": head + struct.pack("<III", 6, 0, 0) + epb,
        "small block": head + struct.pack("<II", 6, 4),
        "unaligned block": head + struct.pack("<II", 6, 33) + epb,
        "trailer": head + bad_trailer + epb,
        "short enhanced block": head + block(6, b"\0" * 4) + epb,
        "short interface block": head + block(1, b"\0" * 4) + epb,
        "short simple block": head + block(3, b"") + epb,
        "packet longer than block": head + short_packet + epb,
        "simple packet longer than block": head + simple(packet, original=len(packet) + 20) + epb,
        "option": section(options=struct.pack("<HH", 9, 1)) + epb,
        "byte order": head + bad_bom + epb,
    }


@pytest.mark.parametrize("case", list(damaged_files(b"x" * 64)))
def test_corruption_is_a_clear_error(tmp_path, recording, case):
    _, _, packets = recording
    p = save(tmp_path, damaged_files(packets[-1])[case], "recording.pcapng")
    with pytest.raises(CaptureFormatError) as err:
        read_transfers(p)
    assert "unpack" not in str(err.value)
    msg = capture.empty_capture_message(p)
    assert msg and msg.startswith("Could not read the capture")


@pytest.mark.parametrize("e", ["<", ">"])
@pytest.mark.parametrize("length", [0, 1, 2, 3, 4, 65, 66, 67])
@pytest.mark.parametrize("snaplen", [0, 65535])
def test_simple_packet_padding_removed(tmp_path, e, length, snaplen):
    packet = bytes([0x41]) * length
    p = save(tmp_path, section(e, snaplen) + simple(packet, e=e), "recording.pcapng")
    warnings = []
    assert [x[3] for x in iter_packets(p, warnings=warnings)] == [packet]
    assert not warnings


@pytest.mark.parametrize("e", ["<", ">"])
def test_simple_packet_respects_snaplen_per_section(tmp_path, recording, e):
    _, _, packets = recording
    packet = packets[-1]
    captured = packet[:66]
    data = section(e, 66) + simple(captured, original=len(packet) + 100, e=e)
    data += section("<", 0) + simple(b"abc")
    p = save(tmp_path, data, "recording.pcapng")
    assert [x[3] for x in iter_packets(p)] == [captured, b"abc"]


def test_capture_snaplen_difference_is_not_an_error(tmp_path, recording):
    _, _, packets = recording
    packet = packets[-1][:67]
    data = classic([]) + struct.pack("<IIII", 1, 0, len(packet), len(packet) + 100) + packet
    warnings = []
    p = save(tmp_path, data)
    assert [x[3] for x in iter_packets(p, warnings=warnings)] == [packet]
    assert warnings == []


@pytest.mark.parametrize("labelled", [False, True])
@pytest.mark.parametrize("compressed", [False, True])
def test_cut_off_warning_in_cli_reports_ui_and_mcp(tmp_path, recording, capsys, labelled, compressed):
    cap, marks, packets = recording
    data = classic(packets[:-1]) + b"\0" * 5
    if compressed:
        data = gzip.compress(data)
    p = save(tmp_path, data, "cut.pcap.gz" if compressed else "cut.pcap")
    args = ["-m", str(marks)] if labelled else []
    report = tmp_path / "report.md"
    assert main(["report", str(p), *args, "-o", str(report)]) == 0
    io = capsys.readouterr()
    assert io.err.count(CUT_OFF_WARNING) == 1
    assert report.read_text(encoding="utf-8").count(CUT_OFF_WARNING) == 1

    assert main(["infer", str(p), *args]) == 0
    io = capsys.readouterr()
    assert json.loads(io.out)["capture_warning"] == CUT_OFF_WARNING
    assert io.err.count(CUT_OFF_WARNING) == 1

    driver = tmp_path / "driver.py"
    assert main(["scaffold", str(p), "-m", str(marks), "-o", str(driver)]) == 0
    assert driver.exists()
    assert capsys.readouterr().err.count(CUT_OFF_WARNING) == 1

    assert main(["transfers", str(cap)]) == 0
    assert CUT_OFF_WARNING not in capsys.readouterr().err

    state = UIState()
    try:
        markers = None
        if labelled:
            markers = marks.read_bytes()
        snap = state.analyze_bytes(data, p.name, markers_bytes=markers)
        assert snap["summary"]["capture_warning"] == CUT_OFF_WARNING
        assert CUT_OFF_WARNING in state.export_report()[1]
    finally:
        state.cleanup()

    pytest.importorskip("mcp")
    from usb_rea.mcp_server import build
    app = build()
    mcp_args = {"capture": str(p)}
    if labelled:
        mcp_args["markers"] = str(marks)
    assert CUT_OFF_WARNING in str(asyncio.run(app.call_tool("report", mcp_args)))


@pytest.mark.parametrize("content", [classic([])[:10], section() + block(6, b"1234")], ids=["header", "block"])
def test_damaged_capture_errors_reach_all_interfaces(tmp_path, capsys, content):
    p = save(tmp_path, content, "damaged.pcapng")
    assert main(["report", str(p)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("usb-rea: damaged.pcapng:") and "Traceback" not in err
    assert len(err.strip().splitlines()) == 1

    state = UIState()
    try:
        with pytest.raises(ValueError) as err_ui:
            state.analyze_bytes(content, p.name)
        text = str(err_ui.value)
        assert "damaged.pcapng" in text and ("incomplete" in text or "damaged" in text)
        dest = state._tmpdir / "chosen.pcapng"
        dest.write_bytes(content)
        with pytest.raises(ValueError, match="Could not read"):
            state._run_analysis(dest, p.name, markers_path=None, labels=None, device="1")
    finally:
        state.cleanup()

    pytest.importorskip("mcp")
    from usb_rea.mcp_server import build
    app = build()
    with pytest.raises(Exception) as mcp_err:
        asyncio.run(app.call_tool("report", {"capture": str(p)}))
    assert "damaged.pcapng" in str(mcp_err.value)
    assert "unpack" not in str(mcp_err.value)


def test_only_incomplete_packet_explains_cutoff(tmp_path, recording):
    _, _, packets = recording
    p = save(tmp_path, classic([packets[0]])[:30])
    assert capture._count_packets(p) == (0, 0)
    msg = capture.empty_capture_message(p)
    assert msg and msg.startswith("The end of the capture was cut off")
    assert "Nothing was recorded" not in msg


@pytest.mark.parametrize("fmt", ["pcap", "pcapng"])
@pytest.mark.parametrize("cut_hubs", [(0,), (1,), (0, 1), (2,)])
def test_merge_hubs_preserves_packets_and_warning(tmp_path, recording, fmt, cut_hubs):
    _, _, packets = recording

    def make(pkts):
        if fmt == "pcap":
            return classic(pkts)
        return section() + b"".join(enhanced(p) for p in pkts)

    groups = [packets[:2], packets[2:4], packets[4:6]]
    paths = []
    expected = []
    for i, group in enumerate(groups):
        if i in cut_hubs:
            data = make(group)[:-1]
            expected.extend(group[:-1])
        else:
            data = make(group)
            expected.extend(group)
        paths.append(str(save(tmp_path, data, f"hub{i}")))
    out = tmp_path / "merged.pcapng"
    capture.merge_captures(paths, str(out))
    warnings = []
    read_transfers(out, warnings=warnings)
    assert [x[3] for x in iter_packets(out)] == expected
    assert warnings == [CUT_OFF_WARNING]
    assert capture._count_packets(out)[0] == len(expected)
    assert CUT_OFF_WARNING in render_blind(blind(str(out)), str(out))


@pytest.mark.parametrize("fmt", ["pcap", "pcapng"])
def test_merge_skips_hub_stopped_during_header(tmp_path, recording, fmt):
    _, _, packets = recording
    data = classic(packets) if fmt == "pcap" else section() + b"".join(enhanced(p) for p in packets)
    a = save(tmp_path, data[:2], "a")
    b = save(tmp_path, data, "b")
    c = save(tmp_path, data[:10], "c")
    out = tmp_path / "merged"
    capture.merge_captures([str(a), str(b), str(c)], str(out))
    warnings = []
    assert [x[3] for x in iter_packets(out, warnings=warnings)] == packets
    assert warnings == [CUT_OFF_WARNING]


def test_stop_merged_capture_reports_one_warning(tmp_path, recording, capsys, monkeypatch):
    _, _, packets = recording
    a = save(tmp_path, classic(packets[:3])[:-2], "a")
    b = save(tmp_path, classic(packets[3:6]), "b")
    out = tmp_path / "merged.pcap"
    capture._finish_files({
        "out": str(out),
        "procs": [{"file": str(a), "hub": 1}, {"file": str(b), "hub": 2}],
    })
    assert capture.last_stop_note is None
    assert capture.last_stop_warning == CUT_OFF_WARNING
    assert CUT_OFF_WARNING in capture.last_stop_info

    from usb_rea import capture as capmod
    from usb_rea.pcap import _CLI_CAPTURE_WARNING

    def fake_stop(workdir="."):
        collected = _CLI_CAPTURE_WARNING.get()
        collected.append(CUT_OFF_WARNING)
        return True

    monkeypatch.setattr(capmod, "stop", fake_stop)
    assert main(["capture", "stop"]) == 0
    io = capsys.readouterr()
    assert (io.out + io.err).count(CUT_OFF_WARNING) == 1
