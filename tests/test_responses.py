"""Device replies: pairing queries with the IN data that answers them, and decoding it."""
import importlib.util
import json
import random
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import (FAN_ACTIONS, UsbmonWriter, capture_from_messages, device_descriptor, encode_fan,
                           fan_reply, fan_status, make_capture)


def _by(p):
    return {r.query: r for r in p.responses}


def _roles(r):
    return {f.offset: f for f in r.fields}


@pytest.mark.parametrize("period,transport", [(0.25, "bulk"), (0.7, "bulk"), (0.5, "control")])
def test_fan_status_poll_reply(tmp_path, period, transport):
    cap, _ = make_capture(tmp_path / "fan.pcap", device="fan", poll=period, transport=transport)
    p = analyze(cap)
    r = _by(p)["poll 1"]
    assert r.source == "background" and r.answered == r.queries == p.background[0]["count"]
    f = _roles(r)
    assert f[0].kind == "const" and f[0].const == 0xA5
    assert f[1].kind == "echo" and f[1].echo == 2 and f[1].const == 0x40        # echoed command id
    assert f[2].kind == "reading" and (f[2].width, f[2].endian) == (2, "le")    # current RPM
    assert 988 - 200 <= f[2].limits[0] and f[2].limits[1] <= 4012
    assert f[4].kind == "reading" and f[4].width == 1 and 35 <= f[4].limits[0] <= f[4].limits[1] <= 45
    assert f[6].kind == "checksum" and f[6].algo == "sum8" and f[6].covers == (0, 6)
    assert r.explained == 4 and any("no label to explain" in n for n in r.notes)


def test_poll_replies_also_with_labels(tmp_path):
    cap, m = make_capture(tmp_path / "fan.pcap", device="fan", poll=0.25)
    m.unlink()
    p = analyze(cap, labels=FAN_ACTIONS)
    assert [c.name for c in p.commands] == ["fan", "color", "mode"]
    assert _roles(_by(p)["poll 1"])[2].kind == "reading"


def test_command_reply_fitted_to_label(tmp_path):
    cap, _ = make_capture(tmp_path / "fan.pcap", device="fan")
    r = _by(analyze(cap))
    f = _roles(r["fan"])
    assert f[1].kind == "echo" and f[1].const == 0x10 and f[1].echo == 2
    assert f[2].kind == "echo" and f[2].echo == 1 and f[2].const is None    # sequence number echoed
    assert f[3].kind == "value" and (f[3].width, f[3].endian, f[3].scale, f[3].bias) == (2, "le", 1.0, 0.0)
    assert f[5].kind == "checksum" and f[5].covers == (0, 5)
    assert _roles(r["mode"])[3].kind == "echo" and _roles(r["mode"])[3].echo == 3
    assert [s[0] for s in r["fan"].samples] == ["fan 800", "fan 1200", "fan 2650", "fan 4000"]


def test_poll_between_command_and_its_reply(tmp_path):
    # at 0.25 s the synthetic polls land a few ms before or after every click: replies must not swap
    cap, _ = make_capture(tmp_path / "lamp.pcap", poll=0.25)
    r = _by(analyze(cap))
    for name, cmd in (("brightness", 1), ("power", 2), ("hue", 3)):
        f = _roles(r[name])[1]
        assert (f.kind, f.const, f.echo) == ("echo", cmd, 1)
    assert _roles(r["poll 1"])[1].const == 0x10


def test_sequence_poll_reply_echoes_counter(tmp_path):
    cap, _ = make_capture(tmp_path / "seq.pcap", poll=0.7, poll_seq=True)
    p = analyze(cap)
    r = _by(p)["poll 1"]
    f = _roles(r)
    assert f[2].kind == "echo" and f[2].echo == 2
    assert r.query_payload == "aa 10 ?? 00 ??"
    kinds = {x.offset: x.kind for x in r.request.fields}
    assert kinds[2] == "counter" and kinds[4] == "checksum"


def _getreport_capture(path, labelled_noise=True):
    """Commands 'level N' (bulk OUT) answered with an ACK whose last byte is random, plus a
    GET_REPORT(Input, id 3) every 0.4 s answered with 03 <temp> 00."""
    rnd = random.Random(3)
    w = UsbmonWriter()
    t = 1_760_000_000.0
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), device_descriptor())
    t += 0.5
    marks, temp = [], 30
    for v in (0, 10, 20, 30, 40, 50):
        w.out(t + 0.3, 0x02, bytes([0x40, v, 0x00]))
        w.in_(t + 0.305, 0x82, bytes([0x41, rnd.randrange(256)]))
        marks.append({"label": f"level {v}", "start": t, "end": t + 1.0})
        t += 1.5
    tp = 1_760_000_000.2
    while tp < t:
        temp = min(40, max(25, temp + rnd.choice((-1, 0, 1))))
        w.control_in(tp, bytes([0xA1, 0x01, 0x03, 0x01, 0, 0, 3, 0]), bytes([0x03, temp, 0x00]))
        tp += 0.4
    w.save(path)
    path.with_suffix(".pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def test_get_report_and_unexplained_reply_bytes(tmp_path):
    p = analyze(_getreport_capture(tmp_path / "gr.pcap"))
    r = _by(p)
    g = r["GET_REPORT Input 0x03"]
    assert g.source == "control read" and g.answered == g.queries > 10
    f = _roles(g)
    assert f[0].const == 3 and f[1].kind == "reading" and 25 <= f[1].limits[0] and f[2].const == 0
    lv = _roles(r["level"])
    assert lv[0].const == 0x41 and lv[1].kind == "reading"
    assert any("do not follow the action values" in n for n in r["level"].notes)
    md = render(p)
    assert "## Device responses" in md and "Reply to `GET_REPORT Input 0x03` (control read)" in md
    assert f"| level 10 | {r['level'].samples[1][1]} |" in md


def _read_back_capture(path):
    """Commands 'level N' (bulk OUT), plus a feature report 03 01 written every 0.4 s that the app
    then reads back twice with GET_REPORT(Feature, id 3), 5 and 55 ms later: 03 <temp> 00."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), device_descriptor())
    t += 0.5
    marks = []
    for v in (0, 10, 20, 30, 40, 50):
        w.out(t + 0.3, 0x02, bytes([0x40, v, 0x00]))
        marks.append({"label": f"level {v}", "start": t, "end": t + 1.0})
        t += 1.5
    tp, k = 1_760_000_000.2, 0
    while tp < t:
        temp, k = 25 + k * 7 % 16, k + 1
        w.control_out(tp, bytes([0x21, 0x09, 0x03, 0x03, 0, 0, 2, 0]), bytes([0x03, 0x01]))
        for dt in (0.005, 0.055):
            w.control_in(tp + dt, bytes([0xA1, 0x01, 0x03, 0x03, 0, 0, 3, 0]), bytes([0x03, temp, 0x00]))
        tp += 0.4
    w.save(path)
    path.with_suffix(".pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def test_control_read_after_a_poll_is_its_reply(tmp_path):
    # the feature report poll gets no IN transfer of its own; the app reads the report back after
    # it. Before, the read was a reply on its own, and the driver read the report without sending
    # the poll first
    p = analyze(_read_back_capture(tmp_path / "rb.pcap"))
    (r,) = p.responses
    assert r.query == "poll 1" and r.source == "background" and r.request is not None
    assert r.reply_setup == bytes([0xA1, 0x01, 0x03, 0x03, 0, 0, 3, 0]) and r.answered == r.queries > 10
    f = _roles(r)
    assert f[0].const == 3 and f[1].kind == "reading" and f[2].const == 0
    md = render(p)
    assert "Reply to `poll 1` (background poll)" in md and "setup `a1 01 03 03 00 00 03 00`" in md
    assert json.loads(json.dumps(p.to_dict()))["responses"][0]["reply_setup"] == "a101030300000300"
    path = tmp_path / "rb_driver.py"
    path.write_text(generate(p), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict("sys.modules", {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("rb_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    dev.ctrl_transfer.side_effect = lambda bm, *a: bytes([0x03, 33, 0x00]) if bm & 0x80 else 2
    out = mod.Device(dev, handshake=False).query_poll_1()
    assert out["ok"]
    calls = [c.args[:4] for c in dev.ctrl_transfer.call_args_list]
    assert calls == [(0x21, 0x09, 0x0303, 0), (0xA1, 0x01, 0x0303, 0)]


def test_no_replies_no_section(tmp_path):
    msgs = [(f"level {v}", bytes([0x12, v]), ("bulk", 2)) for v in (0, 10, 20, 30)]
    cap, _ = capture_from_messages(tmp_path / "quiet.pcap", msgs, 0x1234, 0x5678)
    p = analyze(cap)
    assert p.responses == [] and "Device responses" not in render(p)


def test_json_output(tmp_path):
    cap, _ = make_capture(tmp_path / "fan.pcap", device="fan", poll=0.5)
    d = json.loads(json.dumps(analyze(cap).to_dict(), default=str))
    poll = next(r for r in d["responses"] if r["query"] == "poll 1")
    assert poll["request"]["setup"] is None and poll["fields"][2]["kind"] == "reading"


def _driver(tmp_path, proto):
    path = tmp_path / "drv.py"
    path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("drv_resp", path)
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    return drv


def test_driver_query_methods(tmp_path):
    cap, _ = make_capture(tmp_path / "fan.pcap", device="fan", poll=0.5)
    drv = _driver(tmp_path, analyze(cap))
    sent, replies = [], []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append(bytes(data)) or len(data)
    fake.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    d = drv.Device(fake)

    replies.append(fan_status(1834, 41))
    out = d.query_poll_1()
    assert out["ok"] and out["checksum_ok"] and out["reading_2"] == 1834 and out["reading_4"] == 41
    assert sent[-1] == bytes.fromhex("5a00400000001921")

    replies.append(fan_reply(encode_fan("fan", [1500], d.seq + 1), [1500]))
    out = d.query_fan(1500)
    assert out["ok"] and out["fan"] == 1500.0
    assert sent[-1] == encode_fan("fan", [1500], d.seq)

    bad = bytearray(fan_status(900, 39))
    bad[-1] ^= 0xFF
    replies.append(bytes(bad))
    assert d.query_poll_1()["checksum_ok"] is False


def test_driver_control_read(tmp_path):
    drv = _driver(tmp_path, analyze(_getreport_capture(tmp_path / "gr.pcap")))
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.ctrl_transfer.return_value = bytes([3, 33, 0])
    out = drv.Device(fake).query_get_report_input_0x03()
    fake.ctrl_transfer.assert_called_with(0xA1, 1, 0x0103, 0, 3, 1000)
    assert out == {"raw": "03 21 00", "ok": True, "reading_1": 33}


def test_poll_reply_after_writes_that_get_none(tmp_path):
    # HID settings written with SET_REPORT get no IN data back. When the app's battery poll comes
    # after such writes with no IN in between, the writes and the poll form one run with a single
    # reply. That run used to be skipped, so the poll had no replies and the reading was lost
    w = UsbmonWriter()
    t = 1_760_000_000.0
    marks = []
    setrep = lambda d: bytes([0x21, 0x09, 0x06, 0x02, 0x05, 0x00, len(d), 0])
    battery = [90, 88, 85, 85, 81, 80]
    for i, v in enumerate([10, 30, 50, 70, 90, 20]):
        cmd, save = bytes([0x06, 0x51, v, 0x00]), bytes([0x06, 0x09, 0x00, 0x00])
        marks.append({"label": f"timeout {v}", "start": t, "end": t + 0.5})
        w.control_out(t + 0.1, setrep(cmd), cmd)
        w.control_out(t + 0.12, setrep(save), save)
        w.control_out(t + 0.7, setrep(b"\x06\x18"), b"\x06\x18")
        w.in_(t + 0.72, 0x84, bytes([0x06, 0x18, battery[i], 0, 0, 0, 0, 0]))
        if i % 2 == 0:
            marks.append({"label": f"seen battery {battery[i]}", "start": t + 0.8, "end": t + 0.8})
        t += 1.0
    cap = tmp_path / "poll.pcap"
    w.save(cap)
    (tmp_path / "poll.pcap.actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    p = analyze(cap)
    r = _by(p)["poll 1"]
    assert r.answered == r.queries == 6
    f = _roles(r)[2]
    assert f.name == "battery" and (f.scale, f.bias) == (1.0, 0.0)
    assert len(p.commands[0].steps) == 1   # the save after each write stays part of the command


def _poll_capture(path, replies, marks=()):
    """A status query once a second and its 8-byte reply; nothing else. marks: (reply index, label)."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), device_descriptor())
    for i, rep in enumerate(replies):
        w.out(t + 1 + i, 0x01, bytes([0x00, 0x20]), xtype=1)
        w.in_(t + 1.01 + i, 0x81, rep)
    w.save(path)
    t0 = t + 1.1
    Path(str(path) + ".actions.json").write_text(json.dumps(
        [{"label": label, "start": t0 + i, "end": t0 + i} for i, label in marks]), encoding="utf-8")
    return path


def test_flag_byte_is_not_the_top_of_a_16_bit_reading(tmp_path):
    # a battery level next to a charging flag (0 or 1). The level plus 256 while charging changes more
    # smoothly than the other byte order, but it never carries: two readings, not one u16
    reps = []
    for k in range(24):
        level, charging = 154 - 4 * (k // 2) - (k % 2), int(k // 8 == 1)
        reps.append(bytes([0xC0, level, charging, 0, 0, 0, 0, 0]))
    r = analyze(_poll_capture(tmp_path / "flag.pcap", reps)).responses[0]
    f = _roles(r)
    assert f[1].kind == f[2].kind == "reading" and f[1].width == f[2].width == 1
    assert (f[1].limits, f[2].limits) == ((109, 154), (0, 1))


def test_16_bit_reading_near_256_still_joined(tmp_path):
    # the high byte is only ever 0 or 1 here too, but the low byte wraps when it steps
    vals = [246 + (k * 7) % 23 for k in range(24)]
    reps = [bytes([0xC0]) + v.to_bytes(2, "little") + bytes(5) for v in vals]
    r = analyze(_poll_capture(tmp_path / "u16.pcap", reps)).responses[0]
    f = _roles(r)
    assert f[1].kind == "reading" and (f[1].width, f[1].endian) == (2, "le")
    assert f[1].limits == (min(vals), max(vals))


def test_flag_that_splits_the_levels_is_not_a_reading(tmp_path):
    # the battery byte is 100 + 0.54 * percent, and a flag byte beside it is 1 only below 50 %.
    # A rounded line through the flag's two raw values put its step between 61 and 48, so 'battery'
    # fitted both bytes and was left unnamed
    shown = [100, 92, 87, 74, 61, 48, 37]
    reps, marks = [], []
    for i, pct in enumerate(x for x in shown for _ in range(3)):
        reps.append(bytes([0xC0, 100 + pct * 54 // 100, int(pct < 50), 0, 0, 0, 0, 0]))
        if i % 3 == 1:
            marks.append((i, f"seen battery {pct}"))
    r = analyze(_poll_capture(tmp_path / "split.pcap", reps, marks)).responses[0]
    f = _roles(r)
    assert f[1].name == "battery" and f[2].name is None


def _chat_capture(path, shown):
    # a dial byte 0..19 and the percentage the app showed for it
    order = [19, 3, 11, 7, 15, 0, 9, 17, 5, 13, 1, 18, 8]
    reps, marks = [], []
    for i, raw in enumerate(x for x in order for _ in range(2)):
        reps.append(bytes([0xC0, raw, 0, 0, 0, 0, 0, 0]))
        if i % 2 == 1:
            marks.append((i, f"seen chat {shown(raw)}"))
    return _poll_capture(path, reps, marks)


def test_reading_the_app_floors_is_a_whole_number_division(tmp_path):
    # the app shows raw * 100 // 19 (C's map()). A rounded line was within one of that, but off by
    # one for 8 of the 20 steps
    p = analyze(_chat_capture(tmp_path / "floor.pcap", lambda raw: raw * 100 // 19))
    f = _roles(p.responses[0])[1]
    assert f.name == "chat" and f.ratio == (100, 19) and f.bias == 0
    assert "chat = raw * 100 // 19" in f.describe()
    assert "`raw * 100 // 19` (whole numbers, the fraction dropped)" in render(p)
    drv = _driver(tmp_path, p)
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    replies = [bytes([0xC0, raw, 0, 0, 0, 0, 0, 0]) for raw in range(20)]
    fake.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    d = drv.Device(fake, handshake=False)
    assert [d.query_poll_1()["chat"] for _ in range(20)] == [raw * 100 // 19 for raw in range(20)]


def test_reading_the_app_rounds_keeps_a_line(tmp_path):
    # the same dial where the app rounds: a whole-number division may fit too, but the line is exact
    p = analyze(_chat_capture(tmp_path / "round.pcap", lambda raw: round(raw * 100 / 19)))
    f = _roles(p.responses[0])[1]
    assert f.name == "chat" and f.ratio is None
    assert all(round((raw - f.bias) / f.scale) == round(raw * 100 / 19) for raw in range(20))


def test_fit_floor_needs_one_answer():
    from usb_rea.responses import _fit_floor
    raws = [100, 113, 126, 140, 154]
    assert _fit_floor(raws, [(r - 100) * 100 // 54 for r in raws]) == (100, 100, 54)
    # three far apart levels of a slow reading: many divisions fit, so none is taken
    assert _fit_floor([0, 50, 100, 150, 200], [0, 1, 2, 3, 4]) is None
    assert _fit_floor([1, 2, 3], [5, 10, 15]) is None


def test_absent_found_in_multi_value_status_byte(tmp_path):
    # status byte 2 is 01 offline, 02 charging, 08 online; byte 1 is battery 0..8 -> raw * 100 // 8
    # Before, find_absent required exactly one non-absent value in the byte, so it missed byte 2
    rows = [
        (8, 0x08, 100, "off"), (6, 0x08, 75, "off"), (4, 0x08, 50, "off"), (2, 0x08, 25, "off"),
        (0, 0x01, None, None), (0, 0x01, None, None), (0, 0x01, None, None),
        (3, 0x02, 37, "on"), (5, 0x02, 62, "on"), (7, 0x02, 87, "on"), (8, 0x02, 100, "on"),
    ]
    reps, marks = [], []
    for i, (bat, st, pct, chg) in enumerate(rows):
        reps.append(bytes([0xC0, bat, st, 0, 0, 0, 0, 0]))
        if pct is None:
            marks.append((i, "seen battery unavailable"))
        else:
            marks.append((i, f"seen battery {pct}"))
            marks.append((i, f"seen charging {chg}"))
    p = analyze(_poll_capture(tmp_path / "status_absent.pcap", reps, marks))
    r = p.responses[0]
    assert r.absent and (r.absent["offset"], r.absent["value"], r.absent["count"]) == (2, 0x01, 3)
    f = _roles(r)
    assert f[1].name == "battery" and f[1].ratio == (100, 8)
    assert f[2].name == "charging" and (f[2].bit_offset, f[2].bit_width) == (1, 1)
    drv = _driver(tmp_path, p)
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.read.side_effect = [bytes([0xC0, 0, 0x01, 0, 0, 0, 0, 0]),
                             bytes([0xC0, 6, 0x02, 0, 0, 0, 0, 0]),
                             bytes([0xC0, 6, 0x08, 0, 0, 0, 0, 0])]
    d = drv.Device(fake, handshake=False)
    off, chg, on = d.query_poll_1(), d.query_poll_1(), d.query_poll_1()
    assert off["absent"] == "battery unavailable" and off["battery"] is None and off["charging"] is None
    assert (chg["battery"], chg["charging"]) == (75, True) and "absent" not in chg
    assert (on["battery"], on["charging"]) == (75, False) and "absent" not in on


def test_absent_multi_value_status_byte_without_charging_markers(tmp_path):
    # same multi-value status byte even when only battery markers are recorded (battery overlaps across 02 and 08)
    rows = [
        (8, 0x08, 100), (6, 0x08, 75), (4, 0x08, 50), (2, 0x08, 25),
        (0, 0x01, None), (0, 0x01, None), (0, 0x01, None),
        (3, 0x02, 37), (5, 0x02, 62), (7, 0x02, 87),
    ]
    reps, marks = [], []
    for i, (bat, st, pct) in enumerate(rows):
        reps.append(bytes([0xC0, bat, st, 0, 0, 0, 0, 0]))
        marks.append((i, "seen battery unavailable" if pct is None else f"seen battery {pct}"))
    p = analyze(_poll_capture(tmp_path / "status_absent_only_bat.pcap", reps, marks))
    r = p.responses[0]
    assert r.absent and (r.absent["offset"], r.absent["value"], r.absent["count"]) == (2, 0x01, 3)
    assert _roles(r)[1].name == "battery" and _roles(r)[1].ratio == (100, 8)


def test_absent_does_not_mistake_16bit_high_byte_for_status(tmp_path):
    # pure low-voltage 'unavailable' (no offline message): high byte is 0x0b when low and 0x0c..0x0e
    # when normal, which is monotone with battery and must stay a blank cut rather than absent
    volts = [
        (3000, None), (3050, None), (3060, None),
        (3150, 0), (3200, 10), (3300, 30), (3400, 50), (3500, 70), (3600, 90), (3650, 100),
    ]
    reps, marks = [], []
    for i, (mv, pct) in enumerate(volts):
        reps.append(bytes([0xC0, mv >> 8, mv & 0xFF, 0, 0, 0, 0, 0]))
        marks.append((i, "seen battery unavailable" if pct is None else f"seen battery {pct}"))
    p = analyze(_poll_capture(tmp_path / "low_volt_only.pcap", reps, marks))
    r = p.responses[0]
    assert r.absent is None
    f = _roles(r)[1]
    assert f.name == "battery" and (f.width, f.endian) == (2, "be") and f.blank == (3150, None, "unavailable")


def test_shared_channel_counter_across_interleaved_commands_and_polls(tmp_path):
    import struct
    # Commands and polls share one +1 transaction counter on EP 0x02, interleaved irregularly:
    # neither the command stream nor a single poll stream steps by a constant on its own, yet
    # both recover counter (+1) and the inner sum8 checksum.
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x054C, 0x0EBF)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    tid = 2
    marks = []

    def cmd_pkt(eid, etype, extra=b""):
        nonlocal tid
        b = bytearray(20)
        b[0:6] = bytes([0x02, 12 + len(extra), 0x01, 0x00, 0xFC, 8 + len(extra)])
        b[6:11] = bytes([0x96, 0xC3, 0x41, eid, etype])
        b[11] = tid & 0xFF
        for i, v in enumerate(extra):
            b[13 + i] = v
        b[13 + len(extra)] = sum(b[6:13 + len(extra)]) & 0xFF
        tid += 1
        return bytes(b)

    def rep_pkt(eid, etype, req_tid, extra=b""):
        b = bytearray(20)
        b[0:6] = bytes([0x02, 12 + len(extra), 0x04, 0xFF, 9 + len(extra), 0x00])
        b[6:11] = bytes([0x96, 0xC3, 0x14, eid, etype])
        b[11] = req_tid & 0xFF
        for i, v in enumerate(extra):
            b[13 + i] = v
        b[13 + len(extra)] = sum(b[5:13 + len(extra)]) & 0xFF
        return bytes(b)

    # Irregular schedule: some poll cycles have 0 commands, some have 1, some have 2
    schedule = {
        0: [("gain", 0, 0x23)],
        1: [("gain", 20, 0x23), ("gain", 40, 0x23)],
        3: [("gain", 60, 0x23)],
        5: [("gain", 80, 0x23)],
        7: [("boost", 10, 0x24), ("boost", 30, 0x24)],
        9: [("boost", 50, 0x24)],
    }
    for k in range(10):
        for j, (name, val, eid) in enumerate(schedule.get(k, [])):
            ct = t + 0.2 * j
            marks.append({"label": f"{name} {val}", "start": ct, "end": ct + 0.15})
            req_tid = tid
            w.out(ct + 0.05, 0x02, cmd_pkt(eid, 0x02, bytes([val, 0xFF])), xtype=1)
            w.in_(ct + 0.06, 0x82, rep_pkt(eid, 0x20, req_tid, bytes([val, 0xFF])))
        pt = t + 0.6
        req_tid = tid
        w.out(pt, 0x02, cmd_pkt(0x04, 0x01), xtype=1)
        w.in_(pt + 0.01, 0x82, rep_pkt(0x04, 0x10, req_tid, bytes([10 * (k + 1)])))
        marks.append({"label": f"seen battery {10 * (k + 1)}", "start": pt + 0.05, "end": pt + 0.05})
        t += 1.0

    cap = tmp_path / "shared_counter.pcap"
    w.save(cap)
    Path(str(cap) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    p = analyze(cap)
    gain = {c.name: c for c in p.commands}["gain"]
    gf = {f.offset: f for f in gain.fields}
    assert gf[11].kind == "counter" and gf[11].step == 1
    assert gf[15].kind == "checksum" and gf[15].algo == "sum8" and gf[15].covers == (6, 15)
    poll = next(r for r in p.responses if r.source == "background")
    pf = {f.offset: f for f in poll.request.fields}
    assert pf[11].kind == "counter" and pf[11].step == 1
    assert pf[13].kind == "checksum" and pf[13].algo == "sum8" and pf[13].covers == (6, 13)


def test_shorter_absent_reply_and_skip_unrelated_in(tmp_path):
    """A shorter offline/error reply (7 bytes vs 8-byte online reply) is paired and recognized as
    absent, and unrelated short IN events arriving before replies set skip_other so the generated
    driver skips them."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = (0x1395).to_bytes(2, "little") + (0x009A).to_bytes(2, "little")
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []
    seq = [
        (85, None),
        (80, bytes.fromhex("04 e9 00")),
        (65, None),
        (40, bytes.fromhex("04 e8 00")),
        (20, None),
        (None, None),
        (None, bytes.fromhex("04 e9 00")),
        (None, None),
        (95, None),
        (50, None),
    ]
    for pct, unsol in seq:
        t += 1.0
        w.out(t, 0x02, bytes.fromhex("01 9c fc 00"), xtype=3)
        if unsol:
            w.in_(t + 0.005, 0x82, unsol, xtype=3)
        if pct is None:
            w.in_(t + 0.015, 0x82, bytes.fromhex("04 0e 04 01 9c fc 0c"), xtype=3)
            marks.append({"label": "seen battery unavailable", "start": t + 0.02, "end": t + 0.02})
        else:
            w.in_(t + 0.015, 0x82, bytes([0x04, 0x0E, 0x05, 0x01, 0x9C, 0xFC, 0x00, pct]), xtype=3)
            marks.append({"label": f"seen battery {pct}", "start": t + 0.02, "end": t + 0.02})
    cap = tmp_path / "short_absent.pcap"
    w.save(cap)
    Path(str(cap) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")

    p = analyze(cap)
    poll = next(r for r in p.responses if r.source == "background")
    assert poll.answered == len(seq)
    assert poll.absent is not None
    assert poll.absent["length"] == 7
    assert poll.absent["count"] == 3
    assert poll.skip_other is True
    bat = next(f for f in poll.fields if f.name == "battery")
    assert bat.offset == 7 and bat.scale == 1.0 and bat.bias == 0.0

    drv = _driver(tmp_path, p)
    replies = [
        bytes.fromhex("04 e9 00"),
        bytes.fromhex("04 0e 05 01 9c fc 00 4b"),
        bytes.fromhex("04 e8 00"),
        bytes.fromhex("04 0e 04 01 9c fc 0c"),
    ]
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.return_value = 4
    fake.read.side_effect = lambda ep, n, timeout: replies.pop(0)
    d = drv.Device(fake)
    r1 = d.query_poll_1()
    assert r1["ok"] is True and r1["battery"] == 75
    r2 = d.query_poll_1()
    assert r2["ok"] is True and r2["battery"] is None and r2["absent"] == "battery unavailable"


def test_hid_replies_over_64_bytes_and_bulk_cap(tmp_path):
    """65-byte HID GET_REPORT replies (1-byte report ID + 64-byte payload) and 258-byte unsolicited
    interrupt IN status reports are paired/decoded, while 512-byte bulk IN transfers stay excluded."""
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = (0x0CF2).to_bytes(2, "little") + (0xA100).to_bytes(2, "little")
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    marks = []

    # 65-byte GET_REPORT Input 0xE0 replies with a big-endian RPM reading at bytes 1-2
    for rpm in (1200, 1500, 600, 1800):
        t += 1.0
        rep = bytearray(65)
        rep[0] = 0xE0
        rep[1:3] = rpm.to_bytes(2, "big")
        setup = bytes([0xA1, 0x01, 0xE0, 0x01, 0x00, 0x00, 65, 0x00])
        w.control_in(t, setup, bytes(rep))
        marks.append({"label": f"seen fan1 {rpm}", "start": t + 0.02, "end": t + 0.02})

    # 258-byte unsolicited interrupt IN status reports at 1.0 s rhythm
    for i, temp_c100 in enumerate((2850, 2910, 3040, 2980, 3120, 3200, 3090, 2950)):
        rt = t + 2.0 + i * 1.0
        status = bytearray(258)
        status[0] = 0x01
        status[0x34:0x36] = temp_c100.to_bytes(2, "big")
        w.in_(rt, 0x81, bytes(status), xtype=1)
        marks.append({"label": f"seen temp {temp_c100 / 100:.2f}", "start": rt + 0.02, "end": rt + 0.02})

    # 512-byte bulk IN transfers (e.g. mass storage sectors) must still be ignored
    for i in range(8):
        bt = t + 10.0 + i * 1.0
        w.in_(bt, 0x82, bytes([0x55]) + bytes(511), xtype=3)

    cap = tmp_path / "long_hid_replies.pcap"
    w.save(cap)
    Path(str(cap) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")

    p = analyze(cap)
    ctrl = [r for r in p.responses if r.source == "control read"]
    assert len(ctrl) == 1 and ctrl[0].length == 65
    fan1 = next(f for f in ctrl[0].fields if f.name == "fan1")
    assert fan1.offset == 1 and fan1.width == 2 and fan1.endian == "be"

    reps = [r for r in p.responses if r.source == "report"]
    assert len(reps) == 1 and reps[0].length == 258
    temp = next(f for f in reps[0].fields if f.name == "temp")
    assert temp.offset == 0x34 and temp.width == 2 and temp.endian == "be"
    assert temp.scale == 100.0 and temp.bias == 0.0

    # No 512-byte bulk transfer was accepted
    assert all(r.length != 512 for r in p.responses)

def test_u16_reading_with_constant_high_byte(tmp_path):
    """A u16be/u16le reading that stays within one 256-step band (constant non-zero high byte)
    must decode as a zero-bias 16-bit reading rather than a 1-byte reading with a -256*hi bias."""
    import importlib.util, json, sys
    from unittest import mock
    from usb_rea.pipeline import analyze
    from usb_rea.scaffold import generate
    from usb_rea.synth import UsbmonWriter

    w = UsbmonWriter()
    t = 1_760_000_000.0
    marks = []
    # 10 unsolicited reports: v12 (u16be at 2..3, high byte stays 0x04) and rpm (u16le at 6..7, high byte stays 0x05)
    samples = [
        (11.95, 1300), (11.98, 1320), (12.01, 1350), (12.04, 1380), (12.08, 1410),
        (11.96, 1310), (12.02, 1360), (12.05, 1390), (12.09, 1420), (12.00, 1340),
    ]
    for i, (v12, rpm) in enumerate(samples):
        t += 1.0
        buf = bytearray(16)
        buf[0] = 0x01
        buf[2:4] = round(v12 * 100).to_bytes(2, "big")
        buf[6:8] = rpm.to_bytes(2, "little")
        w.in_(t, 0x81, bytes(buf), xtype=1)
        if i < 6:
            marks.append({"label": f"seen v12 {v12:.2f}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen rpm {rpm}", "start": t + 0.02, "end": t + 0.02})

    cap = tmp_path / "const_hi.pcap"
    w.save(cap)
    (tmp_path / "const_hi.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")

    proto = analyze(cap)
    rep = next(r for r in proto.responses if r.source == "report")
    by_name = {f.name: f for f in rep.fields if f.name}
    assert by_name["v12"].offset == 2 and by_name["v12"].width == 2 and by_name["v12"].endian == "be"
    assert by_name["v12"].scale == 100.0 and by_name["v12"].bias == 0.0
    assert by_name["rpm"].offset == 6 and by_name["rpm"].width == 2 and by_name["rpm"].endian == "le"
    assert by_name["rpm"].scale == 1.0 and by_name["rpm"].bias == 0.0

    # Verify generated driver decodes an unseen report where BOTH high bytes roll over (0x05 and 0x08)
    mod_path = tmp_path / "const_hi_drv.py"
    mod_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("const_hi_drv", mod_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["const_hi_drv"] = mod
    spec.loader.exec_module(mod)

    unseen = bytearray(16)
    unseen[0] = 0x01
    unseen[2:4] = (1285).to_bytes(2, "big")    # 12.85 V -> high byte 0x05 (was 0x04)
    unseen[6:8] = (2100).to_bytes(2, "little") # 2100 rpm -> high byte 0x08 (was 0x05)
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.read.return_value = bytes(unseen)
    out = mod.Device(fake).read_status_report_1()
    assert out["v12"] == 12.85
    assert out["rpm"] == 2100


def test_linear11_reading_and_scaffold(tmp_path):
    """PMBus LINEAR11 16-bit LE floats decode across exponent shifts, constant high bytes and negatives."""
    import importlib.util, json, math, sys
    from unittest import mock
    from usb_rea.pipeline import analyze
    from usb_rea.report import render
    from usb_rea.scaffold import generate
    from usb_rea.synth import UsbmonWriter

    def enc(val: float) -> bytes:
        if val == 0:
            return b"\x00\x00"
        n = math.ceil(math.log(abs(val) / 1023, 2))
        y = round(val * (2 ** (-n)))
        if n < 0:
            n += 32
        if y < 0:
            y += 2048
        return ((n << 11) | y).to_bytes(2, "little")

    w = UsbmonWriter()
    t = 1_760_000_000.0
    marks = []
    # 10 unsolicited reports:
    # - bytes 2..3: rpm crossing 1024 (exp changes 0 -> 1)
    # - bytes 4..5: vin staying near 230 V (high byte stays 0xf3 constant)
    # - bytes 6..7: temp crossing 0 C (negative LINEAR11 mantissa)
    # - bytes 8..9: plain u16le 0..1023 (must NOT be misclassified as linear11)
    samples = [
        (840,  228.5, -4.5,  120),
        (960,  229.5, -1.25, 240),
        (1120, 230.0,  2.5,  360),
        (1440, 231.0, 18.75, 480),
        (1680, 232.0, 36.5,  600),
        (880,  229.0, -2.0,  180),
        (1200, 230.5,  8.0,  420),
        (1520, 231.5, 24.5,  540),
        (1000, 228.5,  0.5,  300),
        (1600, 231.0, 31.25, 660),
    ]
    for i, (rpm, vin, temp, plain) in enumerate(samples):
        t += 1.0
        buf = bytearray(16)
        buf[0] = 0x01
        buf[2:4] = enc(rpm)
        buf[4:6] = enc(vin)
        buf[6:8] = enc(temp)
        buf[8:10] = plain.to_bytes(2, "little")
        w.in_(t, 0x81, bytes(buf), xtype=1)
        if i < 5:
            marks.append({"label": f"seen rpm {rpm}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen vin {vin}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen temp {temp}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen plain {plain}", "start": t + 0.02, "end": t + 0.02})

    cap = tmp_path / "lin11.pcap"
    w.save(cap)
    (tmp_path / "lin11.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")

    proto = analyze(cap)
    rep = next(r for r in proto.responses if r.source == "report")
    by_name = {f.name: f for f in rep.fields if f.name}
    assert by_name["rpm"].offset == 2 and by_name["rpm"].linear11
    assert by_name["vin"].offset == 4 and by_name["vin"].linear11
    assert by_name["temp"].offset == 6 and by_name["temp"].linear11
    assert by_name["plain"].offset == 8 and not by_name["plain"].linear11
    assert "PMBus LINEAR11" in render(proto)

    mod_path = tmp_path / "lin11_drv.py"
    mod_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("lin11_drv", mod_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lin11_drv"] = mod
    spec.loader.exec_module(mod)

    unseen = bytearray(16)
    unseen[0] = 0x01
    unseen[2:4] = enc(2400)   # exp = 2 (unseen exponent)
    unseen[4:6] = enc(115.0)  # high byte changes from 0xf3 to 0xea
    unseen[6:8] = enc(-12.5)
    unseen[8:10] = (900).to_bytes(2, "little")
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.read.return_value = bytes(unseen)
    out = mod.Device(fake).read_status_report_1()
    assert abs(out["rpm"] - 2400.0) <= 4.0
    assert abs(out["vin"] - 115.0) <= 0.25
    assert abs(out["temp"] - (-12.5)) <= 0.05
    assert out["plain"] == 900


def test_u32_reading_with_constant_upper_bytes(tmp_path):
    """A 32-bit reading whose upper bytes stayed constant during a short capture decodes as u32."""
    import importlib.util, json, sys
    from unittest import mock
    from usb_rea.pipeline import analyze
    from usb_rea.scaffold import generate
    from usb_rea.synth import UsbmonWriter

    w = UsbmonWriter()
    t = 1_760_000_000.0
    marks = []
    # 10 unsolicited reports:
    # - bytes 2..5: u32le uptime (~4.82M s -> bytes 4..5 are 0x49 0x00, byte 3 stays 0xd7)
    # - bytes 6..9: u32be counter (~0x010203xx -> bytes 6..8 stay 0x01 0x02 0x03)
    # - bytes 10..11: u16le next to 0x00 0x00 padding at 12..13 (must stay u16le)
    samples = [
        (4823000, 0x01020310, 1200),
        (4823003, 0x01020318, 1250),
        (4823009, 0x01020321, 1310),
        (4823014, 0x01020329, 1380),
        (4823022, 0x01020334, 1440),
        (4823027, 0x0102033d, 1490),
        (4823035, 0x01020348, 1520),
        (4823041, 0x01020352, 1580),
        (4823048, 0x0102035b, 1610),
        (4823056, 0x01020367, 1670),
    ]
    for i, (up, cnt, rpm) in enumerate(samples):
        t += 1.0
        buf = bytearray(16)
        buf[0] = 0x01
        buf[2:6] = up.to_bytes(4, "little")
        buf[6:10] = cnt.to_bytes(4, "big")
        buf[10:12] = rpm.to_bytes(2, "little")
        w.in_(t, 0x81, bytes(buf), xtype=1)
        if i < 5:
            marks.append({"label": f"seen uptime {up}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen ticks {cnt}", "start": t + 0.02, "end": t + 0.02})
            marks.append({"label": f"seen rpm {rpm}", "start": t + 0.02, "end": t + 0.02})

    cap = tmp_path / "const_hi32.pcap"
    w.save(cap)
    (tmp_path / "const_hi32.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")

    proto = analyze(cap)
    rep = next(r for r in proto.responses if r.source == "report")
    by_name = {f.name: f for f in rep.fields if f.name}
    assert by_name["uptime"].offset == 2 and by_name["uptime"].width == 4 and by_name["uptime"].endian == "le"
    assert by_name["uptime"].scale == 1.0 and by_name["uptime"].bias == 0.0
    assert by_name["ticks"].offset == 6 and by_name["ticks"].width == 4 and by_name["ticks"].endian == "be"
    assert by_name["ticks"].scale == 1.0 and by_name["ticks"].bias == 0.0
    assert by_name["rpm"].offset == 10 and by_name["rpm"].width == 2 and by_name["rpm"].endian == "le"

    mod_path = tmp_path / "const_hi32_drv.py"
    mod_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("const_hi32_drv", mod_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["const_hi32_drv"] = mod
    spec.loader.exec_module(mod)

    unseen = bytearray(16)
    unseen[0] = 0x01
    unseen[2:6] = (9000000).to_bytes(4, "little")
    unseen[6:10] = (0x05060708).to_bytes(4, "big")
    unseen[10:12] = (2400).to_bytes(2, "little")
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.read.return_value = bytes(unseen)
    out = mod.Device(fake).read_status_report_1()
    assert out["uptime"] == 9000000
    assert out["ticks"] == 0x05060708
    assert out["rpm"] == 2400


def test_exact_reading_beats_earlier_correlated_linear_fit(tmp_path):
    """When two correlated sensors are polled in the same cycle (e.g. +12V and +3.3V rails),
    an exact zero-bias reading for a later 'seen' name (+3.3V as u16be / 1000) must beat a
    coincidental nonzero-bias linear fit from an earlier 'seen' name (+12V)."""
    import struct
    from usb_rea.synth import UsbmonWriter

    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, 0x1B1C, 0x0C10, 0x0100, 1, 2, 3, 1)
    w = UsbmonWriter()
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", desc)
    marks = []
    t = 1.0
    for v12, v33 in ((12.042, 3.312), (12.035, 3.308), (12.021, 3.301), (12.010, 3.296), (11.995, 3.289)):
        marks.append({"label": f"seen rail_12v {v12}", "start": t, "end": t})
        t += 0.005
        w.out(t, 0x01, bytes([0x12, 0x00]) + bytes(62), 1)
        w.in_(t + 0.003, 0x81, b"\x00" + round(v12 * 1000).to_bytes(2, "big") + bytes(13), 1)
        t += 0.02
        marks.append({"label": f"seen rail_3v3 {v33}", "start": t, "end": t})
        t += 0.005
        w.out(t, 0x01, bytes([0x12, 0x02]) + bytes(62), 1)
        w.in_(t + 0.003, 0x81, b"\x00" + round(v33 * 1000).to_bytes(2, "big") + bytes(13), 1)
        t += 1.5

    cap = tmp_path / "rails.pcap"
    w.save(cap)
    (tmp_path / "rails.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")

    proto = analyze(cap)
    by_name = {f.name: f for r in proto.responses if r.source == "background" for f in r.fields if f.name}
    assert set(by_name) == {"rail_12v", "rail_3v3"}
    for name in ("rail_12v", "rail_3v3"):
        f = by_name[name]
        assert (f.offset, f.width, f.endian, f.scale, f.bias) == (1, 2, "be", 1000.0, 0.0)


def test_non_adjacent_split_decimal_reading(tmp_path):
    """Whole-number and tenths bytes at separate offsets (e.g. Asetek 690LC byte 10 + byte 14 / 10),
    including when the whole-number byte stayed constant during a short capture."""
    import importlib.util
    import struct
    import sys
    from usb_rea.report import render
    from usb_rea.scaffold import generate
    from usb_rea.synth import UsbmonWriter

    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, 0x2433, 0xB200, 0x0100, 1, 2, 3, 1)
    w = UsbmonWriter()
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", desc)
    marks = []
    t = 1.0
    for temp, stable in ((28.4, 29.1), (30.2, 29.4), (32.7, 29.6), (35.1, 29.9)):
        w.out(t, 0x02, b"\x14\x00\x00\x00", 3)
        rep = bytearray(20)
        rep[10] = int(temp)
        rep[14] = round((temp - int(temp)) * 10)
        rep[3] = int(stable)
        rep[7] = round((stable - int(stable)) * 10)
        w.in_(t + 0.003, 0x82, bytes(rep), 3)
        marks.append({"label": f"seen liquid_temp {temp}", "start": t + 0.01, "end": t + 0.01})
        marks.append({"label": f"seen ambient_temp {stable}", "start": t + 0.015, "end": t + 0.015})
        t += 0.6

    cap = tmp_path / "split.pcap"
    w.save(cap)
    (tmp_path / "split.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")

    proto = analyze(cap)
    by_name = {f.name: f for r in proto.responses for f in r.fields if f.name}
    assert set(by_name) == {"liquid_temp", "ambient_temp"}
    lt = by_name["liquid_temp"]
    assert (lt.offset, lt.width, lt.frac, lt.frac_offset) == (10, 1, 10, 14)
    at = by_name["ambient_temp"]
    assert (at.offset, at.width, at.frac, at.frac_offset) == (3, 1, 10, 7)

    md = render(proto)
    assert "byte 10 + byte 14 / 10" in md
    assert "bytes 10, 14" in md

    drv_path = tmp_path / "driver.py"
    drv_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("drv_split", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["drv_split"] = mod
    spec.loader.exec_module(mod)
    rep = bytearray(20)
    rep[10], rep[14] = 33, 8
    rep[3], rep[7] = 29, 5
    parsed = mod.parse(mod.POLL_1_REPLY, bytes(rep))
    assert parsed["liquid_temp"] == 33.8
    assert parsed["ambient_temp"] == 29.5

def test_word_mode_beats_correlated_linear_fit(tmp_path):
    """A discrete word mode (0=quiet, 1=balanced, 2=performance) must not be stolen by a correlated
    numeric sensor (e.g. pump_rpm) via an approximate nonzero-bias linear fit."""
    import struct
    from usb_rea.synth import UsbmonWriter

    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, 0x1B1C, 0x0C15, 0x0100, 1, 2, 3, 1)
    w = UsbmonWriter()
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", desc)
    marks = []
    t = 1.0
    pnames = ["quiet", "balanced", "performance"]
    for pm, pr in [(1, 2160), (0, 1140), (2, 2850), (1, 2180), (2, 2910)]:
        w.out(t, 0x01, b"\x33", 3)
        w.in_(t + 0.003, 0x81, bytes([0x33, 0x12, 0x34, pm]), 3)
        w.out(t + 0.015, 0x01, b"\x31", 3)
        w.in_(t + 0.018, 0x81, bytes([0x31, 0x12, 0x34, pr >> 8, pr & 0xFF]), 3)
        marks.append({"label": f"seen pump_mode {pnames[pm]}", "start": t + 0.025, "end": t + 0.025})
        marks.append({"label": f"seen pump_rpm {pr}", "start": t + 0.030, "end": t + 0.030})
        t += 0.6

    cap = tmp_path / "mode_vs_rpm.pcap"
    w.save(cap)
    (tmp_path / "mode_vs_rpm.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")

    proto = analyze(cap)
    by_name = {f.name: (r, f) for r in proto.responses for f in r.fields if f.name}
    assert set(by_name) == {"pump_mode", "pump_rpm"}
    r_mode, f_mode = by_name["pump_mode"]
    assert r_mode.query_payload == "33"
    assert f_mode.offset == 3
    assert f_mode.table == {0: "quiet", 1: "balanced", 2: "performance"}
    r_rpm, f_rpm = by_name["pump_rpm"]
    assert r_rpm.query_payload == "31"
    assert (f_rpm.offset, f_rpm.width, f_rpm.endian) == (3, 2, "be")

def test_pow2_fixed_point_ulinear16_readings(tmp_path):
    """16-bit binary fixed-point / PMBus ULINEAR16 readings (raw = value * 2^n, e.g. Q4.12 at 4096)
    are recovered with exact power-of-two scale and zero bias, including when the high byte stays
    constant across a narrow voltage range (e.g. a 3.3V rail)."""
    import importlib.util
    import struct
    import sys
    from usb_rea.scaffold import generate
    from usb_rea.synth import UsbmonWriter

    desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 64, 0x7793, 0x5912, 0x0100, 1, 2, 3, 1)
    w = UsbmonWriter()
    w.control_in(0.0, b"\x80\x06\x00\x01\x00\x00\x12\x00", desc)
    marks = []
    t = 1.0
    for v12, v33 in [(12.05, 3.31), (12.02, 3.30), (11.98, 3.29), (11.94, 3.27), (11.91, 3.26)]:
        r12 = round(v12 * 4096).to_bytes(2, "little")
        r33 = round(v33 * 4096).to_bytes(2, "little")
        w.out(t, 0x01, bytes([0xAD, 0x00, 0x04, 0x04, 0x60, 0xD4, 0x02, 0x00, 0x8B]), 1)
        w.in_(t + 0.003, 0x81, bytes([0xAA, 0x04, 0x02]) + r12 + b"\x00", 1)
        marks.append({"label": f"seen v12_volts {v12}", "start": t + 0.005, "end": t + 0.005})
        w.out(t + 0.015, 0x01, bytes([0xAD, 0x00, 0x04, 0x04, 0x60, 0xD4, 0x02, 0x04, 0x8B]), 1)
        w.in_(t + 0.018, 0x81, bytes([0xAA, 0x04, 0x02]) + r33 + b"\x00", 1)
        marks.append({"label": f"seen v33_volts {v33}", "start": t + 0.020, "end": t + 0.020})
        t += 1.0

    cap = tmp_path / "ulinear16.pcap"
    w.save(cap)
    (tmp_path / "ulinear16.pcap.actions.json").write_text(json.dumps(marks), encoding="utf-8")

    proto = analyze(cap)
    by_name = {f.name: f for r in proto.responses for f in r.fields if f.name}
    assert set(by_name) == {"v12_volts", "v33_volts"}
    for name in ("v12_volts", "v33_volts"):
        f = by_name[name]
        assert (f.offset, f.width, f.endian, f.scale, f.bias) == (3, 2, "le", 4096.0, 0.0)

    drv_path = tmp_path / "driver.py"
    drv_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("drv_ulin16", drv_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["drv_ulin16"] = mod
    spec.loader.exec_module(mod)
    rep12 = bytes([0xAA, 0x04, 0x02]) + round(12.00 * 4096).to_bytes(2, "little") + b"\x00"
    rep33 = bytes([0xAA, 0x04, 0x02]) + round(3.30 * 4096).to_bytes(2, "little") + b"\x00"
    assert abs(mod.parse(mod.POLL_1_REPLY, rep12)["v12_volts"] - 12.00) < 0.001
    assert abs(mod.parse(mod.POLL_2_REPLY, rep33)["v33_volts"] - 3.30) < 0.001
