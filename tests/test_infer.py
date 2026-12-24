import pytest
from usb_rea.actions import load_markers, assign
from usb_rea.infer import infer
from usb_rea.pcap import read_transfers, find_ids
from usb_rea.report import render
from usb_rea.synth import make_capture, encode, VID, PID


def run(tmp_path, **kw):
    cap, marks = make_capture(tmp_path / "lamp.pcap", **kw)
    ts = read_transfers(cap)
    vid, pid = find_ids(ts).get(5, (None, None))
    return infer(assign(ts, load_markers(marks)), vid, pid)


@pytest.mark.parametrize("transport", ["bulk", "control"])
def test_lamp_protocol_recovered(tmp_path, transport):
    p = run(tmp_path, transport=transport)
    assert (p.vid, p.pid) == (VID, PID)
    cmds = {c.name: c for c in p.commands}
    assert set(cmds) == {"brightness", "power", "hue"}
    b = cmds["brightness"]
    kinds = [f.kind for f in b.fields]
    assert kinds == ["const", "command", "value", "const", "checksum"]
    assert b.fields[4].algo == "sum8"
    assert b.confidence == 1.0
    # the inferred encoder reproduces the real device protocol for unseen values
    for v in (10, 33, 90):
        assert b.encode(v) == encode("brightness", v)
    for v in (2, 100, 358):
        assert cmds["hue"].encode(v) == encode("hue", v)
    assert cmds["power"].encode(1) == encode("power", 1)


def test_report_has_evidence(tmp_path):
    md = render(run(tmp_path), "lamp.pcap")
    assert "1234:abcd" in md and "| brightness 50% |" in md and "sum8" in md


def test_xor_checksum_detected():
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer
    acts = []
    for i, v in enumerate([0, 10, 20, 30]):
        body = bytes([0x5A, 0x07, v, 0x01])
        x = 0
        for c in body:
            x ^= c
        t = Transfer(i + 1, float(i), 1, 3, 0x02, 3, None, body + bytes([x]))
        acts.append(Action(f"speed {v}", i - 0.1, i + 0.1, [t]))
    c = infer(acts).commands[0]
    assert c.fields[4].kind == "checksum" and c.fields[4].algo == "xor8"
    assert c.fields[2].kind == "value" and c.fields[2].scale == 1


def test_background_chatter_ignored(tmp_path):
    from usb_rea.model import Action, Transfer
    acts = []
    for i, v in enumerate([1, 2, 3, 4]):
        ka = Transfer(10 * i + 1, i, 1, 3, 0x01, 3, None, b"\xff\xee")   # keepalive
        cmd = Transfer(10 * i + 2, i + 0.01, 1, 3, 0x01, 3, None, bytes([0x10, v]))
        acts.append(Action(f"mode {v}", i - 0.1, i + 0.5, [ka, cmd]))
    c = infer(acts).commands[0]
    assert c.length == 2 and c.fields[1].kind == "value"


def test_save_packet_after_every_command_is_kept():
    from usb_rea.model import Action, Transfer
    # SteelSeries headsets (HeadsetControl): every setting is followed by the same 06 09 save
    # packet. It is in every action, but it always comes right after the action's own packet, so
    # it is part of the transaction and not chatter to drop
    acts = []
    for i, (name, v) in enumerate([("sidetone", 4), ("sidetone", 9), ("sidetone", 18), ("timeout", 10),
                                   ("timeout", 30), ("timeout", 90)]):
        cmd = Transfer(10 * i + 1, i, 1, 3, 0x01, 3, None, bytes([0x06, 0x35 if name == "sidetone" else 0x51, v]))
        save = Transfer(10 * i + 2, i + 0.005, 1, 3, 0x01, 3, None, b"\x06\x09\x00")
        acts.append(Action(f"{name} {v}", i - 0.1, i + 0.5, [cmd, save]))
    c = {c.name: c for c in infer(acts).commands}
    assert set(c) == {"sidetone", "timeout"}
    for x in c.values():
        assert len(x.steps) == 1 and x.steps[0].template() == b"\x06\x09\x00"
        assert x.encode_all(18) == [x.encode(18), b"\x06\x09\x00"]


def test_channel_number_inside_a_multi_value_label():
    from usb_rea.model import split_values
    assert split_values("led 1 color 255 0 0") == ("led color", [1.0, 255.0, 0.0, 0.0])
    assert split_values("zone 3 rgb 10, 20, 30") == ("zone rgb", [3.0, 10.0, 20.0, 30.0])
    assert split_values("led color 1 255 0 0") == ("led color", [1.0, 255.0, 0.0, 0.0])
    # one value after the name keeps the number in the name, as before
    assert split_values("fan 2 speed 50") == ("fan 2 speed", [50.0])
    assert split_values("page 1 up") == ("page 1 up", [])


def test_repeated_value_is_not_extra_evidence_for_a_linear_fit():
    from usb_rea.infer import _fit_linear
    # SteelSeries polling rate (rivalcfg rival3.py): 1000 Hz = 01, 500 = 02, 250 = 03, 125 = 04.
    # Not linear; with 1000 captured twice, five samples used to allow off-by-one slack and the
    # repeat survived leave-one-out, so round(hz * -0.003 + 3.97) was taken.
    assert _fit_linear([1000, 125, 500, 250, 1000], [1, 4, 2, 3, 1]) is None
    assert _fit_linear([10, 20, 30, 20], [5, 10, 15, 10]) == (0.5, 0.0)


def test_integer_map_fit_through_the_end_points():
    from usb_rea.infer import _fit_linear
    # HeadsetControl maps sidetone 0..128 to a device range with integer maths:
    # map(level, 0, 128, 0, 18) = level * 18 // 128. No rounding of the least-squares slope gives
    # 18 / 128, and round(level * 0.14) or round(level * 0.138 - 0.08) fit these captured levels
    # but send 17 instead of 16 for 120, or 10 instead of 9 for 70
    xs = [128, 96, 64, 32, 16, 100, 0, 50, 8]
    a, b = _fit_linear(xs, [x * 18 // 128 for x in xs])
    assert (a, b) == (18 / 128, -0.5)
    assert all(round(x * a + b + 1e-9) == x * 18 // 128 for x in range(129))
    # the same rule with rounding instead of the floor (bias 0), and too few values to claim it
    xs = [0, 20, 33, 61, 87, 100]
    assert _fit_linear(xs, [round(x * 255 / 100) for x in xs]) == (2.55, 0.0)
    assert _fit_linear([0, 70, 128], [0, 9, 18]) != (18 / 128, -0.5)


def test_on_flag_beside_a_level():
    from usb_rea.model import Action, Transfer
    from usb_rea.scaffold import generate
    # SteelSeries Arctis sidetone (HeadsetControl): 06 35 01 00 <level> while on, 06 35 00 00 00
    # for 0 (off). Byte 2 is one byte for 0 and another for every other level, which is not a
    # one-to-one lookup; it used to stay unknown and the driver sent 01 for 0
    acts = []
    for i, v in enumerate([18, 0, 9, 4, 13, 2]):
        body = bytes([0x06, 0x35, 0x01 if v else 0x00, 0x00, v])
        acts.append(Action(f"sidetone {v}", i - 0.1, i + 0.5, [Transfer(i + 1, i, 1, 3, 0x01, 3, None, body)]))
    c = infer(acts).commands[0]
    f = {x.offset: x for x in c.fields}
    assert f[2].kind == "lookup" and (f[2].table, f[2].other) == ({0.0: 0x00}, 0x01)
    assert f[2].describe() == "0x01 if value != 0, else 0x00 (on flag)"
    assert c.confidence == 1.0 and not any("lookup tables only" in n for n in c.notes)
    assert c.encode(0) == bytes([0x06, 0x35, 0x00, 0x00, 0x00])
    assert c.encode(7) == bytes([0x06, 0x35, 0x01, 0x00, 0x07])      # never captured
    src = generate(infer(acts))
    assert "'other': 1" in src
    # four values but no zero among them: still a plain lookup
    acts = [Action(f"mode {v}", i - 0.1, i + 0.5, [Transfer(i + 1, i, 1, 3, 0x01, 3, None, bytes([0x10, b]))])
            for i, (v, b) in enumerate([(1, 3), (2, 9), (3, 1), (4, 7)])]
    f = infer(acts).commands[0].fields[1]
    assert f.kind == "lookup" and f.other is None


def test_power_of_two_division_capped_at_the_top():
    from usb_rea.infer import _fit_linear, infer
    from usb_rea.model import Action, Transfer
    # sidetone 0..128 to four device steps: level // 32, and 128 stays at 3 (the device has no step 4).
    # round(level * 0.028 - 0.1) fits these levels exactly but writes 3 instead of 2 for 95
    xs = [128, 96, 64, 32, 16, 100, 0, 50, 8, 120]
    step = lambda x: min(x // 32, 3)
    assert _fit_linear(xs, [step(x) for x in xs]) == (1 / 32, -0.5)
    # mic volume 0..128 to eight steps: level // 16, 128 -> 7
    xs = [128, 96, 64, 32, 16, 100, 0, 50, 8, 120, 112]
    acts = []
    for i, x in enumerate(xs):
        t = Transfer(i + 1, float(i), 1, 1, 0x04, 1, None, bytes([0x00, 0x37, min(x // 16, 7)]))
        acts.append(Action(f"mic volume {x}", i - 0.1, i + 0.1, [t]))
    c = infer(acts).commands[0]
    f = c.fields[2]
    assert (f.scale, f.bias, f.table) == (1 / 16, -0.5, {128.0: 7})
    assert all(c.encode(x)[2] == min(x // 16, 7) for x in range(129))
    assert any("stops at 7" in n for n in c.notes)
    # the cap holds above the highest captured level too; before, 144 sent 8 and 255 sent 15
    assert f.cap == 7 and [c.encode(x)[2] for x in (129, 144, 200, 255)] == [7, 7, 7, 7]
    assert f.describe() == "min(round(value * 0.0625 + -0.5), 7), sent as captured for 128→0x07"
    # a level sent as is and capped (sidetone 0..128 sent as min(level, 100)): level >> 0. Before, no
    # line fitted the captured levels above 100, and the byte became a lookup of the captured ones
    xs = [128, 96, 64, 32, 16, 100, 0, 50, 8, 120, 110, 75]
    assert _fit_linear(xs, [min(x, 100) for x in xs]) == (1, 0)
    # too few steps below the cap to claim it
    assert _fit_linear([0, 40, 100, 120, 128], [0, 1, 3, 3, 3]) != (1 / 32, -0.5)


def test_off_by_one_fit_sends_captured_values_as_captured():
    from usb_rea.infer import _fit_linear
    from usb_rea.model import Action, Transfer
    # SteelSeries TrueMove Core DPI bytes (rivalcfg dpi/truemove_core.py): nearly linear, but no
    # line hits every entry. The fit with the fewest misses is taken, and the misses are kept.
    dpi = {200: 0x04, 400: 0x08, 500: 0x0B, 800: 0x12, 1000: 0x16, 1200: 0x1B, 1600: 0x24,
           2000: 0x2E, 3200: 0x49, 4000: 0x5C, 6400: 0x94, 8500: 0xC5}
    assert _fit_linear(list(dpi), list(dpi.values())) == (0.0233, -1.0)
    acts = [Action(f"dpi {d}", i, i + 0.5, [Transfer(i + 1, i + 0.1, 1, 5, 0x01, 1, None, bytes([0x0B, 0x00, b]))])
            for i, (d, b) in enumerate(dpi.items())]
    c = infer(acts).commands[0]
    f = c.fields[2]
    assert f.kind == "value" and f.table == {3200.0: 0x49}
    assert all(c.encode(d)[2] == b for d, b in dpi.items())
    assert c.encode(2400)[2] == 55                                  # not captured: the formula
    assert "sent as captured for 3200→0x49" in f.describe()


def test_two_valued_byte_gets_no_within_one_fit():
    # a charging flag (0 or 1) beside the battery: within one of round(-0.01 * value + 1) for any
    # battery shown, so the off-by-one slack named the flag 'battery' as well as the real level
    from usb_rea.infer import _fit_linear
    shown = [100, 92, 87, 74, 61, 48, 37]
    assert _fit_linear(shown, [0, 0, 1, 0, 0, 0, 1]) is None
    # the level itself still fits with the slack (the app shows (raw - 100) * 100 // 54)
    assert _fit_linear(shown, [154, 150, 147, 140, 133, 126, 120]) is not None


def test_level_curve_is_a_lookup_even_when_levels_share_a_byte():
    from usb_rea.infer import _curve
    # a log sidetone curve: 96 and 100 both send 0xf9, and no line fits. Before, a table that was
    # not one to one was left unknown and the driver sent 0x00 for every level
    assert _curve({0: 0xC0, 8: 0xD9, 32: 0xEB, 96: 0xF9, 100: 0xF9, 128: 0xFD})
    assert not _curve({0: 0xC0, 8: 0xD9, 32: 0xC0, 96: 0xF9, 128: 0xFD})   # goes up and down
    assert not _curve({0: 1, 8: 1, 32: 2, 96: 2, 128: 2})                  # two bytes only


def test_preset_bytes_may_repeat_between_presets():
    from usb_rea.model import Action, Transfer
    # an equalizer preset sends ten band bytes picked by the preset number; two presets can share a
    # band byte (0x18 in presets 0 and 3). Before, a table that was not one to one was left unknown
    # and the driver sent 0x00 there
    bands = {0: [0x18, 0x18, 0x18], 1: [0x1F, 0x16, 0x23], 2: [0x1E, 0x20, 0x1F], 3: [0x0E, 0x18, 0x11]}
    acts = []
    for i, n in enumerate([1, 3, 0, 2, 3]):
        pkt = bytes([0x00, 0x33, *bands[n], 0x00])
        acts.append(Action(f"preset {n}", i - 0.1, i + 0.5, [Transfer(i + 1, i, 1, 3, 0x01, 3, None, pkt)]))
    [c] = infer(acts).commands
    assert [f.kind for f in c.fields[2:5]] == ["lookup"] * 3
    assert all(c.encode(n) == bytes([0x00, 0x33, *bands[n], 0x00]) for n in range(4))


def test_level_taken_as_steps_by_thresholds():
    from usb_rea.model import Action, Transfer

    def step(level):
        return 0 if level < 26 else 1 if level < 51 else 2 if level < 76 else 3

    # the app takes sidetone 0..128 as four steps: below 26 is 0, below 51 is 1, below 76 is 2.
    # A rounded line through the captured levels missed 24 of the 129 levels, some by sending 4
    acts = []
    levels = (128, 96, 64, 32, 16, 100, 0, 50, 8, 120, 26, 75, 51, 25, 76)
    for i, v in enumerate(levels):
        pkt = bytes([0x00, 0x39, step(v), 0x00])
        acts.append(Action(f"sidetone {v}", i - 0.1, i + 0.5, [Transfer(i + 1, i, 1, 3, 0x01, 3, None, pkt)]))
    [c] = infer(acts).commands
    f = c.fields[2]
    assert f.kind == "lookup" and f.stepwise
    assert f.describe() == "steps 0..25→0x00, 26..50→0x01, 51..75→0x02, 76..128→0x03"
    assert all(c.encode(v)[2] == step(v) for v in range(129))
    assert not any("lookup tables only" in n for n in c.notes)

    # without the levels right above two thresholds, the note says where the step is not known
    acts = [a for a in acts if a.values[0] not in (51, 76)]
    [c] = infer(acts).commands
    assert c.fields[2].stepwise
    assert any("somewhere between 50 and 64, 75 and 96" in n for n in c.notes)
    assert [c.encode(v)[2] for v in (57, 58, 85, 86)] == [1, 2, 2, 3]   # the nearest captured level


def test_capped_division_is_not_taken_as_steps():
    from usb_rea.infer import _steps
    assert _steps({0: 0, 16: 0, 32: 1, 50: 1, 64: 2, 96: 3, 100: 3, 128: 3})
    assert not _steps({0: 0, 32: 1, 64: 2, 96: 3})              # one level per step: a line is fine
    assert not _steps({0: 0, 16: 1, 32: 0, 50: 1, 64: 2, 96: 2})  # goes up and down


def test_zero_off_with_linear_nonzero_range():
    """0 sends an off byte (0x00), while non-zero values scale linearly across a minimum-on..max-on
    range (e.g. GSP 370 sidetone 0 -> 0x00 and 1..128 -> 6..16). Unseen non-zero values encode via
    the linear formula instead of failing a lookup table."""
    from usb_rea.model import Action, Transfer

    def dev_lvl(v: int) -> int:
        return 0 if v == 0 else 6 + (v - 1) * 10 // 127

    acts = []
    for i, v in enumerate((0, 1, 16, 32, 64, 96, 128, 0)):
        pkt = bytes([0x01, 0xA2, 0xFC, 0x01, dev_lvl(v)])
        acts.append(Action(f"sidetone {v}", i - 0.1, i + 0.5, [Transfer(i + 1, i, 1, 3, 0x02, 3, None, pkt)]))
    [c] = infer(acts).commands
    f = c.fields[4]
    assert f.kind == "value"
    assert f.table and f.table[0.0] == 0
    assert c.encode(0)[4] == 0
    assert c.encode(1)[4] == 6
    assert c.encode(128)[4] == 16
    assert c.encode(50)[4] in (9, 10)  # unseen intermediate value works without KeyError
    assert any("0 sends 0x00 (off)" in n for n in c.notes)


def test_zero_off_near_intercept_prefers_exact_nonzero_fit():
    """When 0 sends a distinct off byte only 1 below the non-zero intercept (e.g. Lian Li Uni SL
    speed byte: 0 -> 40, non-zero -> (800 + 11 * pct) // 19), prefer the exact non-zero linear fit
    with 0 in the override table over an off-by-one full fit that tilts the slope."""
    from usb_rea.model import Action, Transfer

    def speed_sl(s: int) -> int:
        return 40 if s == 0 else (800 + 11 * s) // 19

    acts = []
    for i, pct in enumerate((0, 10, 25, 50, 75, 100)):
        pkt = bytes([0xE0, 0x20, 0x00, speed_sl(pct)])
        acts.append(Action(f"speed {pct}", i - 0.1, i + 0.5, [Transfer(i + 1, i, 1, 1, 0x01, 1, None, pkt)]))
    [c] = infer(acts).commands
    f = c.fields[3]
    assert f.kind == "value"
    assert f.table == {0.0: 40}
    for pct in (0, 10, 25, 50, 75, 100):
        assert c.encode(pct)[3] == speed_sl(pct)
    assert c.encode(35)[3] == speed_sl(35)  # unseen intermediate value


def test_vendor_control_out_begin_transaction_prefix_is_kept():
    """A zero-length vendor control OUT request (e.g. USBXpress flush_buffers) sent right before
    every command is kept as packet 1 of each transaction, while regular bulk chatter is still dropped."""
    import struct
    from usb_rea.model import Action, Transfer

    flush = struct.pack("<BBHHH", 0x40, 0x02, 0x01, 0x0000, 0)
    acts = []
    for i, (name, v) in enumerate([("pump", 50), ("pump", 75), ("pump", 100),
                                   ("fan", 20), ("fan", 60), ("fan", 100)]):
        t0 = 1.0 + i
        begin = Transfer(10 * i + 1, t0, 1, 4, 0x00, 2, flush, b"")
        cmd = Transfer(10 * i + 2, t0 + 0.003, 1, 4, 0x02, 3, None,
                       bytes([0x13 if name == "pump" else 0x11, v]))
        acts.append(Action(f"{name} {v}", t0 - 0.01, t0 + 0.2, [begin, cmd]))
    proto = infer(acts)
    by_name = {c.name: c for c in proto.commands}
    assert set(by_name) == {"pump", "fan"}
    for name in ("pump", "fan"):
        c = by_name[name]
        assert c.xfer_type == 2 and c.length == 0 and c.setup == flush
        assert len(c.steps) == 1
        assert c.steps[0].endpoint == 0x02 and c.steps[0].fields[1].kind == "value"

def test_split_values_hex_color():
    from usb_rea.model import split_values

    assert split_values("color #ff0000") == ("color", [255.0, 0.0, 0.0])
    assert split_values("color=#123456") == ("color", [18.0, 52.0, 86.0])
    assert split_values("led 1 #00ff88") == ("led", [1.0, 0.0, 255.0, 136.0])
    assert split_values("led 1 color #00ff88") == ("led color", [1.0, 0.0, 255.0, 136.0])
    assert split_values("gradient #ff0000 #0000ff") == ("gradient", [255.0, 0.0, 0.0, 0.0, 0.0, 255.0])
    assert split_values("profile #1") == ("profile #1", [])
    assert split_values("#ff0000") == ("#ff0000", [])
