import struct

import pytest

from usb_rea.pcap import iter_packets, read_transfers, find_ids
from usb_rea.synth import make_capture, encode, VID, PID


def test_parse_synthetic(tmp_path):
    cap, _ = make_capture(tmp_path / "lamp.pcap")
    ts = read_transfers(cap)
    outs = [t for t in ts if t.is_out and t.data]
    assert len(outs) == 10
    assert outs[2].data == encode("brightness", 50)
    assert outs[2].endpoint == 0x01 and outs[2].kind == "bulk"
    assert find_ids(ts) == {5: (VID, PID)}
    # frame numbers are 1-based and increasing
    assert ts[0].frame >= 1 and all(a.frame < b.frame for a, b in zip(ts, ts[1:]))


def test_parse_control_transport(tmp_path):
    cap, _ = make_capture(tmp_path / "lamp.pcap", transport="control")
    outs = [t for t in read_transfers(cap) if t.is_out and t.data]
    assert outs[0].kind == "control" and outs[0].setup[:2] == b"\x21\x09"
    assert outs[0].data[0] == 0xAA


def test_pcapng(tmp_path):
    import struct
    cap, _ = make_capture(tmp_path / "lamp.pcap", noise=False)
    raw = cap.read_bytes()
    # convert pcap -> pcapng by hand
    def blk(t, body):
        body += b"\x00" * (-len(body) % 4)
        n = 12 + len(body)
        return struct.pack("<II", t, n) + body + struct.pack("<I", n)
    out = blk(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    out += blk(1, struct.pack("<HHI", 220, 0, 65535))
    off = 24
    while off < len(raw):
        s, us, inc, orig = struct.unpack("<IIII", raw[off:off + 16])
        tsv = s * 1_000_000 + us
        out += blk(6, struct.pack("<IIIII", 0, tsv >> 32, tsv & 0xFFFFFFFF, inc, orig) + raw[off + 16:off + 16 + inc])
        off += 16 + inc
    p = tmp_path / "lamp.pcapng"
    p.write_bytes(out)
    a = [t.data for t in read_transfers(cap)]
    b = [t.data for t in read_transfers(p)]
    assert a == b


def _blk(t, body):
    body += b"\x00" * (-len(body) % 4)
    n = 12 + len(body)
    return struct.pack("<II", t, n) + body + struct.pack("<I", n)


_SHB = _blk(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))


@pytest.mark.parametrize("raw, words", [
    # pcap global header cut short
    (b"\xd4\xc3\xb2\xa1" + b"\x00" * 10, "truncated pcap"),
    # packet header says 64 bytes, only 10 are in the file
    (b"\xd4\xc3\xb2\xa1" + b"\x00" * 16 + struct.pack("<I", 220)
     + struct.pack("<IIII", 1, 0, 64, 64) + b"A" * 10, "truncated pcap"),
    # pcapng packet block shorter than its fixed header
    (_SHB + _blk(6, b"\x00" * 4), "damaged pcapng"),
    # pcapng captured length larger than the block holds
    (_SHB + _blk(6, struct.pack("<IIIII", 0, 0, 0, 64, 64) + b"ABCD"), "truncated pcapng"),
    # pcapng block length running past the end of the file
    (_SHB + struct.pack("<II", 6, 1000) + b"\x00" * 20, "truncated pcapng"),
])
def test_truncated_capture_is_a_clean_error(tmp_path, raw, words):
    p = tmp_path / "cut.pcap"
    p.write_bytes(raw)
    with pytest.raises(ValueError, match=words):
        list(iter_packets(p))


def test_simple_packet_block_drops_its_padding(tmp_path):
    p = tmp_path / "simple.pcapng"
    p.write_bytes(_SHB + _blk(3, struct.pack("<I", 5) + b"HELLO"))
    assert [raw for _n, _ts, _lt, raw in iter_packets(p)] == [b"HELLO"]
