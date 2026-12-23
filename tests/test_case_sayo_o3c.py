"""Case: SayoDevice O3C lighting command, a word sum stored in the middle of its own frame.

Frames from capture/o3c.pcap in https://github.com/storagebits/sayo-rea, MIT licensed,
Copyright (c) 2026 storagebits (see tests/data/SOURCES.md). Only the eight brightness and speed
writes are kept, with their trailing zeros stripped here and padded back to 1024 bytes.

Frame: 22 12 | checksum u16le | length u16le | ... ; the checksum is the sum of every 16-bit
little-endian word of the frame except itself.
"""
import pytest

from usb_rea.checksums import compute, covered
from usb_rea.dissector import generate as dissector
from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import capture_from_messages

_LIGHT = "340026007300ff010500"
_TAIL = "00" * 32 + "ffff000096729672"

FRAMES = [
    ("brightness 10", "22123f04" + _LIGHT + "210a" + _TAIL),
    ("brightness 75", "22123f45" + _LIGHT + "214b" + _TAIL),
    ("brightness 90", "22123f54" + _LIGHT + "215a" + _TAIL),
    ("brightness 3", "22123ffd" + _LIGHT + "2103" + _TAIL),
    ("speed 10", "221228fd" + _LIGHT + "0a03" + _TAIL),
    ("speed 60", "22125afd" + _LIGHT + "3c03" + _TAIL),
    ("speed 95", "22127dfd" + _LIGHT + "5f03" + _TAIL),
    ("speed 4", "221222fd" + _LIGHT + "0403" + _TAIL),
]


def frame(hexa):
    return bytes.fromhex(hexa).ljust(1024, b"\0")


def word_sum(data):
    return sum(int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2) if i != 2) & 0xFFFF


def build(tmp_path):
    msgs = [(label, frame(h), ("interrupt", 0x02)) for label, h in FRAMES]
    cap, _ = capture_from_messages(tmp_path / "o3c.pcap", msgs, 0x8089, 0x0009)
    return analyze(cap)


def test_word_sum_algorithm():
    assert compute("sum16w_le", bytes.fromhex("01020304")) == 0x0604
    assert compute("sum16w_le", bytes.fromhex("010203")) == 0x0204
    for _, h in FRAMES:
        data = frame(h)
        got = compute("sum16w_le", covered(data, (0, 1024), 2, 2))
        assert got == word_sum(data) == int.from_bytes(data[2:4], "little")


@pytest.mark.parametrize("name,at", [("brightness", 15), ("speed", 14)])
def test_word_sum_recovered_and_driven(tmp_path, name, at):
    proto = build(tmp_path)
    command = {c.name: c for c in proto.commands}[name]
    check = next(f for f in command.fields if f.kind == "checksum")
    assert (check.offset, check.width, check.endian) == (2, 2, "le")
    assert check.algo == "sum16w_le" and check.covers == (0, 1024)
    assert not any(f.kind in ("lookup", "value") and f.offset in (2, 3) for f in command.fields)

    template = bytearray(frame(dict(FRAMES)[f"{name} 10"]))
    scope = {}
    exec(compile(generate(proto), "driver.py", "exec"), scope)
    for value in (1, 42, 100, 200):   # never captured
        template[at] = value
        template[2:4] = word_sum(template).to_bytes(2, "little")
        assert command.encode(value) == bytes(template)
        assert scope["encode"](scope[name.upper()], (value,)) == bytes(template)


def test_word_sum_in_dissector(tmp_path):
    lua = dissector(build(tmp_path))
    assert "own = true" in lua and "sumwords(d)" in lua
