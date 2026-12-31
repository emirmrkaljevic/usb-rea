"""Multi-packet transactions: an action that sends several packets (e.g. set + commit)."""
import importlib.util
from unittest import mock

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import capture_from_messages

EP = ("bulk", 0x02)


def lcd(name, *v):
    if name == "backlight":   # write value, then a constant "apply" packet
        return [bytes([0x12, 0x34, int(v[0]), 0x00]), bytes([0x12, 0x99, 0x01, 0x00])]
    if name == "color":       # select register, write RGB, apply with sum8 checksum
        rgb = bytes(int(x) for x in v)
        return [bytes([0x20, 0x01]), bytes([0x21]) + rgb, bytes([0x22, sum(rgb) & 0xFF])]
    return [bytes([0x30, int(v[0])])]   # rotate: single packet


ACTIONS = [("backlight", 0), ("backlight", 40), ("backlight", 100), ("color", 255, 0, 0),
           ("color", 0, 128, 255), ("color", 9, 8, 7), ("rotate", 0), ("rotate", 1), ("rotate", 2)]


def capture(tmp_path):
    msgs = [(" ".join([a[0], *map(str, a[1:])]), lcd(*a), EP) for a in ACTIONS]
    cap, _ = capture_from_messages(tmp_path / "lcd.pcap", msgs, 0x1234, 0x5678)
    return analyze(cap), cap


def test_transaction_structure(tmp_path):
    p, _ = capture(tmp_path)
    c = {c.name: c for c in p.commands}
    assert set(c) == {"backlight", "color", "rotate"}
    assert len(c["backlight"].steps) == 1 and len(c["color"].steps) == 2 and c["rotate"].steps == []
    assert all(x.confidence == 1.0 for x in p.commands)
    commit = {f.offset: f for f in c["color"].steps[1].fields}
    assert commit[1].kind == "checksum" and commit[1].source == 1 and commit[1].algo == "sum8"


def test_transaction_encodes_unseen_values(tmp_path):
    p, _ = capture(tmp_path)
    c = {c.name: c for c in p.commands}
    assert c["backlight"].encode_all(70) == lcd("backlight", 70)
    assert c["color"].encode_all(1, 2, 3) == lcd("color", 1, 2, 3)
    assert c["rotate"].encode_all(3) == lcd("rotate", 3)


def test_transaction_report_and_driver(tmp_path):
    p, cap = capture(tmp_path)
    md = render(p, str(cap))
    assert "## `color [packet 3]`" in md and "multi-packet transaction: 3 packets" in md
    path = tmp_path / "lcd_drv.py"
    path.write_text(generate(p), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("lcd_drv", path)
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append(bytes(data)) or len(data)
    d = drv.Device(fake)
    d.set_color(10, 20, 30)
    d.set_backlight(55)
    assert sent == lcd("color", 10, 20, 30) + lcd("backlight", 55)


def volume(level):
    """'volume 0' only sends the on/off packet; any other level sends it with 01, then the level."""
    if level == 0:
        return [bytes([0x40, 0x10, 0x00, 0x00])]
    return [bytes([0x40, 0x10, 0x01, 0x00]), bytes([0x40, 0x11, level, 0x00])]


def test_zero_sends_only_the_first_packet(tmp_path):
    levels = (80, 20, 0, 55, 100, 0, 35, 70)
    msgs = [(f"volume {v}", volume(v), EP) for v in levels]
    cap, _ = capture_from_messages(tmp_path / "vol.pcap", msgs, 0x1234, 0x5678)
    p = analyze(cap)
    (c,) = p.commands
    on = next(f for f in c.fields if f.offset == 2)
    assert on.kind == "lookup" and on.table == {0.0: 0}  # 0x01 for any other value
    assert c.steps[0].skip_zero and not c.skip_zero
    assert not any("differently shaped" in n for n in c.notes)
    for v in range(101):
        assert c.encode_all(v) == volume(v)
    assert "for 0 the app sent only packet 1 of 2" in render(p, str(cap))
    path = tmp_path / "vol_drv.py"
    path.write_text(generate(p), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("vol_drv", path)
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append(bytes(data)) or len(data)
    d = drv.Device(fake)
    d.set_volume(0)
    d.set_volume(42)
    assert sent == volume(0) + volume(42)


def test_pause_between_packets_is_kept(tmp_path):
    # a device that drops a packet sent right after another: the app always waits 100 ms in between.
    # Before, the driver wrote the packets back to back
    msgs = [(" ".join([a[0], *map(str, a[1:])]), lcd(*a), EP) for a in ACTIONS]
    cap, _ = capture_from_messages(tmp_path / "slow.pcap", msgs, 0x1234, 0x5678, gap=0.1)
    p = analyze(cap)
    c = {c.name: c for c in p.commands}
    assert [x.wait for x in c["color"].steps] == [0.1, 0.1] and c["color"].wait is None
    assert "the app always paused at least 100 ms before a later packet" in render(p, str(cap))
    path = tmp_path / "slow_drv.py"
    path.write_text(generate(p), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("slow_drv", path)
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append(("write", bytes(data))) or len(data)
    with mock.patch.object(drv.time, "sleep", side_effect=lambda s: sent.append(("sleep", s))):
        drv.Device(fake).set_color(10, 20, 30)
    a, b, c3 = lcd("color", 10, 20, 30)
    assert sent == [("write", a), ("sleep", 0.1), ("write", b), ("sleep", 0.1), ("write", c3)]


def test_packets_written_back_to_back_get_no_pause(tmp_path):
    p, cap = capture(tmp_path)   # 20 ms apart: just how fast the app writes
    assert all(x.wait is None for c in p.commands for x in c.steps)
    assert "paused" not in render(p, str(cap)) and "'wait'" not in generate(p)


def test_single_sample_fixed_multi_packet_transaction(tmp_path):
    """A fixed multi-packet action captured once (e.g. reset + begin + state + commit to turn
    an LED channel off) must keep all of its packets instead of truncating to packet 1."""
    pkts = [
        bytes([0x37, 0x00, 0x00, 0x00]),
        bytes([0x34, 0x00, 0x00, 0x00]),
        bytes([0x38, 0x00, 0x01, 0x00]),
        bytes([0x33, 0xFF, 0x00, 0x00]),
    ]
    cap, _ = capture_from_messages(tmp_path / "fixed_tx.pcap", [("led1_off", pkts, EP)], 0x1234, 0x5678)
    p = analyze(cap)
    (c,) = p.commands
    assert c.name == "led1_off"
    assert len(c.steps) == 3
    assert c.encode_all() == pkts
    path = tmp_path / "fixed_tx_drv.py"
    path.write_text(generate(p), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("fixed_tx_drv", path)
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    sent = []
    fake = mock.MagicMock()
    fake.__iter__.return_value = []
    fake.write.side_effect = lambda ep, data: sent.append(bytes(data)) or len(data)
    drv.Device(fake).set_led1_off()
    assert sent == pkts
