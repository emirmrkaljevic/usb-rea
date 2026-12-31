import importlib.util
from unittest import mock

from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import make_capture, encode_fan


def proto(tmp_path):
    cap, _ = make_capture(tmp_path / "fan.pcap", device="fan")
    return analyze(cap), cap


def test_fan_fields(tmp_path):
    p, _ = proto(tmp_path)
    c = {c.name: c for c in p.commands}
    assert set(c) == {"fan", "color", "mode"}
    fan = {f.offset: f for f in c["fan"].fields}
    assert fan[1].kind == "counter" and fan[1].step == 1
    assert fan[2].kind == "command"
    assert fan[3].kind == "value" and fan[3].width == 2 and fan[3].endian == "be" and fan[3].scale == 1
    assert fan[6].kind == "checksum" and fan[6].algo == "crc16_modbus" and fan[6].width == 2
    col = {f.offset: f for f in c["color"].fields}
    assert [(col[i].kind, col[i].index) for i in (3, 4, 5)] == [("value", 0), ("value", 1), ("value", 2)]
    mode = {f.offset: f for f in c["mode"].fields}
    assert mode[3].kind == "lookup" and mode[3].table == {1.0: 0x11, 2.0: 0x22, 3.0: 0x47}
    for cmd in c.values():
        assert cmd.confidence == 1.0


def test_fan_encode_unseen_values(tmp_path):
    p, _ = proto(tmp_path)
    c = {c.name: c for c in p.commands}
    assert c["fan"].encode(3100, seq=7) == encode_fan("fan", [3100], 7)
    assert c["color"].encode(1, 2, 3, seq=9) == encode_fan("color", [1, 2, 3], 9)
    assert c["mode"].encode(2, seq=1) == encode_fan("mode", [2], 1)


def test_fan_driver(tmp_path):
    p, _ = proto(tmp_path)
    path = tmp_path / "fan_drv.py"
    path.write_text(generate(p), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("fan_drv", path)
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append(bytes(data)) or len(data)
    d = drv.Device(fake)
    d.set_fan(1500)
    d.set_color(9, 8, 7)
    assert sent == [encode_fan("fan", [1500], 1), encode_fan("color", [9, 8, 7], 2)]


def dial_proto(tmp_path):
    cap, _ = make_capture(tmp_path / "dial.pcap", device="dial")
    return analyze(cap), cap


def test_dial_u32_and_bitfield(tmp_path):
    from usb_rea.synth import encode_dial
    p, _ = dial_proto(tmp_path)
    c = {cmd.name: cmd for cmd in p.commands}
    assert set(c) == {"position", "level"}

    pos = {f.offset: f for f in c["position"].fields}
    assert pos[0].kind == "const" and pos[0].const == 0xA5
    assert pos[1].kind == "command" and pos[1].const == 0x01
    assert pos[2].kind == "value" and pos[2].width == 4 and pos[2].endian == "le"
    assert pos[2].scale == 1 and pos[2].bias == 0
    assert pos[6].kind == "checksum" and pos[6].algo == "sum8"
    assert c["position"].encode(0x11223344) == encode_dial("position", [0x11223344])

    lvl = {f.offset: f for f in c["level"].fields}
    assert lvl[0].kind == "const" and lvl[0].const == 0xA5
    assert lvl[1].kind == "command" and lvl[1].const == 0x02
    bf = lvl[2]
    assert bf.kind == "bitfield" and bf.bit_offset == 0 and bf.bit_width == 4
    assert bf.scale == 1 and bf.bias == 0
    assert c["level"].encode(9) == encode_dial("level", [9])
    assert c["level"].encode(15) == encode_dial("level", [15])
    for cmd in c.values():
        assert cmd.confidence == 1.0


def test_dial_driver_roundtrip(tmp_path):
    from usb_rea.synth import encode_dial
    p, _ = dial_proto(tmp_path)
    path = tmp_path / "dial_drv.py"
    path.write_text(generate(p), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("dial_drv", path)
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append(bytes(data)) or len(data)
    d = drv.Device(fake)
    d.set_position(0xAABBCCDD)
    d.set_level(12)
    assert sent == [encode_dial("position", [0xAABBCCDD]), encode_dial("level", [12])]


def test_u32_be_direct():
    """32-bit big-endian value without going through synth capture."""
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer
    acts = []
    for i, v in enumerate([0, 0x01020304, 0x0A0B0C0D, 0x10203040, 0x7F7F7F7F]):
        body = bytes([0xCC, 0x01]) + v.to_bytes(4, "big")
        t = Transfer(i + 1, float(i), 1, 3, 0x01, 3, None, body)
        acts.append(Action(f"count {v}", i - 0.1, i + 0.1, [t]))
    c = infer(acts).commands[0]
    f = next(x for x in c.fields if x.kind == "value")
    assert f.width == 4 and f.endian == "be" and f.scale == 1
    assert c.encode(0x11223344) == bytes([0xCC, 0x01]) + (0x11223344).to_bytes(4, "big")


def test_bitfield_across_two_bytes():
    """12-bit value packed in bits 0..11 of a little-endian 16-bit word; high nibble const."""
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer
    acts = []
    for i, v in enumerate([0, 100, 500, 2047, 3000]):
        # bits 0-11 = v, bits 12-15 = 0x5
        word = 0x5000 | (v & 0x0FFF)
        body = bytes([0xDD, word & 0xFF, word >> 8])
        t = Transfer(i + 1, float(i), 1, 3, 0x01, 3, None, body)
        acts.append(Action(f"gain {v}", i - 0.1, i + 0.1, [t]))
    c = infer(acts).commands[0]
    bf = next(x for x in c.fields if x.kind == "bitfield")
    assert bf.offset == 1 and bf.width == 2
    assert bf.bit_offset == 0 and bf.bit_width == 12
    assert c.encode(1500) == bytes([0xDD, 0xDC, 0x55])  # 0x5000|1500 = 0x55DC


def test_shared_low_bits_are_not_a_bitfield():
    """Duties 30, 50, 70 and 90 all have bit 1 set and bit 0 clear. Bits 2-6 then fit value / 4 - 0.5,
    but the whole byte fits value itself: a plain byte, which also encodes 45 right."""
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer
    acts = []
    for i, v in enumerate([30, 90, 70, 50]):
        t = Transfer(i + 1, float(i), 1, 3, 0x01, 3, None, bytes([0x62, 0x01, 0x04, 0x00, 0x00, v]))
        acts.append(Action(f"fan3 {v}", i - 0.1, i + 0.1, [t]))
    c = infer(acts).commands[0]
    f = {x.offset: x for x in c.fields}
    assert f[5].kind == "value" and (f[5].scale, f[5].bias) == (1, 0)
    assert c.encode(45) == bytes([0x62, 0x01, 0x04, 0x00, 0x00, 45])


def test_offset_gains_are_not_a_bitfield():
    """EQ gains sent as 20 + gain: gains -2..4 are 0x12..0x18, so bits 0-3 change above a constant
    0x10 and fit gain + 4. The whole byte fits gain + 20, which is also right for gain -5 (0x0f)."""
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer
    acts = []
    for i, g in enumerate([0, 4, -2, 1, 3, -1]):
        t = Transfer(i + 1, float(i), 1, 1, 0x04, 1, None, bytes([0x00, 0x33, 20 + g, 0x00]))
        acts.append(Action(f"bass {g}", i - 0.1, i + 0.1, [t]))
    c = infer(acts).commands[0]
    f = {x.offset: x for x in c.fields}
    assert f[2].kind == "value" and (f[2].scale, f[2].bias) == (1, 20)
    assert [c.encode(g)[2] for g in (-10, -5, 10)] == [10, 15, 30]


def _fan_hub(ch, duty):
    """One fan duty per message: a channel bit in byte 2, the duty in byte 2 + channel (fans 1-3)."""
    m = [0x62, 0x01, 1 << (ch - 1), 0, 0, 0]
    m[2 + ch] = duty
    return bytes(m)


def test_channel_bit_and_byte_per_channel(tmp_path):
    """'fan <channel> <duty>': the channel picks a bit in one byte and which byte carries the duty."""
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer
    acts = []
    for i, (ch, d) in enumerate([(1, 60), (2, 80), (3, 30), (1, 25), (2, 55), (3, 90)]):
        t = Transfer(i + 1, float(i), 1, 3, 0x01, 3, None, _fan_hub(ch, d))
        acts.append(Action(f"fan {ch} {d}", i - 0.1, i + 0.1, [t]))
    p = infer(acts)
    c = p.commands[0]
    f = {x.offset: x for x in c.fields}
    assert f[2].kind == "value" and f[2].pow2 and f[2].index == 0
    assert f[3].kind == "value" and (f[3].select, f[3].stride, f[3].index) == (0, 1, 1)
    assert 4 not in f and 5 not in f and c.confidence == 1.0
    assert any("bytes 3-5 take value[1], one byte per value of value[0]" in n for n in c.notes)
    for ch, d in ((1, 100), (2, 0), (3, 47)):
        assert c.encode(ch, d) == _fan_hub(ch, d)
    path = tmp_path / "hub_driver.py"
    path.write_text(generate(p), encoding="utf-8")
    usb = mock.MagicMock()
    with mock.patch.dict("sys.modules", {"usb": usb, "usb.core": usb.core}):
        spec = importlib.util.spec_from_file_location("hub_driver", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    dev = mock.MagicMock()
    dev.__iter__ = lambda self: iter([])
    d = mod.Device(dev)
    d.set_fan(2, 73)
    d.set_fan(3, 12)
    assert [bytes(x.args[1]) for x in dev.write.call_args_list] == [_fan_hub(2, 73), _fan_hub(3, 12)]


def test_two_channels_bit_is_linear():
    """With only two channels seen, 1 and 2 are as well a plain value as a bit: no one-hot claim."""
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer
    acts = []
    for i, (ch, d) in enumerate([(1, 60), (2, 80), (1, 25), (2, 55)]):
        t = Transfer(i + 1, float(i), 1, 3, 0x01, 3, None, _fan_hub(ch, d))
        acts.append(Action(f"fan {ch} {d}", i - 0.1, i + 0.1, [t]))
    c = infer(acts).commands[0]
    f = {x.offset: x for x in c.fields}
    assert not f[2].pow2 and f[3].select == 0
    assert c.encode(2, 33) == _fan_hub(2, 33)


def test_snap_to_the_times_the_device_knows():
    from usb_rea.infer import _snap
    # moved up: 3 -> 5, 7 -> 10, 45 -> 30 (the top one)
    assert _snap({0.0: 0, 1.0: 1, 3.0: 5, 5.0: 5, 7.0: 10, 10.0: 10, 45.0: 30}) == "up"
    # moved down: 4 -> 2, 12 -> 10
    assert _snap({1.0: 1, 2.0: 2, 4.0: 2, 10.0: 10, 12.0: 10}) == "down"
    # every value sent as it is is a line, and one value sent as it is says nothing about the units
    assert _snap({1.0: 1, 2.0: 2, 5.0: 5}) is None
    assert _snap({0.0: 0, 3.0: 5, 7.0: 10, 12.0: 15}) is None
    # a byte that is not the next known value either way
    assert _snap({0.0: 0, 1.0: 1, 3.0: 10, 5.0: 5, 7.0: 10}) is None


def test_nonlinear_threshold_steps_become_stepwise():
    from usb_rea.actions import Action
    from usb_rea.infer import _infer_command
    from usb_rea.pcap import Transfer

    def step(m):
        for cut, lv in ((45, 6), (23, 5), (13, 4), (8, 3), (3, 2), (1, 1)):
            if m >= cut:
                return lv
        return 0
    mins = (0, 1, 2, 3, 5, 7, 8, 10, 12, 13, 18, 22, 23, 30, 44, 45, 60, 90)
    items = [(Action(f"inactive {m}", 0, 0), Transfer(i + 1, float(i), 1, 0, "out", 2, b"", bytes([0x06, 0xC1, step(m), 0])))
             for i, m in enumerate(mins)]
    c = _infer_command("inactive", items, 4, [], {})
    f = {x.offset: x for x in c.fields}[2]
    assert f.kind == "lookup" and f.stepwise is True
    for m in range(100):
        assert c.encode(m) == bytes([0x06, 0xC1, step(m), 0])


def test_inner_header_checksum_detected():
    """Checksum covering an inner vendor payload after a >2-byte outer header (e.g. HID + HCI)."""
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer

    def pkt(cmd_id, seq, val):
        b = bytearray(20)
        b[0:6] = bytes([0x02, 0x0E, 0x01, 0x00, 0xFC, 0x0A])  # 6-byte outer HID+HCI header
        b[6:10] = bytes([0x96, 0xC3, 0x41, cmd_id])
        b[10] = 0x02
        b[11] = seq
        b[12] = 0x00
        b[13] = val
        b[14] = 0xFF
        b[15] = sum(b[6:15]) & 0xFF
        return bytes(b)

    acts = []
    seq = 2
    for i, v in enumerate((0, 10, 25, 40, 50)):
        t = Transfer(i + 1, float(i), 1, 3, 0x02, 3, None, pkt(0x23, seq, v))
        acts.append(Action(f"sidetone {v}", i - 0.1, i + 0.1, [t]))
        seq += 1
    for j, v in enumerate((0, 15, 30, 50)):
        i = j + 5
        t = Transfer(i + 1, float(i), 1, 3, 0x02, 3, None, pkt(0x24, seq, v))
        acts.append(Action(f"mic {v}", i - 0.1, i + 0.1, [t]))
        seq += 1

    proto = infer(acts)
    c = {x.name: x for x in proto.commands}["sidetone"]
    f = {x.offset: x for x in c.fields}
    assert f[11].kind == "counter" and f[11].step == 1
    assert f[13].kind == "value"
    assert f[15].kind == "checksum" and f[15].algo == "sum8" and f[15].covers == (6, 15)
    assert c.encode(33, seq=9) == pkt(0x23, 9, 33)

def test_crc16_usb_recognition_and_scaffold(tmp_path):
    """CRC-16/USB (poly 0x8005, init 0xFFFF, reflected, xorout 0xFFFF) is inferred and scaffolded."""
    from usb_rea.checksums import compute
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer

    assert compute("crc16_usb", b"123456789") == 0xB4C8

    def pkt(duty: int) -> bytes:
        body = bytearray(12)
        body[0] = 0x03
        body[1:4] = b"\x01\x02\x03"
        body[4:6] = (duty * 100).to_bytes(2, "big")
        crc = compute("crc16_usb", body[1:10])
        body[10:12] = crc.to_bytes(2, "big")
        return bytes(body)

    acts = []
    for i, duty in enumerate((0, 25, 50, 75, 100)):
        t = Transfer(i + 1, float(i), 1, 3, 0x01, 1, None, pkt(duty))
        acts.append(Action(f"pump {duty}", i - 0.1, i + 0.1, [t]))

    proto = infer(acts)
    c = proto.commands[0]
    ck = next(f for f in c.fields if f.kind == "checksum")
    assert ck.algo == "crc16_usb" and ck.width == 2 and ck.endian == "be" and ck.covers == (1, 10)
    assert c.encode(33) == pkt(33)

    mod_path = tmp_path / "crc16_usb_drv.py"
    mod_path.write_text(generate(proto), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("crc16_usb_drv", mod_path)
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append(bytes(data)) or len(data)
    drv.Device(fake).set_pump(67)
    assert sent == [pkt(67)]


def _u16be_duty(duties, little=False):
    """Aquacomputer Quadro style: mode byte, duty * 100 as a 16-bit number (centi-percent)."""
    from usb_rea.infer import infer
    from usb_rea.model import Action, Transfer
    acts = []
    for i, d in enumerate(duties):
        raw = (d * 100).to_bytes(2, "little" if little else "big")
        t = Transfer(i + 1, float(i), 1, 3, 0x01, 3, None, bytes([0x03, 0x00, 0x8B]) + raw + bytes(4))
        acts.append(Action(f"fan2 {d}", i - 0.1, i + 0.1, [t]))
    return infer(acts).commands[0]


def test_high_byte_of_u16_with_constant_bits_is_not_a_bitfield():
    """Duties 10, 30, 60 and 90 sent as duty * 100 (u16be) give high bytes 0x03, 0x0b, 0x17 and
    0x23, which always have bits 0-1 set: not a bitfield packed beside constant bits."""
    c = _u16be_duty([10, 30, 60, 90])
    f = {x.offset: x for x in c.fields}
    assert f[3].kind == "value" and (f[3].width, f[3].endian) == (2, "be")
    assert (f[3].scale, f[3].bias) == (100, 0)
    assert 4 not in f or f[4].kind != "value"
    assert c.encode(45)[3:5] == (4500).to_bytes(2, "big")
    assert c.encode(100)[3:5] == (10000).to_bytes(2, "big")


def test_swapped_bytes_that_also_fit_do_not_flip_the_byte_order():
    """For duties that are multiples of 5 (except 0), the byte-swapped duty * 100 is exactly
    65535 - 614 * duty, so both byte orders fit. The real order has the slower high byte."""
    c = _u16be_duty([10, 30, 60, 90, 100])
    f = {x.offset: x for x in c.fields}
    assert (f[3].width, f[3].endian, f[3].scale, f[3].bias) == (2, "be", 100, 0)
    assert c.encode(45)[3:5] == (4500).to_bytes(2, "big")

    c = _u16be_duty([10, 30, 60, 90, 100], little=True)
    f = {x.offset: x for x in c.fields}
    assert (f[3].width, f[3].endian, f[3].scale, f[3].bias) == (2, "le", 100, 0)
    assert c.encode(45)[3:5] == (4500).to_bytes(2, "little")
