"""Background traffic: status polls / keep-alives the vendor app sends regardless of clicks."""
import pytest

from usb_rea.actions import find_background, segment_by_gaps
from usb_rea.pcap import read_transfers
from usb_rea.pipeline import analyze
from usb_rea.report import render
import json
import struct

from usb_rea.synth import UsbmonWriter, capture_from_messages, device_descriptor, encode, make_capture

LAMP = ["brightness 0%", "brightness 25%", "brightness 50%", "brightness 75%", "brightness 100%",
        "power off", "power on", "hue 0", "hue 120", "hue 240"]


def _same(p, q):
    a = {c.name: [f.describe() for f in c.fields] for c in p.commands}
    b = {c.name: [f.describe() for f in c.fields] for c in q.commands}
    assert a == b


@pytest.mark.parametrize("period", [0.25, 0.7, 2.0])
def test_labels_ignore_status_polls(tmp_path, period):
    clean, m = make_capture(tmp_path / "clean.pcap")
    m.unlink()
    noisy, m = make_capture(tmp_path / "poll.pcap", poll=period)
    m.unlink()
    p = analyze(noisy, labels=LAMP)
    _same(p, analyze(clean, labels=LAMP))
    assert p.commands[0].encode(50) == encode("brightness", 50)
    assert len(p.background) == 1 and p.background[0]["payload"] == "aa 10 00 00 ba"


def test_polls_break_naive_segmentation(tmp_path):
    # without setting polls aside, the pauses between clicks are full of status requests
    cap, m = make_capture(tmp_path / "poll.pcap", poll=0.25)
    m.unlink()
    marks = segment_by_gaps(read_transfers(cap), LAMP)
    labels_with_cmd = [mk["end"] - mk["start"] for mk in marks]
    assert max(labels_with_cmd) > 1.0  # some "action" swallowed several clicks


def test_markers_with_polls_and_control_transport(tmp_path):
    cap, _ = make_capture(tmp_path / "poll.pcap", poll=0.33, transport="control")
    clean, _ = make_capture(tmp_path / "clean.pcap", transport="control")
    p = analyze(cap)
    _same(p, analyze(clean))
    assert p.background and p.background[0]["setup"]
    md = render(p)
    assert "Background traffic (ignored)" in md and "`aa 10 00 00 ba`" in md


def test_constant_apply_packet_is_not_background(tmp_path):
    # write + identical "apply" on every click, clicks at a perfectly steady pace
    msgs = [(f"level {v}", [bytes([0x12, 0x34, v, 0]), bytes([0x12, 0x99, 1, 0])], ("bulk", 2))
            for v in (0, 10, 20, 30, 40, 50)]
    msgs += [(f"mode {v}", bytes([0x30, v]), ("bulk", 2)) for v in (0, 1, 2)]
    cap, m = capture_from_messages(tmp_path / "apply.pcap", msgs, 0x1234, 0x5678)
    assert find_background(read_transfers(cap)) == []
    m.unlink()
    p = analyze(cap, labels=[x[0] for x in msgs])
    c = {c.name: c for c in p.commands}
    assert set(c) == {"level", "mode"} and len(c["level"].steps) == 1
    assert p.background == []


def test_no_polls_no_background(tmp_path):
    cap, _ = make_capture(tmp_path / "fan.pcap", device="fan")
    assert analyze(cap).background == []


@pytest.mark.parametrize("period", [0.25, 0.7])
def test_polls_with_sequence_number(tmp_path, period):
    # status request carries a counter byte, so its checksum changes too: no two copies are equal
    clean, m = make_capture(tmp_path / "clean.pcap")
    m.unlink()
    noisy, m = make_capture(tmp_path / "seq.pcap", poll=period, poll_seq=True)
    m.unlink()
    p = analyze(noisy, labels=LAMP)
    _same(p, analyze(clean, labels=LAMP))
    assert len(p.background) == 1 and p.background[0]["payload"] == "aa 10 ?? 00 ??"
    assert "`aa 10 ?? 00 ??`" in render(p)


def test_value_stepped_by_one_is_not_background(tmp_path):
    # a user clicking "level +1" at a perfectly steady pace looks like a counter; too few to count
    msgs = [(f"level {v}", bytes([0x40, 0x01, v, (0x41 + v) & 0xFF]), ("bulk", 2)) for v in range(7)]
    cap, m = capture_from_messages(tmp_path / "step.pcap", msgs, 0x1234, 0x5678)
    assert find_background(read_transfers(cap)) == []


def test_poll_cycle_of_several_queries(tmp_path):
    # once a second the app asks three questions back to back (connected?, charging?, battery),
    # each one answered 10 ms later; none of them is ever sent on its own
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x1234, 0x5678)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    marks, levels = [], (90, 60, 35, 80, 20, 55, 100, 45, 70, 25, 95, 50)
    for k in range(12):
        t += 1.0
        marks.append({"label": f"seen battery {levels[k]}", "start": t + 0.1, "end": t + 0.1})
        for i, (q, v) in enumerate(((0x03, 2), (0x0C, 0), (0x0B, levels[k]))):
            w.out(t + 0.02 * i, 0x04, bytes([0x21, 0xBB, q]) + bytes(5), xtype=1)
            w.in_(t + 0.02 * i + 0.01, 0x84, bytes([0x21, 0xBB, q, v]) + bytes(4))
    cap = tmp_path / "cycle.pcap"
    w.save(cap)
    (tmp_path / "cycle.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")
    bg = find_background(read_transfers(cap))
    assert sorted(b["data"][2] for b in bg) == [0x03, 0x0B, 0x0C]
    p = analyze(cap)
    assert [x.source for x in p.responses] == ["background"] * 3
    bat = next(x for x in p.responses if x.query_payload.startswith("21 bb 0b"))
    assert [f.name for f in bat.fields if f.offset == 3] == ["battery"]


def test_capped_level_repeated_at_a_steady_pace_is_not_background(tmp_path):
    # a volume the device caps at 100: 100, 110, 120 and 128 all send the same message, one click
    # apart. Before, those four copies were a "poll every 1.5 s" and the four actions lost their data
    levels = (0, 20, 100, 110, 120, 128, 40, 60, 80, 90)
    msgs = [(f"volume {v}", bytes([0x07, 0x1A, min(v, 100), 0]), ("interrupt", 4)) for v in levels]
    cap, m = capture_from_messages(tmp_path / "cap.pcap", msgs, 0x1234, 0x5678)
    assert len(find_background(read_transfers(cap))) == 1   # without markers it still looks like one
    p = analyze(cap)
    assert p.background == []
    c = p.commands[0]
    assert c.name == "volume" and c.fields[2].cap == 100
    assert all(c.encode(v)[2] == min(v, 100) for v in range(256))


def test_fixed_first_packet_at_a_steady_pace_is_not_background(tmp_path):
    # every lights change opens with the same packet and the app waits 200 ms before the next one.
    # Clicked once every 1.5 s, the opening and closing packets were lone "polls" and every action
    # lost them
    def lights(v):
        return [bytes([0xFF, 0x02, 0, 0]), bytes([0xFF, 0x04, v, v]), bytes([0xFF, 0x01, 0, 0])]
    msgs = [(f"lights {v}", lights(v), ("interrupt", 4)) for v in (0, 255, 0, 255, 128)]
    msgs += [(f"volume {v}", bytes([0x07, 0x1A, v, 0]), ("interrupt", 4)) for v in (0, 30, 60, 90)]
    cap, m = capture_from_messages(tmp_path / "step.pcap", msgs, 0x1234, 0x5678, gap=0.2)
    assert len(find_background(read_transfers(cap))) == 2   # without markers, first and last look like polls
    p = analyze(cap)
    assert p.background == []
    c = {x.name: x for x in p.commands}
    assert len(c["lights"].steps) == 2
    assert all(c["lights"].encode_all(v) == lights(v) for v in (0, 7, 200, 255))


def test_padded_hid_poll_with_shared_counter_and_mid_checksum(tmp_path):
    # Two 64-byte zero-padded HID polls sharing a single +1 transaction counter (byte 11)
    # with a checksum at byte 13 (not byte 63), sent together in one poll cycle alongside commands
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x054C, 0x0EBF)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    tid = 2

    def pkt(eid, extra=b""):
        nonlocal tid
        b = bytearray(64)
        b[0:6] = bytes([0x02, 12 + len(extra), 0x01, 0x00, 0xFC, 8 + len(extra)])
        b[6:11] = bytes([0x96, 0xC3, 0x41, eid, 0x02 if extra else 0x01])
        b[11] = tid & 0xFF
        for i, v in enumerate(extra):
            b[13 + i] = v
        b[13 + len(extra)] = sum(b[6:13 + len(extra)]) & 0xFF
        tid += 1
        return bytes(b)

    for k in range(10):
        t += 1.0
        w.out(t, 0x02, pkt(0x04), xtype=1)
        w.out(t + 0.02, 0x02, pkt(0x22), xtype=1)
        if k < 4:
            w.out(t + 0.4, 0x02, pkt(0x23, bytes([k * 10, 0xFF])), xtype=1)

    cap = tmp_path / "shared_seq.pcap"
    w.save(cap)
    bg = find_background(read_transfers(cap))
    assert sorted(b["data"][9] for b in bg) == [0x04, 0x22]
    assert all(b["mask"] == [11, 13] and b["count"] == 10 for b in bg)


def test_repeated_channel_burst_is_not_a_counter_poll(tmp_path):
    # Gigabyte RGB Fusion 2.0 reset: cc 20 00, cc 21 00, ... cc 27 00 (one per LED channel), the same
    # run every time. Byte 1 counts up by one inside a run, which looks like a poll's sequence number.
    w = UsbmonWriter()
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x048D, 0x5702)
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", bytes(desc))
    setup = bytes([0x21, 0x09, 0xCC, 0x03, 0x00, 0x00]) + struct.pack("<H", 64)
    marks, t = [], 1.0
    for k, level in enumerate((10, 20, 30, 40, 50, 60)):
        if k % 2 == 0:
            marks.append({"start": t, "end": t + 0.5, "label": f"brightness {level}"})
            w.control_out(t + 0.05, setup, bytes([0xCC, 0x30, level]).ljust(64, b"\0"))
        else:
            marks.append({"start": t, "end": t + 0.5, "label": "reset"})
            for c in range(8):
                w.control_out(t + 0.05 + 0.01 * c, setup, bytes([0xCC, 0x20 + c, 0]).ljust(64, b"\0"))
        t += 1.3
    cap = tmp_path / "burst.pcap"
    w.save(cap)
    (tmp_path / "burst.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")
    p = analyze(cap)
    assert p.background == []
    reset = {c.name: c for c in p.commands}["reset"]
    assert len(reset.steps) == 7

def test_multivalue_command_fixed_step_not_background():
    """A fixed commit packet at the end of a multi-value command (e.g. 'pulse 255 0 0') must not be
    dropped as a background poll when the user clicks at a steady pace."""
    from usb_rea.actions import find_background
    from usb_rea.model import Transfer

    transfers, marks = [], []
    t, f = 1.0, 1
    for r, g, b in [(255, 0, 0), (0, 255, 0), (0, 0, 255), (100, 200, 50)]:
        marks.append({"label": f"pulse {r} {g} {b}", "start": t, "end": t + 0.3})
        transfers.append(Transfer(f, t + 0.005, 1, 1, 0x01, 3, None, bytes([0x56, 0x01, r, g, b]))); f += 1
        transfers.append(Transfer(f, t + 0.023, 1, 1, 0x01, 3, None, bytes([0x53, 0x37]))); f += 1
        transfers.append(Transfer(f, t + 0.041, 1, 1, 0x01, 3, None, bytes([0x52, 0x01]))); f += 1
        t += 0.36

    bg = find_background(transfers, marks=marks)
    assert [b["payload"] for b in bg] == []

def test_poll_reused_inside_read_modify_write_command():
    """A status poll that is also sent inside read-modify-write commands (e.g. ASUS Ryujin
    0xec 0x9a before 0xec 0x1a) must still be recovered from its outside-action copies, without
    breaking the other polls in the same status cycle or stripping the in-action copy."""
    from usb_rea.actions import find_background
    from usb_rea.model import Transfer

    transfers, marks = [], []
    t, f = 1.0, 1

    def pad(b):
        return bytes(b).ljust(65, b"\x00")

    for k, val in enumerate([30, 50, 70, 90, 100]):
        # periodic 2-query status sweep outside actions
        transfers.append(Transfer(f, t, 1, 1, 0x02, 1, None, pad([0xEC, 0x9A]))); f += 1
        transfers.append(Transfer(f, t + 0.02, 1, 1, 0x02, 1, None, pad([0xEC, 0x99]))); f += 1
        t += 0.9
        # read-modify-write action reuses 0xec 0x9a right before writing 0xec 0x1a
        start = t
        transfers.append(Transfer(f, t + 0.05, 1, 1, 0x02, 1, None, pad([0xEC, 0x9A]))); f += 1
        transfers.append(Transfer(f, t + 0.07, 1, 1, 0x02, 1, None, pad([0xEC, 0x1A, 0x00, val, 45]))); f += 1
        marks.append({"label": f"pump {val}", "start": start, "end": t + 0.12})
        t += 0.9

    bg = find_background(transfers, marks=marks)
    assert sorted(b["data"][1] for b in bg) == [0x99, 0x9A]
    by_cmd = {b["data"][1]: b for b in bg}
    # only the 5 outside-action copies of 0x9a are claimed as background; the 5 inside-action copies stay
    assert by_cmd[0x9A]["count"] == 5
    assert by_cmd[0x99]["count"] == 5
