"""Pure-Python pcap/pcapng reader for USB captures.

Supported link types:
  189 LINKTYPE_USB_LINUX           (usbmon, 48-byte header)
  220 LINKTYPE_USB_LINUX_MMAPPED   (usbmon, 64-byte header)
  249 LINKTYPE_USBPCAP             (Windows USBPcap)
"""
from __future__ import annotations
import struct
import zlib
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from .model import Transfer

LINUX, LINUX_MMAPPED, USBPCAP = 189, 220, 249

MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024  # 64 MB
_MAX_GZIP_LAYERS = 3


def gunzip_limited(data: bytes, limit: int | None = None) -> bytes:
    """Decompress one gzip member stream, reading at most limit + 1 bytes of output."""
    import gzip
    import io
    if limit is None:
        limit = MAX_DECOMPRESSED_BYTES
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
        out = gz.read(limit + 1)
    if len(out) > limit:
        raise ValueError(f"decompressed capture exceeds the {limit // (1024 * 1024)} MB size limit")
    return out


PCAP_MAGICS = (b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4", b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d")
PCAPNG_MAGIC = b"\x0a\x0d\x0d\x0a"
CUT_OFF_WARNING = (
    "The end of the capture was cut off, so the incomplete last part was ignored. "
    "All complete packets were kept."
)
_CLI_CAPTURE_WARNING: ContextVar[list[str] | None] = ContextVar("cli_capture_warning", default=None)


class CaptureFormatError(ValueError):
    """A capture whose header or internal structure cannot be read."""

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(detail)


_BAD_HEADER = "the beginning of the capture file is incomplete or damaged, so the file cannot be read."


def _damaged(off: int) -> CaptureFormatError:
    return CaptureFormatError(
        f"the capture file is damaged (at byte {off}). Use another copy of the capture or make a new recording."
    )


def iter_packets(path: str | Path, warnings: list[str] | None = None) -> Iterator[tuple[int, float, int, bytes]]:
    """Yield (frame_no, ts, linktype, raw) for each packet."""
    name = Path(path).name
    data = Path(path).read_bytes()
    layers = 0
    while data[:2] == b"\x1f\x8b":  # capture.pcapng.gz, as public capture collections often ship them
        layers += 1
        if layers > _MAX_GZIP_LAYERS:
            raise ValueError(f"{name}: gzip file is nested too deeply")
        try:
            data = gunzip_limited(data)
        except ValueError as e:
            raise ValueError(f"{name}: {e}") from None
        except (OSError, EOFError, zlib.error) as e:
            raise ValueError(f"{name}: damaged gzip file ({e})") from None
    try:
        end = yield from _parse_capture(data, name)
    except CaptureFormatError as err:
        named = CaptureFormatError(err.detail)
        named.args = (f"{name}: {err.detail}",)
        raise named from None
    if end < len(data):
        if warnings is not None and CUT_OFF_WARNING not in warnings:
            warnings.append(CUT_OFF_WARNING)
        cli = _CLI_CAPTURE_WARNING.get()
        if cli is not None and not cli:
            cli.append(CUT_OFF_WARNING)


def _parse_capture(data: bytes, name: str = "capture"):
    magic = data[:4]
    if magic in PCAP_MAGICS:
        return (yield from _iter_pcap(data))
    if magic == PCAPNG_MAGIC:
        return (yield from _iter_pcapng(data))
    raise ValueError(f"{name}: not a pcap/pcapng file")


def partial_header(data: bytes) -> bool:
    """True if a per-hub capture stopped before its initial file header was fully written."""
    if not data:
        return False
    if len(data) < 4:
        return any(m.startswith(data) for m in (*PCAP_MAGICS, PCAPNG_MAGIC))
    if data[:4] in PCAP_MAGICS:
        return len(data) < 24
    if data[:4] == PCAPNG_MAGIC:
        if len(data) < 12:
            return True
        bom = data[8:12]
        if bom not in (b"\x4d\x3c\x2b\x1a", b"\x1a\x2b\x3c\x4d"):
            return False
        e = "<" if bom == b"\x4d\x3c\x2b\x1a" else ">"
        size = struct.unpack(e + "I", data[4:8])[0]
        return size >= 28 and size % 4 == 0 and len(data) < size
    return False


def complete_part(data: bytes) -> tuple[bytes, bool]:
    """Return the complete records of an uncompressed capture and whether its end was cut off."""
    it = _parse_capture(data)
    while True:
        try:
            next(it)
        except StopIteration as done:
            end = done.value
            return data[:end], end < len(data)


def _iter_pcap(data: bytes):
    if len(data) < 24:
        raise CaptureFormatError(_BAD_HEADER)
    e = "<" if data[:4] in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1") else ">"
    nano = data[:4] in (b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d")
    linktype = struct.unpack(e + "I", data[20:24])[0]
    off, n = 24, 0
    while off < len(data):
        if off + 16 > len(data):
            break
        sec, frac, incl, _orig = struct.unpack(e + "IIII", data[off:off + 16])
        start = off + 16
        if incl > len(data) - start:
            break
        end = start + incl
        n += 1
        yield n, sec + frac / (1e9 if nano else 1e6), linktype, data[start:end]
        off = end
    return off


def _iter_pcapng(data: bytes):
    off, n = 0, 0
    e = "<"
    ifaces: list[tuple[int, float, int]] = []
    minimum = {0x0A0D0D0A: 28, 1: 20, 3: 16, 6: 32}
    while off < len(data):
        remaining = len(data) - off
        section = data[off:off + 4] == PCAPNG_MAGIC
        if remaining < (12 if section else 8):
            if off == 0:
                raise CaptureFormatError(_BAD_HEADER)
            break
        section_endian = e
        if section:
            bom = data[off + 8:off + 12]
            if bom == b"\x4d\x3c\x2b\x1a":
                section_endian = "<"
            elif bom == b"\x1a\x2b\x3c\x4d":
                section_endian = ">"
            else:
                raise CaptureFormatError(_BAD_HEADER) if off == 0 else _damaged(off)
        e = section_endian
        btype = 0x0A0D0D0A if section else struct.unpack(e + "I", data[off:off + 4])[0]
        blen = struct.unpack(e + "I", data[off + 4:off + 8])[0]
        if blen < minimum.get(btype, 12) or blen % 4:
            raise CaptureFormatError(_BAD_HEADER) if off == 0 else _damaged(off)
        end = off + blen
        if end > len(data):
            if off == 0:
                raise CaptureFormatError(_BAD_HEADER)
            break
        if struct.unpack(e + "I", data[end - 4:end])[0] != blen:
            raise CaptureFormatError(_BAD_HEADER) if off == 0 else _damaged(off)
        if section:
            ifaces = []
        body = data[off + 8:end - 4]
        if btype == 1:  # IDB
            lt, _reserved, snaplen = struct.unpack(e + "HHI", body[:8])
            res = 1e-6
            o = 8
            while o + 4 <= len(body):
                code, ln = struct.unpack(e + "HH", body[o:o + 4])
                if code == 0:
                    break
                if o + 4 + ln > len(body):
                    raise _damaged(off)
                if code == 9 and ln >= 1:
                    v = body[o + 4]
                    res = 2.0 ** -(v & 0x7F) if v & 0x80 else 10.0 ** -v
                o += 4 + ((ln + 3) & ~3)
            ifaces.append((lt, res, snaplen))
        elif btype == 6:  # EPB
            iid, hi, lo, cap, _orig = struct.unpack(e + "IIIII", body[:20])
            if cap > len(body) - 20:
                raise _damaged(off)
            lt, res, _snap = ifaces[iid] if iid < len(ifaces) else (LINUX_MMAPPED, 1e-6, 0)
            n += 1
            yield n, ((hi << 32) | lo) * res, lt, body[20:20 + cap]
        elif btype == 3:  # SPB
            lt, _res, snaplen = ifaces[0] if ifaces else (LINUX_MMAPPED, 1e-6, 0)
            original = struct.unpack(e + "I", body[:4])[0]
            cap = min(original, snaplen) if snaplen else original
            if cap > len(body) - 4:
                raise _damaged(off)
            n += 1
            yield n, 0.0, lt, body[4:4 + cap]
        off = end
    return off


_USBMON = struct.Struct("<QcBBBHccqiiII8s")  # first 48 bytes


def parse_usbmon(frame: int, ts: float, raw: bytes, hdr_len: int) -> Transfer | None:
    (_id, ev, xtype, ep, dev, bus, flag_setup, _fd, sec, usec, status,
     _length, len_cap, setup) = _USBMON.unpack(raw[:48])
    payload = raw[hdr_len:hdr_len + len_cap]
    ev = ev.decode("latin1")
    is_in = bool(ep & 0x80)
    has_setup = flag_setup == b"\x00" and xtype == 2 and ev == "S"
    if ev == "S":
        # OUT data travels on submission; control submissions carry the setup packet.
        if is_in and not has_setup:
            return None
        if xtype == 2 and has_setup and setup[0] & 0x80:
            # control IN request: keep setup, data arrives on completion
            return Transfer(frame, ts, bus, dev, ep | 0x80, xtype, setup, b"")
        return Transfer(frame, ts, bus, dev, ep & 0x7F, xtype, setup if has_setup else None, payload)
    if ev == "C" and is_in and payload:
        return Transfer(frame, ts, bus, dev, ep, xtype, None, payload)
    return None


_USBPCAP = struct.Struct("<HQIHBHHBBI")  # 27 bytes


def parse_usbpcap(frame: int, ts: float, raw: bytes) -> Transfer | None:
    hlen, _irp, _st, _fn, info, bus, dev, ep, xtype, dlen = _USBPCAP.unpack(raw[:27])
    completion = bool(info & 1)
    is_in = bool(ep & 0x80)
    payload = raw[hlen:hlen + dlen]
    setup = None
    if xtype == 2:
        stage = raw[27] if len(raw) > 27 else 0
        if stage == 0:  # setup stage: 8-byte setup packet in payload
            setup, payload = payload[:8], payload[8:]
            if completion:
                return None
            if setup and setup[0] & 0x80:
                return Transfer(frame, ts, bus, dev, ep | 0x80, xtype, setup, b"")
            return Transfer(frame, ts, bus, dev, ep & 0x7F, xtype, setup, payload)
        if stage in (1, 3):  # data stage, or USBPcap's "complete" record with the IN data
            if is_in and completion and payload:
                return Transfer(frame, ts, bus, dev, ep | 0x80, xtype, None, payload)
            return None
        return None
    if not is_in and not completion and payload:
        return Transfer(frame, ts, bus, dev, ep, xtype, None, payload)
    if is_in and completion and payload:
        return Transfer(frame, ts, bus, dev, ep, xtype, None, payload)
    return None


def read_transfers(path: str | Path, warnings: list[str] | None = None) -> list[Transfer]:
    out: list[Transfer] = []
    for frame, ts, lt, raw in iter_packets(path, warnings=warnings):
        t = None
        if lt == LINUX_MMAPPED and len(raw) >= 64:
            t = parse_usbmon(frame, ts, raw, 64)
        elif lt == LINUX and len(raw) >= 48:
            t = parse_usbmon(frame, ts, raw, 48)
        elif lt == USBPCAP and len(raw) >= 27:
            t = parse_usbpcap(frame, ts, raw)
        if t is not None:
            out.append(t)
    return out


def find_ids(transfers: list[Transfer]) -> dict[int, tuple[int, int]]:
    """Find (VID, PID) per device address from GET_DESCRIPTOR(DEVICE) responses."""
    ids: dict[int, tuple[int, int]] = {}
    pending: dict[int, bool] = {}
    for t in transfers:
        if t.xfer_type != 2:
            continue
        if t.setup and t.setup[1] == 6 and t.setup[3] == 1:
            pending[t.device] = True
        elif pending.get(t.device) and len(t.data) >= 12 and t.data[1] == 1:
            ids[t.device] = struct.unpack("<HH", t.data[8:12])
            pending[t.device] = False
    return ids
