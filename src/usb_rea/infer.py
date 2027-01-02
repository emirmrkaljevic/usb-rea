"""Per-action diffing and protocol inference. Every claim carries frame evidence.

Byte roles: const, command, value (linear, 8/16/32-bit LE/BE), bitfield (packed bits),
lookup (value->byte table), counter (increments per message), checksum (sum/xor/CRC8/CRC16),
unknown. Device replies (see responses.py) add echo (copy of a query byte) and reading
(varies on its own, no label to explain it; named and scaled when 'seen' markers fit it).
"""
from __future__ import annotations
from collections import Counter, defaultdict
import re
from dataclasses import dataclass, field, asdict, replace

from .actions import commands_of
from .checksums import CHECKSUMS, compute, covered
from .model import Action, Transfer


@dataclass
class Field:
    offset: int
    kind: str                 # const | command | value | bitfield | lookup | counter | checksum | echo | reading | unknown
    width: int = 1
    endian: str = "le"
    const: int | None = None
    index: int = 0            # which number of the action label drives this field
    scale: float | None = None   # value/bitfield and named reading: raw = value * scale + bias
    bias: float | None = None
    table: dict | None = None      # lookup: value -> byte; named mode reading: raw -> label shown by the app
    other: int | None = None       # lookup: the byte for every value not in the table (an on flag for value != 0)
    stepwise: bool = False         # lookup: a value not in the table sends the byte of the nearest captured one (steps)
    snap: str | None = None        # lookup: the byte is the value moved "up" (or "down") to the next one the device knows
    step: int | None = None
    algo: str | None = None
    covers: tuple[int, int] | None = None
    source: int | None = None  # checksum over an earlier packet of the same transaction
    bit_offset: int | None = None   # LSB of packed field within the width bytes
    bit_width: int | None = None
    echo: int | None = None         # reply byte that repeats this byte of the query
    limits: tuple[int, int] | None = None  # observed min/max of a reading
    name: str | None = None         # reading named after what the vendor app showed ('seen rpm 1180')
    signed: bool = False            # named reading read as two's complement (i8/i16), e.g. 'seen temp -5'
    frac: int | None = None         # named reading: byte offset + byte frac_offset / frac (tenths: 10, hundredths: 100)
    frac_offset: int | None = None  # byte holding tenths/hundredths when not adjacent (offset + 1)
    linear11: bool = False          # named reading: 16-bit LE PMBus LINEAR11 (5-bit signed exp, 11-bit signed mantissa)
    ratio: tuple[int, int] | None = None  # named reading: value = (raw - bias) * ratio[0] // ratio[1] (the app drops the fraction)
    curve: list | None = None       # named reading: (raw, shown) points; straight between them, the fraction dropped
    clamp: tuple | None = None      # named reading: (lo, hi) the app holds the value within (either may be None)
    blank: tuple | None = None      # named reading: (lo, hi, word) the app shows word, not a number, for raw < lo or raw > hi
    pow2: bool = False              # value: raw = 1 << round(value * scale + bias) (one bit per channel)
    select: int | None = None       # value: the byte moves with value[select] (one byte per channel)
    stride: int | None = None       #   byte = offset + stride * (value[select] - origin)
    origin: float | None = None
    cap: int | None = None          # value: the device stops at this byte; the formula never sends more
    wrap: tuple[int, int] | None = None  # counter: (lowest, highest) byte it cycles through, e.g. 1..31
    observed: list = field(default_factory=list)
    frames: list[int] = field(default_factory=list)

    def describe(self) -> str:
        if self.width == 4:
            w = f"{'iu'[not self.signed]}32{self.endian} "
        elif self.width == 2:
            w = f"{'iu'[not self.signed]}16{self.endian} "
        else:
            w = "i8 " if self.signed else ""
        if self.kind in ("const", "command"):
            return f"0x{self.const:02x}"
        if self.kind == "value":
            v = "value" if self.index == 0 else f"value[{self.index}]"
            expr = f"round({v} * {self.scale:g} + {self.bias:g})"
            if self.pow2:
                return f"1 << {expr}"
            if self.select is not None:
                sel = "value" if self.select == 0 else f"value[{self.select}]"
                at = sel if self.origin == 0 else f"({sel} - {self.origin:g})"
                at = at if self.stride == 1 else f"{self.stride} * {at}"
                return f"{w}{expr} at byte {self.offset} + {at}, the other bytes 0"
            if self.cap is not None:
                expr = f"min({expr}, {self.cap})"
            if self.table:
                seen = ", ".join(f"{k:g}→0x{v:0{2 * self.width}x}" for k, v in sorted(self.table.items()))
                return f"{w}{expr}, sent as captured for {seen}"
            return f"{w}{expr}"
        if self.kind == "bitfield":
            v = "value" if self.index == 0 else f"value[{self.index}]"
            expr = f"round({v} * {self.scale:g} + {self.bias:g})"
            span = f"u{8 * self.width}{self.endian} " if self.width > 1 else ""
            return f"{span}bits[{self.bit_offset}:{self.bit_offset + self.bit_width}] = {expr}"
        if self.kind == "lookup":
            if self.other is not None:
                v = "value" if self.index == 0 else f"value[{self.index}]"
                return f"0x{self.other:02x} if {v} != 0, else 0x{self.table[0.0]:02x} (on flag)"
            if self.snap:
                known = ", ".join(f"{b}" for b in sorted(set(self.table.values())))
                return f"value moved {self.snap} to the next of {known}"
            if self.stepwise:
                return "steps " + ", ".join(f"{a:g}..{b:g}→0x{v:02x}" for a, b, v in _step_runs(self.table))
            return "lookup " + ", ".join(f"{k:g}→0x{v:02x}" for k, v in sorted(self.table.items()))
        if self.kind == "counter":
            if self.wrap:
                off = f", offset {self.bias:+g}" if self.bias else ""
                return f"counter (+{self.step} per message{off}, wraps {self.wrap[0]}..{self.wrap[1]})"
            return f"counter (+{self.step} per message)"
        if self.kind == "echo":
            return f"= query byte {self.echo}" + (f" (0x{self.const:02x})" if self.const is not None else "")
        if self.kind == "reading" and self.name and self.table is not None:
            bits = f"bits[{self.bit_offset}:{self.bit_offset + self.bit_width}] " if self.bit_width else ""
            return f"{bits}{self.name}: " + ", ".join(f"0x{k:02x} = {v}" for k, v in sorted(self.table.items()))
        if self.kind == "reading" and self.name and self.bit_width == 1:
            return f"bit {self.bit_offset}: {self.name} (1 = on)"
        if self.kind == "reading" and self.name and self.bit_width:
            return f"bits[{self.bit_offset}:{self.bit_offset + self.bit_width}] {self.name}, seen {self.limits[0]}..{self.limits[1]}"
        if self.kind == "reading" and self.name and self.blank and not self.bit_width:
            lo, hi, word = self.blank
            out = replace(self, blank=None).describe()
            return out + (f"; {word} below {lo}" if lo is not None else "") + (f"; {word} above {hi}" if hi is not None else "")
        if self.kind == "reading" and self.name and self.linear11:
            return f"linear11 {self.name}, seen {self.limits[0]:g}..{self.limits[1]:g}"
        if self.kind == "reading" and self.name and self.frac:
            fo = self.frac_offset if self.frac_offset is not None else self.offset + 1
            return (f"{self.name} = byte {self.offset} + byte {fo} / {self.frac}, "
                    f"seen {self.limits[0]:g}..{self.limits[1]:g}")
        if self.kind == "reading" and self.name and self.curve:
            pts = ", ".join(f"{x}→{y}" for x, y in self.curve)
            return f"{w or 'u8 '}{self.name} = straight lines through {pts}, seen {self.limits[0]}..{self.limits[1]}"
        if self.kind == "reading" and self.name:
            held = ""
            if self.clamp:
                lo, hi = self.clamp
                held = (f", held within {lo:g}..{hi:g}" if lo is not None and hi is not None else
                        f", never below {lo:g}" if lo is not None else f", never above {hi:g}")
            return f"{w or 'u8 '}{self.name} = {formula(self.scale, self.bias, self.ratio)}{held}, seen {self.limits[0]}..{self.limits[1]}"
        if self.kind == "reading":
            return f"{w or 'u8 '}reading, seen {self.limits[0]}..{self.limits[1]}"
        if self.kind == "checksum":
            src = f"packet{self.source + 1}" if self.source is not None else "bytes"
            own = self.source is None and self.covers[0] <= self.offset < self.covers[1]
            zeroed = f" with bytes {self.offset}..{self.offset + self.width - 1} as 0" if own else ""
            return f"{w}{self.algo}({src}[{self.covers[0]}:{self.covers[1]}]{zeroed})"
        return "?"


def formula(scale: float, bias: float, ratio: tuple[int, int] | None = None) -> str:
    """How to get the displayed value back from raw = value * scale + bias, or with whole numbers,
    (raw - bias) * n // d, where the app drops the fraction."""
    s = "raw" if not bias else f"(raw {'-' if bias > 0 else '+'} {abs(bias):g})"
    if ratio:
        n, d = ratio
        return s + (f" * {n}" if n != 1 else "") + f" // {d}"
    return s.strip("()") if scale == 1 else f"{s} / {scale:g}"


def curve_value(raw: int, pts: list) -> int:
    """What an app shows for raw through calibration points: the end value outside them, and between
    two points the lower one's value plus its share of the step, the fraction dropped (C's int())."""
    if raw <= pts[0][0]:
        return pts[0][1]
    if raw >= pts[-1][0]:
        return pts[-1][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if raw <= x1:
            n = (raw - x0) * (y1 - y0)
            return y0 + (n // (x1 - x0) if n >= 0 else -(-n // (x1 - x0)))


def _step_runs(table: dict) -> list[tuple[float, float, int]]:
    """(lowest, highest captured value, byte) for each run of captured values that send one byte."""
    runs = []
    for k, v in sorted(table.items()):
        if runs and runs[-1][2] == v:
            runs[-1][1] = k
        else:
            runs.append([k, k, v])
    return [tuple(r) for r in runs]


def _nearest(table: dict, v: float) -> int:
    """The byte of the captured value nearest to v (the lower one on a tie)."""
    return table[min(table, key=lambda k: (abs(k - v), k))]


def _snap(table: dict) -> str | None:
    """The value itself, moved up (or down) to the next one the device knows: an inactive time of 7
    minutes sent as 10 when the headset only has 0, 1, 2, 5, 10, 15 and 30, and anything above the
    top one sent as the top one. The bytes seen are the times the device knows; at least two
    captured values have to be sent as they are and one moved, and three or more bytes."""
    known = sorted(set(table.values()))
    if len(known) < 3 or any(k != int(k) or k < 0 for k in table):
        return None
    if sum(table[k] == k for k in table) < 2 or all(table[k] == k for k in table):
        return None
    for way in ("up", "down"):
        if all(table[k] == snap_value(k, known, way) for k in table):
            return way
    return None


def snap_value(v: float, known: list[int], way: str) -> int:
    """v moved up (or down) to the next of the known bytes; past the last one, the last one."""
    if way == "up":
        return next((b for b in known if b >= v), known[-1])
    return next((b for b in reversed(known) if b <= v), known[0])


def _steps(table: dict) -> bool:
    """A level taken as a few steps by thresholds (below 26 is 0, below 51 is 1, ...): the byte only
    rises (or only falls) with the level, has three or more values, and each value is sent by two or
    more captured levels on average."""
    ys = [table[k] for k in sorted(table)]
    d = [b - a for a, b in zip(ys, ys[1:])]
    return len(set(ys)) >= 3 and len(ys) >= 2 * len(set(ys)) and (all(x >= 0 for x in d) or all(x <= 0 for x in d))


def _put(b: bytearray, f: Field, v: int):
    v &= (1 << (8 * f.width)) - 1
    b[f.offset:f.offset + f.width] = v.to_bytes(f.width, "little" if f.endian == "le" else "big")


def _get(d: bytes, off: int, width: int, endian: str, signed: bool = False) -> int:
    return int.from_bytes(d[off:off + width], "little" if endian == "le" else "big", signed=signed)


def _put_bits(b: bytearray, f: Field, v: int):
    """Pack v into bits [bit_offset : bit_offset+bit_width) of the field's byte span, the span read
    as one little- or big-endian integer (f.endian)."""
    bo, bw = f.bit_offset, f.bit_width
    order = "little" if f.endian == "le" else "big"
    v &= (1 << bw) - 1
    span = int.from_bytes(b[f.offset:f.offset + f.width], order)
    mask = ((1 << bw) - 1) << bo
    span = (span & ~mask) | (v << bo)
    b[f.offset:f.offset + f.width] = span.to_bytes(f.width, order)


def _get_bits(d: bytes, off: int, width: int, bit_offset: int, bit_width: int, endian: str = "le") -> int:
    span = int.from_bytes(d[off:off + width], "little" if endian == "le" else "big")
    return (span >> bit_offset) & ((1 << bit_width) - 1)


@dataclass
class Command:
    name: str
    endpoint: int
    xfer_type: int
    setup: bytes | None
    length: int
    fields: list[Field]
    confidence: float
    frames: list[int]
    samples: list[tuple[str, str, int]]
    notes: list[str] = field(default_factory=list)
    steps: list["Command"] = field(default_factory=list)  # follow-up packets of a multi-packet transaction
    requires: list | None = None   # states this command was only sent in (states.py)
    switch: dict | None = None     # a state the app switched to inside this action and back (states.py)
    skip_zero: bool = False        # follow-up packet the app did not send when the value was 0
    wait: float | None = None      # follow-up packet: the app always paused this long (s) before it
    role: str = ""                 # "" (normal) or "calibration" (per-scan search/offset loop)

    @property
    def arity(self) -> int:
        idx = [i for c in [self, *self.steps] for f in c.fields if f.kind in ("value", "bitfield", "lookup")
               for i in (f.index, f.index if f.select is None else f.select)]
        return max(idx) + 1 if idx else 0

    def template(self) -> bytes:
        b = bytearray(self.length)
        for f in self.fields:
            if f.kind in ("const", "command"):
                b[f.offset] = f.const
            elif f.kind == "bitfield" and f.const is not None:
                # plant constant bits outside the packed value
                b[f.offset:f.offset + f.width] = f.const.to_bytes(f.width, "little" if f.endian == "le" else "big")
        return bytes(b)

    def encode_all(self, *values, seq: int = 0) -> list[bytes]:
        """Every packet of the transaction, in order (the counter advances per packet)."""
        out: list[bytes] = []
        for i, c in enumerate([self, *self.steps]):
            if c.skip_zero and values and values[0] == 0:
                continue
            out.append(c.encode(*values, seq=seq + i, prev=out))
        return out

    def encode(self, *values, seq: int = 0, prev: list[bytes] | None = None) -> bytes:
        if self.role == "calibration" and self.samples and values:
            by_val: dict[float, bytes] = {}
            for label, hx, _ in self.samples:
                nums = re.findall(r"-?\d+(?:\.\d+)?", label)
                if nums:
                    by_val.setdefault(float(nums[0]), bytes.fromhex(hx))
            if by_val:
                v = float(values[0])
                return by_val[min(by_val, key=lambda k: (abs(k - v), k))]
        b = bytearray(self.template())
        for f in self.fields:
            if f.kind == "value" and f.pow2:
                _put(b, f, 1 << int(round(values[f.index] * f.scale + f.bias + 1e-9)))
            elif f.kind == "value" and f.select is not None:
                at = f.offset + f.stride * int(round(values[f.select] - f.origin))
                _put(b, replace(f, offset=at), int(round(values[f.index] * f.scale + f.bias + 1e-9)))
            elif f.kind == "value" and f.table and float(values[f.index]) in f.table:
                _put(b, f, f.table[float(values[f.index])])
            elif f.kind == "value":
                raw = int(round(values[f.index] * f.scale + f.bias + 1e-9))
                _put(b, f, raw if f.cap is None else min(raw, f.cap))
            elif f.kind == "bitfield":
                _put_bits(b, f, int(round(values[f.index] * f.scale + f.bias + 1e-9)))
            elif f.kind == "lookup" and f.stepwise:
                _put(b, f, _nearest(f.table, float(values[f.index])))
            elif f.kind == "lookup" and f.snap:
                _put(b, f, snap_value(float(values[f.index]), sorted(set(f.table.values())), f.snap))
            elif f.kind == "lookup":
                _put(b, f, f.table.get(float(values[f.index]), f.other) if f.other is not None
                     else f.table[float(values[f.index])])
            elif f.kind == "counter":
                _put(b, f, _counter_value(seq, f.step, f.bias, f.wrap))
        for f in self.fields:
            if f.kind == "checksum":
                src = b if f.source is None else prev[f.source]
                data = src[f.covers[0]:f.covers[1]] if f.source is not None else covered(src, f.covers, f.offset, f.width)
                _put(b, f, compute(f.algo, data))
        return bytes(b)


@dataclass
class Protocol:
    vid: int | None
    pid: int | None
    commands: list[Command]
    unmatched: list[str] = field(default_factory=list)
    hid: list[dict] = field(default_factory=list)   # filled by pipeline when the capture has HID descriptors
    background: list[dict] = field(default_factory=list)  # periodic polls/keep-alives set aside by the pipeline
    responses: list = field(default_factory=list)  # decoded device replies (responses.Response)
    observations: list = field(default_factory=list)  # 'seen ...' markers and the reply bytes they named
    handshake: list = field(default_factory=list)  # messages sent once before the first action (handshake.py)
    states: list = field(default_factory=list)  # commands only sent in one state of a mode command (states.py)
    switches: list = field(default_factory=list)  # state switches the app made inside an action (states.py)
    streams: list = field(default_factory=list)  # image streams to a screen, kept out of the commands (streams.py)

    def to_dict(self):
        d = asdict(self)
        if getattr(self, "capture_warning", ""):
            d["capture_warning"] = self.capture_warning
        for c in d["commands"] + [r["request"] for r in d["responses"] if r["request"]]:
            for x in [c, *c["steps"]]:
                x["setup"] = x["setup"].hex() if x["setup"] else None
        for r in d["responses"]:
            r["query_setup"] = r["query_setup"].hex() if r["query_setup"] else None
            r["reply_setup"] = r["reply_setup"].hex() if r["reply_setup"] else None
        return d


def _fit_linear(xs, ys):
    """Linear fit that must also survive leave-one-out (guards against rounding coincidences).
    A value captured twice is one piece of evidence, not two: all samples of a value are left out
    together, and the sample counts that allow rounding slack count distinct values."""
    fit = _fit_linear_raw(xs, ys)
    distinct = sorted(set(xs))
    if fit is None or len(distinct) < 3:
        return fit
    tol = 1 if len(distinct) >= 5 else 0
    # a level capped at the top step: a left-out value at the cap fits when the formula gives more
    top = max(ys) if fit == _shifted(xs, ys) else None
    for v in distinct:
        keep = [i for i, x in enumerate(xs) if x != v]
        sub = _fit_linear_raw([xs[i] for i in keep], [ys[i] for i in keep])
        if sub is None or any(abs(round(x * sub[0] + sub[1] + 1e-9) - y) > tol
                              and not (y == top and round(x * sub[0] + sub[1] + 1e-9) > y)
                              for x, y in zip(xs, ys) if x == v):
            return None
    return fit


def _fit_u16le_linear(xs, ys):
    """Linear (or aligned linear-ish) fit for a 16-bit LE field whose high byte changes with the value.
    Handles integer truncation in 16-bit quantities (e.g. scan_ys = round(dpi * 11.773)) and
    block-aligned 16-bit fields (e.g. 64-byte-aligned scan_bpl = 448, 704, 896, 1344) before
    single-byte fitting or lookup tables split the two bytes apart."""
    distinct = sorted(set(xs))
    if len(distinct) < 4 or max(ys) - min(ys) < 256:
        return None
    # Pass 1: exact-within-1 leave-one-out for 16-bit integer rounding
    fit = _fit_linear_raw(xs, ys)
    if fit is not None:
        ok = True
        for v in distinct:
            keep = [i for i, x in enumerate(xs) if x != v]
            sub = _fit_linear_raw([xs[i] for i in keep], [ys[i] for i in keep])
            if sub is None or any(abs(round(x * sub[0] + sub[1] + 1e-9) - y) > 1
                                  for x, y in zip(xs, ys) if x == v):
                ok = False
                break
        if ok:
            return fit
    # Pass 2: strictly monotonic, strongly linear (R^2 >= 0.985) 16-bit field (e.g. aligned stride/bpl)
    pairs = sorted((x, y) for x, y in zip(xs, ys))
    if len({x for x, _ in pairs}) != len(pairs):
        return None
    oy = [y for _, y in pairs]
    if not (all(a < b for a, b in zip(oy, oy[1:])) or all(a > b for a, b in zip(oy, oy[1:]))):
        return None
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    bias = my - slope * mx
    if abs(slope) < 1e-6:
        return None
    ss_res = sum((y - (x * slope + bias)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 - ss_res / syy
    span = max(ys) - min(ys)
    max_err = max(abs(y - (x * slope + bias)) for x, y in zip(xs, ys))
    if r2 >= 0.985 and max_err <= max(32.0, 0.08 * span):
        return (round(slope, 4), round(bias, 4))
    return None


def _one_hot(xs, col) -> tuple[float, float] | None:
    """A byte with one bit set, the bit picked by the value (a channel mask such as 1 << (fan - 1)).
    Three or more different bits are needed: with two, a linear fit is as good an answer."""
    if any(x is None for x in xs) or len(set(col)) < 3 or any(c == 0 or c & (c - 1) for c in col):
        return None
    fit = _fit_linear(xs, [c.bit_length() - 1 for c in col])
    return fit if _whole(fit) else None


def _slots(vals, datas, arity, free, frames) -> list[tuple[Field, list[int]]]:
    """A value written to a different byte for each channel: 'fan 2 60' puts 60 in byte 4, 'fan 3 60'
    in byte 5, and the other channels' bytes stay 0. The channel (value[j]) picks the byte, which moves
    by a fixed stride per channel; the written byte is linear in another value (value[k])."""
    out, used = [], set()
    n = len(datas[0]) if datas else 0
    for j in range(arity):
        xs = [v[j] if j < len(v) else None for v in vals]
        if any(x is None or not float(x).is_integer() for x in xs) or len(set(xs)) < 2:
            continue
        chans = sorted(set(xs))
        where_all = {}
        for c in chans:
            mine = [d for x, d in zip(xs, datas) if x == c]
            rest = [d for x, d in zip(xs, datas) if x != c]
            offs = [o for o in range(n) if o not in used and free(o) and any(d[o] for d in mine)
                    and all(d[o] == 0 for d in rest)]
            if not offs:
                break
            where_all[c] = offs
        if len(where_all) != len(chans) or len({len(v) for v in where_all.values()}) != 1:
            continue
        width = len(where_all[chans[0]])
        for r in range(width):
            where = {c: where_all[c][r] for c in chans}
            c0, o0 = chans[0], where[chans[0]]
            stride = (where[chans[1]] - o0) / (chans[1] - c0)
            if not stride.is_integer() or stride == 0 or any(where[c] != o0 + stride * (c - c0) for c in chans):
                continue
            for k in range(arity):
                if k == j:
                    continue
                ks = [v[k] if k < len(v) else None for v in vals]
                if any(x is None for x in ks):
                    continue
                fit = _fit_linear(ks, [d[where[x]] for x, d in zip(xs, datas)])
                if fit:
                    out.append((Field(o0, "value", index=k, scale=fit[0], bias=fit[1], select=j, stride=int(stride),
                                      origin=float(c0), frames=frames), sorted(where.values())))
                    used |= set(where.values())
                    break
    return out


def _whole(fit) -> bool:
    return bool(fit) and all(float(x).is_integer() for x in fit)


def _shifted(xs, ys):
    """A level divided by a power of two (level >> 5: 0..127 -> 0..3) that the device caps at its
    highest step, so the top of the range does not divide out (128 >> 5 is 4, the device takes 3).
    Every value below the cap has to divide exactly; values at the cap only have to reach it, and
    sit above every value that does not (they are kept as captured, see the misses below). Five
    distinct values and three distinct steps below the cap, like the other slack."""
    if len(set(xs)) < 5 or any(x < 0 or not float(x).is_integer() for x in xs) or min(ys) < 0:
        return None
    top = max(ys)
    below = [(x, y) for x, y in zip(xs, ys) if y < top]
    capped = [x for x, y in zip(xs, ys) if y == top]
    if len({y for _, y in below}) < 3 or max(x for x, _ in below) >= min(capped):
        return None
    for n in range(16):
        if all(int(x) >> n == y for x, y in below) and all(int(x) >> n >= top for x in capped):
            # level >> 0 is the level itself: sent as is up to the cap (sidetone 0..128 capped at 100)
            return (1 / (1 << n), -0.5) if n else (1, 0)
    return None


def _curve(table: dict) -> bool:
    """A level curve no formula fits (a log curve, for example): neighbouring levels may send the same
    byte, so the table is not one to one, but it only ever rises (or only falls) with the level.
    Needs five or more levels and three or more different bytes, so two groups that happen to share
    a byte are not taken for a curve."""
    ys = [table[k] for k in sorted(table)]
    if len(ys) < 5 or len(set(ys)) < 3:
        return False
    steps = [b - a for a, b in zip(ys, ys[1:])]
    return all(d >= 0 for d in steps) or all(d <= 0 for d in steps)


def _fit_linear_raw(xs, ys):
    n = len(set(xs))
    if n < 2 or len(set(ys)) < 2:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    a = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    b = my - a * mx
    # off-by-one tolerance (vendor rounding) only with enough samples; otherwise a lookup table is the honest answer
    cands = [(ca, cb) for ca in (round(a), round(a, 1), round(a, 2), round(a, 3), round(a, 4))
             # a half-integer bias is a value the vendor code truncated (int(x)) instead of rounding:
             # round(x - 0.5) == floor(x). Only with enough samples, like the off-by-one tolerance
             for cb in (round(b), *((round(2 * b) / 2,) if n >= 5 else ()), round(b, 2), b)]
    errs = [[abs(round(x * ca + cb + 1e-9) - y) for x, y in zip(xs, ys)] for ca, cb in cands]
    # integer scaling such as map(level, 0, 128, 0, 18) = level * 18 // 128: the slope is a ratio
    # like 0.140625 that no rounding of the least-squares slope gives, but the line through the
    # lowest and highest captured value has it exactly (and the floor shows as a -0.5 bias). It is
    # tried after the plainest candidates (slope with at most one decimal, whole or half bias) and
    # before slopes with more decimals and fractional biases, which can fit the captured values by
    # accident and miss in between
    lo, hi = min(xs), max(xs)
    ylo, yhi = ys[xs.index(lo)], ys[xs.index(hi)]
    ea = (yhi - ylo) / (hi - lo)
    # two of the samples pick this line, so it needs five distinct values like the other slack
    ends = [(ea, ylo - ea * lo), (ea, ylo - ea * lo - 0.5)] if ea and n >= 5 else []
    plain = [c for c in cands if c[0] in (round(a), round(a, 1)) and float(2 * c[1]).is_integer()]
    for ca, cb in plain + ends:
        if all(round(x * ca + cb + 1e-9) == y for x, y in zip(xs, ys)):
            return float(ca), float(cb)
    shift = _shifted(xs, ys)
    if shift:
        return shift
    for ca, cb in [c for c in cands if c not in plain]:
        if all(round(x * ca + cb + 1e-9) == y for x, y in zip(xs, ys)):
            return float(ca), float(cb)
    if n >= 5 and len(set(ys)) >= 3:
        # within one everywhere: take the candidate that misses the fewest samples (the first, the
        # simplest, on a tie), since the driver has to correct every miss. Not for a byte with only
        # two values: any 0/1 flag is within one of a nearly flat line, so that would explain nothing
        ok = [(sum(e), i) for i, e in enumerate(errs) if max(e) <= 1]
        if ok:
            ca, cb = cands[min(ok)[1]]
            return float(ca), float(cb)
    return None


def infer(actions: list[Action], vid: int | None = None, pid: int | None = None,
          extra_msgs: list[tuple[str, Transfer]] = ()) -> Protocol:
    # background: identical OUT payloads present in >= 80% of actions
    seen = Counter()
    for a in actions:
        for p in {(t.key(), t.data) for t in commands_of(a)}:
            seen[p] += 1
    bg = {p for p, c in seen.items() if len(actions) > 2 and c >= 0.8 * len(actions)}
    # ...unless it is a save/apply trailer or a begin-transaction prefix: every copy comes
    # straight after (or before) another packet of its action, within the same short delay.
    # A keep-alive lands anywhere.
    trailers = _trailers(actions, bg)
    fixed = bg - trailers - _leaders(actions, bg, bool(trailers))
    # a commit followed by another fixed packet (X-39 PRO: commit, then leave configuration mode)
    # is still a trailer: rescue chains from the end of the action inwards (and enter packets at the start)
    while True:
        more_t = _trailers(actions, fixed)
        trailers |= more_t
        more = more_t | _leaders(actions, fixed, bool(trailers))
        if not more:
            break
        fixed -= more
    bg = fixed

    groups: dict[str, list[tuple[Action, list[Transfer]]]] = defaultdict(list)
    unmatched = []
    for a in actions:
        msgs = [t for t in commands_of(a) if (t.key(), t.data) not in bg]
        if not msgs:
            unmatched.append(a.label)
            continue
        groups[a.name if not a.values or len(a.values) == 1 else _name(a)].append((a, msgs))

    cmd_msgs = [(n, t) for n, items in groups.items() for _, ms in items for t in ms]
    counters = _find_counters(cmd_msgs + list(extra_msgs)) if extra_msgs else {}
    for key, found in _find_counters(cmd_msgs).items():
        for off, val in found.items():
            counters.setdefault(key, {}).setdefault(off, val)

    commands = []
    transactions_by_name = {}
    for name, items in groups.items():
        # transaction shape: how many packets this action sends, and on which channels
        shapes = Counter(tuple((t.key(), len(t.data)) for t in ms) for _, ms in items)
        shape, _ = shapes.most_common(1)[0]
        ok = [(a, ms) for a, ms in items if tuple((t.key(), len(t.data)) for t in ms) == shape]
        if len(items) >= 2 and len(ok) < 2 and len(shape) > 1:
            # multiple samples disagreed on transaction shape: fall back to the first packet only
            shape = (shape[0],)
            ok = [(a, ms[:1]) for a, ms in items if (ms[0].key(), len(ms[0].data)) == shape[0]]
        # an "off" that only sends the first packet(s): value 0, the start of the usual transaction
        # (sidetone 0 sends "sidetone off" but no level packet). Those packets join the fit, so the
        # first packet can show an on flag, and the packets after them are skipped for 0.
        short = [(a, ms) for a, ms in items if len(ok) >= 2 and 0 < len(ms) < len(shape)
                 and a.values and a.values[0] == 0
                 and tuple((t.key(), len(t.data)) for t in ms) == shape[:len(ms)]]
        notes = []
        if len(ok) + len(short) < len(items):
            notes.append(f"{len(items) - len(ok) - len(short)} action(s) sent a differently shaped transaction "
                         "and were ignored")
        steps = []
        for j, (key, length) in enumerate(shape):
            sub = [(a, ms[j]) for a, ms in ok + short if len(ms) > j]
            steps.append(_infer_command(name if j == 0 else f"{name} [packet {j + 1}]", sub, length,
                                        notes if j == 0 else [], counters.get(key, {})))
        _mark_calibration_steps(steps, ok)
        _cross_packet_checksums(steps, [[t.data for t in ms] for _, ms in ok])
        _wrapping_counters(steps, [[t.data for t in ms] for _, ms in ok])
        transactions_by_name[name] = ok
        _waits(steps, ok + short)
        cut = min((len(ms) for _, ms in short), default=len(shape))
        for c in steps[cut:]:
            c.skip_zero = True
        head = steps[0]
        head.steps = steps[1:]
        if short:
            sent = "packet 1" if cut == 1 else f"packets 1-{cut}"
            head.notes.append(f"for 0 the app sent only {sent} of {len(shape)}; the driver does the same")
        if head.steps:
            head.notes.append(f"multi-packet transaction: {len(shape)} packets per action, sent in this order")
            waits = sorted({c.wait for c in head.steps if c.wait})
            if waits:
                head.notes.append("the app always paused at least " + " / ".join(f"{w * 1000:g} ms" for w in waits)
                                  + " before a later packet; the driver waits as long")
            scored = [c for c in steps if c.role != "calibration"] or steps
            head.confidence = round(min(c.confidence for c in scored), 2)
        commands.append(head)

    _align_counters(commands, transactions_by_name)
    mark_command_ids(commands)
    for c in commands:
        for step in (c, *c.steps):
            note = register_write_note(step)
            if note and note not in c.notes:
                c.notes.append(note)
    return Protocol(vid, pid, commands, unmatched)


def register_write_note(c: Command) -> str | None:
    """Register-block writes: an opcode, a register address, a length and that many payload bytes.

    Two layouts seen on budget mice:
    * Redragon / E-YOOSO X-39 PRO short writes, 16-byte feature report
      `02 f3 <addr lo> <addr hi> <len> 00 00 00 <payload>` (payload starts at byte 8)
    * Redragon M693-RGB WriteEEPROM, 17-byte feature report
      `08 07 00 <addr hi> <addr lo> <len> <payload...>` with a trailing checksum
    Returns a note naming the address, length and payload bytes, or None.
    """
    ds = [bytes.fromhex(h.replace(" ", "")) for _, h, _ in c.samples]
    if len(ds) < 1 or len({len(d) for d in ds}) != 1:
        return None
    d0 = ds[0]
    if len(d0) == 16 and all(d[:2] == b"\x02\xf3" and d[5:8] == bytes(3) and 1 <= d[4] <= 8
                             and not any(d[8 + d[4]:]) for d in ds):
        addrs = sorted({d[2] | d[3] << 8 for d in ds})
        lens = sorted({d[4] for d in ds})
        where, addr_at, len_at, pay_at, order = "X-39 PRO layout", "2-3", 4, 8, "little-endian"
    elif len(d0) == 17 and all(d[:3] == b"\x08\x07\x00" and 1 <= d[5] <= 10
                               and not any(d[6 + d[5]:16]) for d in ds):
        addrs = sorted({d[3] << 8 | d[4] for d in ds})
        lens = sorted({d[5] for d in ds})
        where, addr_at, len_at, pay_at, order = "M693-RGB layout", "3-4", 5, 6, "big-endian"
    else:
        return None
    addr = f"0x{addrs[0]:04x}" if len(addrs) == 1 else "0x" + ", 0x".join(f"{a:04x}" for a in addrs)
    ln = str(lens[0]) if len(lens) == 1 else "/".join(map(str, lens))
    span = f"byte {pay_at}" if max(lens) == 1 else f"bytes {pay_at}-{pay_at + max(lens) - 1}"
    tail = ("; the address changes between samples, so a byte of it that follows a label value "
            "selects the register, not the value" if len(addrs) > 1 else "")
    return (f"register-block write ({where}): {order} address at bytes {addr_at} = {addr}, "
            f"length at byte {len_at} = {ln}, payload at {span}{tail}")


MIN_WAIT = 0.05   # a shorter pause is just how fast the app writes (a few USB polling intervals)


def _waits(steps: list[Command], items: list) -> None:
    """A device that needs time between the packets of one action (it drops a packet sent right after
    another): the app always pauses before a packet. The shortest pause seen before each later packet,
    when it is at least MIN_WAIT, is kept so the driver waits as long."""
    for j, c in enumerate(steps[1:], 1):
        gaps = [ms[j].ts - ms[j - 1].ts for _, ms in items if len(ms) > j]
        if len(gaps) >= 2 and min(gaps) >= MIN_WAIT:
            c.wait = round(min(gaps), 3)


def _trailers(actions: list[Action], bg: set) -> set:
    """Payloads in `bg` that always directly follow a non-`bg` packet of the action (or a short
    chain of `bg` trailers anchored to one, e.g. repeated commit packets like Aura LED's
    end_seq2 -> end_seq1 -> end_seq2)."""
    out = set()
    for p in bg:
        gaps = []
        for a in actions:
            ms = commands_of(a)
            for i, t in enumerate(ms):
                if (t.key(), t.data) != p:
                    continue
                if i == 0:
                    gaps = None
                    break
                j = i - 1
                while j > 0 and (ms[j].key(), ms[j].data) in bg and ms[j].ts - ms[j - 1].ts <= 0.25:
                    j -= 1
                if (ms[j].key(), ms[j].data) in bg:
                    gaps = None
                    break
                gaps.append(t.ts - ms[i - 1].ts)
            if gaps is None:
                break
        if gaps and len(gaps) >= 3 and max(gaps) <= 0.25 and max(gaps) - min(gaps) <= 0.05:
            out.add(p)
    return out


def _leaders(actions: list[Action], bg: set, has_trailers: bool = False) -> set:
    """Payloads in `bg` that always directly precede a packet of the action that is not in `bg`
    (such as a begin-transaction / flush-buffers vendor control request, or an enter-config packet
    shared across multiple commands in a bracketed enter/write/leave transaction)."""
    out = set()
    for p in bg:
        gaps, names, vendor = [], set(), True
        for a in actions:
            ms = commands_of(a)
            for i, t in enumerate(ms):
                if (t.key(), t.data) != p:
                    continue
                vendor &= t.is_vendor_control_out
                nxt = ms[i + 1] if i + 1 < len(ms) else None
                if nxt is None or (nxt.key(), nxt.data) in bg:
                    gaps = None
                    break
                names.add(a.name)
                gaps.append(nxt.ts - t.ts)
            if gaps is None:
                break
        if not (gaps and len(gaps) >= 3 and max(gaps) <= 0.25 and max(gaps) - min(gaps) <= 0.05):
            continue
        if vendor or (has_trailers and len(names) >= 2):
            out.add(p)
    return out


def mark_command_ids(commands: list[Command]):
    """Command-id bytes: const positions whose value differs between commands on the same channel."""
    by_chan = defaultdict(list)
    for c in commands:
        by_chan[(c.endpoint, c.xfer_type, c.setup[:4] if c.setup else None)].append(c)
    for cs in by_chan.values():
        if len(cs) < 2:
            continue
        for off in range(min(c.length for c in cs)):
            fs = [next((f for f in c.fields if f.offset == off), None) for c in cs]
            if all(f is not None and f.kind in ("const", "command") for f in fs) and len({f.const for f in fs}) > 1:
                for f in fs:
                    f.kind = "command"


def _is_monotonic(seq: list[int | float]) -> bool:
    return all(a <= b for a, b in zip(seq, seq[1:])) or all(a >= b for a, b in zip(seq, seq[1:]))


def _is_noisy_lookup(table: dict[float, int]) -> bool:
    """Reject non-monotonic collision tables (e.g. 50->1, 75->2, 100->1, 150->1): calibration noise, not a setting."""
    if len(table) < 4:
        return False
    ordered = [table[k] for k in sorted(table)]
    vals = set(ordered)
    if len(vals) >= len(ordered) or _is_monotonic(ordered):
        return False
    counts = Counter(ordered)
    return len(vals) == 2 and min(counts.values()) == 1


def _mark_calibration_steps(steps: list[Command], ok: list[tuple[Action, list[Transfer]]]):
    """Detect calibration/search loops in large multi-packet transactions (e.g. scanner offset/gain/exposure).

    A run of same-opcode packets (>= 4 per action) with no linear value fields whose varying bytes either
    step monotonically within an action (and differ per scan without correlating with the label) or only show
    non-monotonic per-scan variation is a calibration loop, not a setting or checksum.
    """
    if len(steps) < 8 or len(ok) < 2:
        return
    # Group step indices by (endpoint, xfer_type, setup, first-2-byte opcode)
    by_op: dict[tuple, list[int]] = defaultdict(list)
    for j, st in enumerate(steps):
        if st.length < 2 or not st.samples:
            continue
        op2 = bytes.fromhex(st.samples[0][1])[:2]
        by_op[(st.endpoint, st.xfer_type, st.setup, op2)].append(j)

    # Sort actions by numeric label so we can test label correlation
    action_rows = [(a.values[0] if a.values else None, ms) for a, ms in ok]
    ordered_rows = (sorted(action_rows, key=lambda r: r[0])
                    if all(r[0] is not None for r in action_rows) else action_rows)

    for key, idxs in by_op.items():
        if len(idxs) < 4:
            continue
        # Never mark packets that carry a real linear setting field
        if any(any(f.kind in ("value", "bitfield") for f in steps[j].fields) for j in idxs):
            continue
        varying = [j for j in idxs if any(f.kind not in ("const", "command") for f in steps[j].fields)]
        if not varying:
            continue

        # Criterion A: within-action monotonic sweep across steps of this opcode (e.g. exposure counting down)
        sweep = False
        min_len = min(steps[j].length for j in idxs)
        for off in range(2, min_len):
            mon_actions = 0
            for _, ms in ordered_rows:
                seq = [ms[j].data[off] for j in idxs]
                if len(set(seq)) < 3:
                    continue
                diffs = [b - a for a, b in zip(seq, seq[1:]) if b != a]
                if not diffs:
                    continue
                pos = sum(d > 0 for d in diffs)
                neg = sum(d < 0 for d in diffs)
                if max(pos, neg) >= max(3, int(0.7 * len(diffs))):
                    mon_actions += 1
            if mon_actions >= max(2, len(ordered_rows) // 2 + 1):
                # Confirm it differs between actions without correlating monotonically with the label
                non_corr = 0
                for j in varying:
                    col = [ms[j].data[off] for _, ms in ordered_rows]
                    if len(set(col)) > 1 and not _is_monotonic(col):
                        non_corr += 1
                if non_corr >= max(1, len(varying) // 3):
                    sweep = True
                    break

        # Criterion B: non-monotonic per-scan variation (e.g. AFE offset toggling 0x01/0x02 between scans)
        non_mon_noise = False
        if not sweep and len(ordered_rows) >= 3:
            noisy_steps = 0
            for j in varying:
                bad_cols = 0
                var_cols = 0
                for off in range(steps[j].length):
                    col = [ms[j].data[off] for _, ms in ordered_rows]
                    if len(set(col)) > 1:
                        var_cols += 1
                        if not _is_monotonic(col):
                            bad_cols += 1
                if var_cols > 0 and bad_cols == var_cols:
                    noisy_steps += 1
            if noisy_steps == len(varying):
                non_mon_noise = True

        if not (sweep or non_mon_noise):
            continue

        targets = idxs if sweep else varying
        for j in targets:
            st = steps[j]
            st.role = "calibration"
            for f in st.fields:
                if f.kind in ("lookup", "checksum"):
                    f.kind, f.table, f.algo, f.covers, f.source = "unknown", None, None, None, None
                    f.stepwise, f.snap, f.other = False, None, None
            st.notes = [n for n in st.notes if "lookup tables only" not in n and "could not be explained" not in n]


def _cross_packet_checksums(steps: list[Command], samples: list[list[bytes]]):
    """A later packet may carry a checksum of an earlier one (e.g. 'apply' after 'write')."""
    large = len(steps) > 6
    for j in range(1, len(steps)):
        if steps[j].role == "calibration":
            continue
        for f in steps[j].fields:
            if f.kind not in ("unknown", "lookup") or f.width != 1:
                continue
            cur = [s[j][f.offset] for s in samples]
            if large and len(set(cur)) < 3:
                continue
            found = False
            for i in range(j):
                if steps[i].role == "calibration":
                    continue
                n = min(len(s[i]) for s in samples)
                starts = (0, 1, 2) if large else range(n)
                for a in starts:
                    if a >= n:
                        continue
                    for b in range(n, a + 1, -1):
                        # Require at least 2 varying byte positions in the covered slice so a
                        # 1-byte copy (e.g. sum8([0x00, x]) == x) is never misread as a checksum.
                        if sum(len({s[i][k] for s in samples}) > 1 for k in range(a, b)) < 2:
                            continue
                        for algo, (w, _) in CHECKSUMS.items():
                            if w == 1 and all(compute(algo, s[i][a:b]) == c for s, c in zip(samples, cur)):
                                f.kind, f.algo, f.covers, f.source, f.table = "checksum", algo, (a, b), i, None
                                found = True
                                break
                        if found:
                            break
                    if found:
                        break
                if found:
                    break
        unknown = sum(x.kind == "unknown" for x in steps[j].fields)
        steps[j].notes = [n for n in steps[j].notes if "lookup tables only" not in n or
                          any(x.kind == "lookup" for x in steps[j].fields)]
        steps[j].confidence = round(1.0 - unknown / max(steps[j].length, 1), 2) if len(samples) >= 3 else steps[j].confidence


def _ranges(offs: list[int]) -> str:
    """[4, 5, 6, 9] -> '4-6, 9'."""
    out, a = [], offs[0]
    for x, y in zip(offs, offs[1:] + [None]):
        if y != x + 1:
            out.append(f"{a}-{x}" if x > a else f"{x}")
            a = y
    return ", ".join(out)


def _name(a: Action) -> str:
    from .model import split_values
    return split_values(a.label)[0]


def _counter_value(seq, step, bias, wrap):
    """Counter byte for message number `seq`: seq * step, plus the offset of a counter that does not
    start at `step`, wrapped into [lo, hi] when the counter rolls over early (1..31 on Corsair)."""
    v = seq * step + int(bias or 0)
    if wrap:
        lo, hi = wrap
        span = hi - lo + step
        if span > 0 and v >= lo:
            v = lo + (v - lo) % span
    return v


def _wrapping_counters(steps, transactions):
    """Mark sequence bytes that count up by one from packet to packet and roll over early (1..31).

    Looks at consecutive packets of one transaction, where such a counter advances by its step
    (or wraps from its highest to its lowest value), and at further sequence bytes inside one
    packet (a packet that carries two sub-commands). Only bytes left unknown are claimed.
    """
    if len(steps) < 2 or len(transactions) < 2:
        return
    # positions: (packet index, offset)
    cols = {}
    for j, c in enumerate(steps):
        for f in c.fields:
            if f.kind == "unknown" and f.width == 1:
                vals = [pk[j][f.offset] for pk in transactions if len(pk) > j and len(pk[j]) > f.offset]
                if len(vals) == len(transactions):
                    cols[(j, f.offset)] = vals
    if not cols:
        return

    def transitions(a_vals, b_vals):
        return [(a, b) for a, b in zip(a_vals, b_vals)]

    # chain positions that follow each other by +1 (wrapping) inside every transaction
    order = sorted(cols)
    claimed = set()
    for start in order:
        if start in claimed:
            continue
        chain = [start]
        while True:
            j, off = chain[-1]
            nxt = None
            for cand in order:
                if cand in claimed or cand in chain or cand <= (j, off):
                    continue
                pairs = transitions(cols[chain[-1]], cols[cand])
                if all((b - a) % 256 == 1 or (a == 31 and b == 1) for a, b in pairs) and len({a for a, _ in pairs}) > 1:
                    nxt = cand
                    break
            if nxt is None:
                break
            chain.append(nxt)
        if len(chain) < 3:
            continue
        values = [v for pos in chain for v in cols[pos]]
        wraps = [(a, b) for pos_a, pos_b in zip(chain, chain[1:]) for a, b in transitions(cols[pos_a], cols[pos_b]) if b < a]
        if not wraps or any((a, b) != (31, 1) for a, b in wraps):
            continue
        if min(values) < 1 or max(values) > 31 or len(set(values)) < 8:
            continue
        # the counter must not follow the labelled value: it changes between packets of one action
        for k, (j, off) in enumerate(chain):
            f = steps[j].fields[off]
            if f.kind != "unknown":
                continue
            # encode_all numbers packet j of a transaction as seq + j; the driver's seq counts the
            # packets it sent, so the offset is taken from the first transaction of this command
            # and corrected afterwards against the first transaction in the capture (_align_counters)
            bias = cols[(j, off)][0] - (1 + k)
            f.kind, f.step, f.wrap, f.bias = "counter", 1, (1, 31), bias
            claimed.add((j, off))


def _align_counters(commands, transactions_by_name):
    """Give every wrapping sequence counter the offset of the first transaction in the capture.

    The generated driver counts the packets it sends from 1 across all commands, so a counter
    that started at 2 in the capture is seq + 1 everywhere, not seq plus whatever the first
    sample of a later command happened to be.
    """
    best = None
    for c in commands:
        steps = [c, *c.steps]
        marked = [(j, f) for j, st in enumerate(steps) for f in st.fields if f.kind == "counter" and f.wrap]
        if not marked:
            continue
        trs = transactions_by_name.get(c.name)
        if not trs:
            continue
        first_frame = min(t.frame for t in trs[0][1])
        if best is None or first_frame < best[0]:
            j, f = marked[0]
            pk = trs[0][1][j].data
            best = (first_frame, pk[f.offset] - (1 + j) if j == 0 else None, marked)
    if best is None or best[1] is None:
        return
    base = best[1]
    for c in commands:
        steps = [c, *c.steps]
        chain = [(j, f) for j, st in enumerate(steps) for f in st.fields if f.kind == "counter" and f.wrap]
        chain.sort(key=lambda x: (x[0], x[1].offset))
        for k, (j, f) in enumerate(chain):
            f.bias = base + (k - j)


def _find_counters(msgs: list[tuple[str, Transfer]]) -> dict:
    """Offsets that increase by a fixed step on every message of a channel, across >= 2 commands.

    (With a single command, a steadily increasing byte is indistinguishable from a value
    recorded in increasing order, so we only call it a counter when it spans commands.)
    """
    out = {}
    by_key = defaultdict(list)
    names = defaultdict(set)
    for n, t in msgs:
        by_key[t.key()].append(t)
        names[t.key()].add(n)
    for key, ts in by_key.items():
        ts.sort(key=lambda t: t.frame)
        if len(ts) < 4 or len(names[key]) < 2:
            continue
        found = {}
        for off in range(min(len(t.data) for t in ts)):
            col = [t.data[off] for t in ts]
            steps = {(b - a) & 0xFF for a, b in zip(col, col[1:])}
            if len(steps) == 1 and 0 not in steps:
                found[off] = (steps.pop(), [t.frame for t in ts])
        out[key] = found
    return out


def _bit_run(cols: list[int], nbits: int = 8, shifted: bool = False) -> tuple[int, int, int] | None:
    """If varying bits form one contiguous run and outside bits are constant, return (bit_offset, bit_width, mask).
    shifted: also accept zero outside bits when the run is not byte aligned and crosses a byte boundary
    (a 10-bit field packed into two bytes, as in x >> 2, (x & 3) << 6)."""
    if len(set(cols)) < 2:
        return None
    xor_all = 0
    for a, b in zip(cols, cols[1:]):
        xor_all |= a ^ b
    if xor_all == 0:
        return None
    lo = (xor_all & -xor_all).bit_length() - 1
    hi = xor_all.bit_length() - 1
    bw = hi - lo + 1
    if bin(xor_all).count("1") != bw:
        return None  # gaps, not a single packed field
    mask = ((1 << bw) - 1) << lo
    outside = ((1 << nbits) - 1) ^ mask
    if len({c & outside for c in cols}) != 1:
        return None
    # full-width run, or outside bits that are merely zero padding, is a normal value field.
    # A real bitfield has other constant (non-zero) bits packed beside it.
    if outside == 0 or bw == nbits:
        return None
    if all((c & outside) == 0 for c in cols) and not (shifted and lo % 8 and lo // 8 != hi // 8):
        return None
    return lo, bw, mask


def _wider_exact(xs, datas, off, length, free) -> bool:
    """True when `off` is one byte of a free 16-bit LE/BE number (starting at off or off - 1) whose
    both bytes vary and that follows the labelled value exactly."""
    for start in (off, off - 1):
        if start < 0 or not free(start, 2) or not all(len({d[i] for d in datas}) > 1 for i in (start, start + 1)):
            continue
        for end in ("le", "be"):
            ys = [_get(d, start, 2, end) for d in datas]
            fit = _fit_linear(xs, ys)
            if fit and all(round(x * fit[0] + fit[1] + 1e-9) == y for x, y in zip(xs, ys)):
                return True
    return False


def _paired_u16le(xs, datas, off, fits) -> list:
    """Two adjacent 16-bit fields can look like one 32-bit number by coincidence.

    Scanner setup packets, for example, put bytes per line next to the number of lines.
    Prefer separate fields when each half has a small, independent linear relationship and
    the combined number needs a much larger multiplier.
    """
    if off % 2 or len(set(xs)) < 4 or len(fits) != 1 or fits[0][0] != "le":
        return []
    wide = fits[0][1]
    if abs(wide[0]) < 65536:
        return []
    halves = []
    for start in (off, off + 2):
        if len({d[start] for d in datas}) < 2 or len({d[start + 1] for d in datas}) < 2:
            return []
        ys = [_get(d, start, 2, "le") for d in datas]
        fit = _fit_linear(xs, ys) or _fit_u16le_linear(xs, ys)
        if not fit or not 0 < abs(fit[0]) < 1024:
            return []
        if max(d[start + 1] for d in datas) >= 128:
            return []
        halves.append(fit)
    return halves if any(_whole(f) for f in halves) else []


def _infer_command(name, items, length, notes, counters, lookups: bool = True, preset: dict | None = None) -> Command:
    t0 = items[0][1]
    frames = [t.frame for _, t in items]
    datas = [t.data for _, t in items]
    vals = [a.values for a, _ in items]
    arity = max((len(v) for v in vals), default=0)
    fields: list[Field] = []
    for off in range(length):
        col = [d[off] for d in datas]
        f = Field(off, "unknown", observed=list(zip([v[:] for v in vals], col)), frames=frames)
        if len(set(col)) == 1:
            f.kind, f.const = "const", col[0]
        fields.append(f)
    for off, (step, fr) in counters.items():
        if off < length and fields[off].kind == "unknown":
            fields[off].kind, fields[off].step, fields[off].frames = "counter", step, fr
    for off, f in (preset or {}).items():
        if fields[off].kind == "unknown":
            fields[off] = f

    def free(a, w=1):
        return a + w <= length and all(fields[i].kind == "unknown" for i in range(a, a + w))

    def claim(f: Field):
        fields[f.offset] = f
        for i in range(f.offset + 1, f.offset + f.width):
            fields[i] = Field(i, "part", const=f.offset)

    # 1. checksums (need >= 2 distinct packets). A byte that is a copy of another varying byte in
    #    every packet (a value repeated, e.g. one duty per temperature step) is not taken as a checksum:
    #    a sum or xor over that one byte and zeros would fit it by accident
    cols = [bytes(d[i] for d in datas) for i in range(length)]
    copies = {i for i in range(length) if len(set(cols[i])) > 1 and cols.count(cols[i]) > 1}
    has_values = any(len({v[j] for v in vals if j < len(v)}) > 1 for j in range(arity))
    if len(set(datas)) >= 2:
        linear1 = {"sum8", "xor8", "neg_sum8", "inv_sum8", "sub55_sum8"}
        for off in range(length):
            if off in copies:
                continue
            # a byte that is the bitwise complement of another varying byte (Attack Shark X11
            # polling rate `06 09 01 <rate> <~rate>`) only fits a sum by accident
            if any(j != off and len(set(cols[j])) > 1 and all(x ^ y == 0xFF for x, y in zip(cols[off], cols[j]))
                   for j in range(length)):
                continue
            done = False
            # Try standard whole-packet spans first, then an inner payload starting after a longer
            # outer header (e.g. HID + vendor/HCI framing) when >= 3 distinct checksums are seen.
            for inner in (False, True) if off >= 5 else (False,):
                if done:
                    break
                for algo, (w, _) in CHECKSUMS.items():
                    words = algo == "sum16w_le"
                    # a word sum can have one constant byte: the values captured may never reach it
                    mixed = words and off % 2 == 0 and off + w <= length                         and {fields[off].kind, fields[off + 1].kind} == {"unknown", "const"}
                    # a big-endian sum whose high byte stayed constant in a short capture
                    # (Attack Shark X11: active DPI stage 1..6 moves only the low checksum byte)
                    mixed = mixed or (algo == "sum16" and off + w <= length and fields[off].kind == "const" and fields[off].const != 0
                                      and fields[off + 1].kind in ("unknown", "lookup", "value"))
                    if done or not (free(off, w) or mixed):
                        continue
                    spans = tuple((a, off) for a in range(3, off - 1)) if inner else ((0, off), (1, off), (2, off), (off + w, length))
                    if words and not inner and off % 2 == 0 and off + w < length:
                        spans += ((0, length),)   # the whole frame, skipping the checksum itself
                    for end in ("le", "be") if w == 2 else ("le",):
                        if inner and len({_get(d, off, w, end) for d in datas}) < 3:
                            continue
                        for a, b in spans:
                            if b - a < 2 or all(fields[i].kind == "const" for i in range(a, b)):
                                continue
                            if inner and has_values and algo in linear1 and sum(fields[i].kind != "const" for i in range(a, b)) < 2:
                                continue
                            # a word sum with a single other non-zero word is just a copy of it
                            if words and any(sum(any(covered(d, (a, b), off, w)[i:i + 2]) for i in range(0, b - a, 2)) < 2
                                             for d in datas):
                                continue
                            if all(compute(algo, covered(d, (a, b), off, w)) == _get(d, off, w, end) for d in datas):
                                claim(Field(off, "checksum", w, end, algo=algo, covers=(a, b), frames=frames))
                                done = True
                                break
                        if done:
                            break

    # 2. values: bitfields (packed beside non-zero const bits) first, then 32/16-bit,
    #    then fields packed across a byte boundary at a bit shift, then 8-bit, then lookups.
    #    Prefer wider bitfield spans.
    for j in range(arity):
        xs = [v[j] if j < len(v) else None for v in vals]
        if any(x is None for x in xs):
            continue
        for width in (2, 1):
            for off in range(length - width + 1):
                if not free(off, width):
                    continue
                if width > 1 and cols[off] == cols[off + 1]:
                    continue  # two copies of one byte are not one wider number
                run = _bit_run([_get(d, off, width, "le") for d in datas], 8 * width)
                if run is None:
                    continue
                bo, bw, _mask = run
                ys = [_get_bits(d, off, width, bo, bw) for d in datas]
                fit = _fit_linear(xs, ys)
                if fit and (not _whole(fit) or fit[1]) \
                        and _whole(_fit_linear(xs, [_get(d, off, width, "le") for d in datas])):
                    # the whole byte fits with whole numbers: a few samples that happen to share their
                    # low bits (duties 30, 50, 70, 90) are not a field packed beside constant bits, and
                    # neither are values that only sit near an offset (EQ gains -2..4 sent as 20 + gain
                    # are 0x12..0x18: four low bits above a constant 0x10, which breaks for gain -5)
                    continue
                if fit and width == 1 and _wider_exact(xs, datas, off, length, free):
                    # one byte of a 16-bit number can keep some bits constant over the captured
                    # range (Aquacomputer Quadro fan duty * 100 as u16be, duties 10..100: the high
                    # byte 0x03..0x27 always has bits 0-1 set) and look like a packed bitfield
                    continue
                if fit:
                    bg = _get(datas[0], off, width, "le") & ~_mask
                    claim(Field(off, "bitfield", width, "le", const=bg, index=j,
                                scale=fit[0], bias=fit[1], bit_offset=bo, bit_width=bw, frames=frames))
        for width, ends in ((4, ("le", "be")), (2, ("le", "be"))):
            for off in range(length - width + 1):
                if not free(off, width) or len({cols[i] for i in range(off, off + width)}) < width:
                    continue
                if not all(len({d[i] for d in datas}) > 1 for i in range(off, off + width)):
                    continue
                fits = []
                for end in ends:
                    ys = [_get(d, off, width, end) for d in datas]
                    fit = _fit_linear(xs, ys)
                    if fit is None and width == 2 and end == "le" and arity == 1:
                        fit = _fit_u16le_linear(xs, ys)
                    if fit:
                        fits.append((end, fit))
                if width == 2 and len(fits) == 2 and all(
                        all(round(x * f[0] + f[1] + 1e-9) == _get(d, off, 2, e)
                            for x, d in zip(xs, datas)) for e, f in fits):
                    # both byte orders follow the value exactly (Aquacomputer Quadro fan duty * 100 as
                    # u16be, duties 10, 30, 60, 90: the swapped bytes fall on 65535 - 614 * duty).
                    # The high byte of the real order moves less than its low byte
                    spans = {e: max(d[off + (1 if e == "le" else 0)] for d in datas)
                             - min(d[off + (1 if e == "le" else 0)] for d in datas) for e, _ in fits}
                    if spans[fits[0][0]] != spans[fits[1][0]]:
                        fits.sort(key=lambda ef: spans[ef[0]])
                halves = _paired_u16le(xs, datas, off, fits) if fits and width == 4 and arity == 1 else []
                if halves:
                    for k, (scale, bias) in enumerate(halves):
                        claim(Field(off + 2 * k, "value", 2, "le", index=j,
                                    scale=scale, bias=bias, frames=frames))
                    continue
                if fits:
                    end, fit = fits[0]
                    claim(Field(off, "value", width, end, index=j, scale=fit[0], bias=fit[1], frames=frames))
        # a number packed across two bytes at a bit shift, the rest of both bytes zero: seen bytewise it
        # looks like one 8-bit value plus a byte that cannot be explained
        for off in range(length - 1):
            for end in ("be", "le"):
                if not free(off, 2) or cols[off] == cols[off + 1]:
                    break
                run = _bit_run([_get(d, off, 2, end) for d in datas], 16, shifted=True)
                if run is None:
                    continue
                bo, bw, _mask = run
                fit = _fit_linear(xs, [_get_bits(d, off, 2, bo, bw, end) for d in datas])
                if fit:
                    bg = _get(datas[0], off, 2, end) & ~_mask
                    claim(Field(off, "bitfield", 2, end, const=bg, index=j,
                                scale=fit[0], bias=fit[1], bit_offset=bo, bit_width=bw, frames=frames))
        for off in range(length):
            if free(off):
                fit = _one_hot(xs, cols[off])
                if fit:
                    claim(Field(off, "value", index=j, scale=fit[0], bias=fit[1], pow2=True, frames=frames))
                    continue
                ys = [d[off] for d in datas]
                fit = _fit_linear(xs, ys)
                # Several discrete settings can select one of two modes (Turing revision B
                # orientations 0,1 -> portrait and 2,3 -> landscape). A fractional line fits
                # those samples only through rounding and would send new codes outside them.
                if fit and arity == 1 and len(set(ys)) == 2:
                    mapping = dict(zip(xs, ys))
                    keys = sorted(mapping)
                    if (len(keys) >= 4 and all(float(k).is_integer() for k in keys)
                            and all(b == a + 1 for a, b in zip(keys, keys[1:]))
                            and all(sum(v == y for v in mapping.values()) >= 2 for y in set(ys))
                            and not _whole(fit)):
                        fit = None
                # 0 sends a distinct off byte (e.g. 0x00 or fan-stop byte 0x28) while non-zero
                # values scale linearly across a minimum-on..max-on range. Also prefer this over
                # an off-by-one full fit that misses 0 when the non-zero values fit exactly.
                z_ys = {y for x, y in zip(xs, ys) if x == 0}
                nz_fit = None
                if len(z_ys) == 1 and (not fit or int(round(fit[1] + 1e-9)) != next(iter(z_ys))):
                    nz = [(x, y) for x, y in zip(xs, ys) if x != 0]
                    nz_xs = [x for x, _ in nz]
                    nz_ys = [y for _, y in nz]
                    if len(set(nz_xs)) >= 4 and len(set(nz_ys)) >= 3:
                        cand = _fit_linear(nz_xs, nz_ys)
                        z_val = next(iter(z_ys))
                        if cand and int(round(cand[1] + 1e-9)) != z_val:
                            if not fit or all(int(round(x * cand[0] + cand[1] + 1e-9)) == y for x, y in nz):
                                nz_fit = (cand[0], cand[1], z_val)
                if nz_fit:
                    claim(Field(off, "value", index=j, scale=nz_fit[0], bias=nz_fit[1],
                                table={0.0: nz_fit[2]}, frames=frames))
                elif fit:
                    claim(Field(off, "value", index=j, scale=fit[0], bias=fit[1], frames=frames))
    # If the packet already uses u16le value fields (e.g. setup_scan with u16le bpl/ys),
    # promote even-aligned 1-byte values followed by a constant 0x00 high byte (e.g. xdpi/ydpi <= 255)
    # to u16le so values >= 256 encode properly and the report shows the full 16-bit field.
    if any(f.kind == "value" and f.width == 2 and f.endian == "le" for f in fields):
        for off in range(0, length - 1, 2):
            f0, f1 = fields[off], fields[off + 1]
            if (f0.kind == "value" and f0.width == 1 and f0.select is None and not f0.pow2
                    and f1.kind == "const" and f1.const == 0):
                f0.width, f0.endian = 2, "le"
                fields[off + 1] = Field(off + 1, "part", const=off)
    for f, offs in _slots(vals, datas, arity, free, frames):
        claim(f)
        for o in offs:
            if o != f.offset:
                fields[o] = Field(o, "part", const=f.offset)
        notes.append(f"bytes {_ranges(offs)} take value[{f.index}], one byte per value of value[{f.select}] "
                     "(a channel): the driver writes the byte of the channel given and leaves the others 0")
    for j in range(arity if lookups else 0):
        xs = [v[j] if j < len(v) else None for v in vals]
        if any(x is None for x in xs) or len(set(xs)) < 2:
            continue
        for off in range(length):
            if not free(off):
                continue
            table = {}
            same = all(table.setdefault(float(x), d[off]) == d[off] for x, d in zip(xs, datas))
            flag = 0.0 in table and len(table) >= 4 and len({b for x, b in table.items() if x}) == 1 \
                and table[0.0] != next(b for x, b in table.items() if x)
            # with one number in the label, a byte that is the same every time a value is sent is that
            # value's byte even when two values share it: presets 0 and 3 may both send 0x18 in one band
            way = _snap(table) if same and not flag else None
            if way:
                known = sorted(set(table.values()))
                claim(Field(off, "lookup", index=j, table=table, snap=way, frames=frames))
                moved = sorted(k for k, b in table.items() if b != k)
                notes.append(f"byte {off}: the device only knows {', '.join(map(str, known))}; any other value is "
                             f"moved {way} to the next of them ({', '.join(f'{k:g} sent as {table[k]}' for k in moved[:4])})"
                             "; a value the capture never sent as it is may be missing from that list")
            elif same and not flag and not _is_noisy_lookup(table) and (len(set(table.values())) == len(table) or _curve(table) or arity == 1):
                if _steps(table):
                    claim(Field(off, "lookup", index=j, table=table, stepwise=True, frames=frames))
                    runs = _step_runs(table)
                    gaps = [f"{a[1]:g} and {b[0]:g}" for a, b in zip(runs, runs[1:]) if b[0] - a[1] > 1]
                    notes.append(f"byte {off}: {len(runs)} steps by thresholds; a value between captured ones sends "
                                 "the step of the nearest one" + (f". The step changes somewhere between {', '.join(gaps)}; "
                                 "capture values there to pin it down" if gaps else ""))
                else:
                    claim(Field(off, "lookup", index=j, table=table, frames=frames))
            elif flag:
                # one byte for 0 and the same other byte for every other value (three or more): an on
                # flag next to a level, as in "sidetone 0" = off and "sidetone 1..128" = on + level
                other = next(b for x, b in table.items() if x)
                claim(Field(off, "lookup", index=j, table={0.0: table[0.0]}, other=other, frames=frames))
    fields = [f for f in fields if f.kind != "part"]
    # a fit taken with the off-by-one slack (vendor rounding, or a table that is only nearly linear)
    # still has to send what was captured: keep the misses and use the formula only in between
    for f in fields:
        if f.kind != "value" or f.pow2 or f.select is not None:
            continue
        misses = {}
        for v, d in zip(vals, datas):
            raw = _get(d, f.offset, f.width, f.endian)
            if int(round(v[f.index] * f.scale + f.bias + 1e-9)) != raw:
                misses[float(v[f.index])] = raw
        if misses:
            f.table = misses
            n = len({float(v[f.index]) for v in vals})
            top = max(_get(d, f.offset, f.width, f.endian) for d in datas)
            capped = all(raw == top and round(x * f.scale + f.bias + 1e-9) > top for x, raw in misses.items())
            seen = {float(v[f.index]): _get(d, f.offset, f.width, f.endian) for v, d in zip(vals, datas)}
            if not capped and f.width == 1 and _steps(seen):
                # a line that misses levels (other than a cap) of a byte that only steps up is a guess between
                # the captured levels; the steps themselves are what was seen (Arctis 7+ sidetone:
                # below 26 is 0, below 51 is 1, below 76 is 2, else 3)
                f.kind, f.table, f.stepwise, f.scale, f.bias = "lookup", seen, True, None, None
                runs = _step_runs(seen)
                gaps = [f"{a[1]:g} and {b[0]:g}" for a, b in zip(runs, runs[1:]) if b[0] - a[1] > 1]
                notes.append(f"byte {f.offset}: {len(runs)} steps by thresholds; a value between captured ones sends "
                             "the step of the nearest one" + (f". The step changes somewhere between {', '.join(gaps)}; "
                             "capture values there to pin it down" if gaps else ""))
                continue
            if capped:
                # every captured value where the formula gives more than the top byte sends the top byte, so
                # a value above the highest one captured does too (mic volume 200 on a 0..128 slider is 7)
                f.cap = top
                notes.append(f"byte {f.offset}: the device stops at {top} (captured from {min(misses):g} up, where the "
                             f"formula gives more); the driver sends {top} for those values and any higher one, and "
                             "uses the formula below them")
            elif 0.0 in misses and abs(round(f.bias + 1e-9) - misses[0.0]) > 1:
                extra = len(misses) - 1
                tail = (f" ({extra} captured non-zero value(s) off by one and sent as captured)" if extra else "")
                notes.append(f"byte {f.offset}: 0 sends 0x{misses[0.0]:02x} (off), while non-zero values follow the "
                             f"linear formula{tail}")
            else:
                where = f"bytes {f.offset}-{f.offset + f.width - 1}" if f.width > 1 else f"byte {f.offset}"
                notes.append(f"{where}: the formula approximates {len(misses)} of {n} captured values; "
                             "the driver sends those as captured and uses the formula for values in between")

    rep = defaultdict(list)
    for f in fields:
        if f.kind == "value" and f.width == 1:
            rep[(f.index, f.scale, f.bias, cols[f.offset])].append(f.offset)
    for offs in rep.values():
        if len(offs) >= 3:
            notes.append(f"{len(offs)} bytes ({_ranges(offs)}) all carry the same value: the driver writes it to each")
    # an xor checksum over two copies of one value never changes (the copies cancel), so it looks
    # like a constant; the driver is right only while the copies stay equal, so say so
    if copies and len(set(datas)) >= 2 and not any(f.kind == "checksum" for f in fields):
        lo, hi = min(copies), max(copies)
        for f in fields:
            if f.kind != "const" or not f.const or f.offset <= hi:
                continue
            a = next((a for a in (0, 1, 2) if a <= lo
                      and all(compute("xor8", d[a:f.offset]) == d[f.offset] for d in datas)), None)
            if a is not None:
                notes.append(f"byte {f.offset} stayed {f.const:#04x} but equals xor8(bytes[{a}:{f.offset}]) in every sample: "
                             f"bytes {_ranges(sorted(copies))} are copies of each other in every sample, and copies cancel in an xor. "
                             "Capture once with those bytes different to tell a checksum from a constant")
                break
    unknown = sum(f.kind == "unknown" for f in fields)
    conf = 1.0 - unknown / max(length, 1)
    if len(items) < 3:
        conf *= 0.6
        notes.append("fewer than 3 samples: record more values of this action to raise confidence")
    if any(f.kind == "lookup" and f.other is None and not f.stepwise and not f.snap for f in fields):
        notes.append("lookup tables only cover the values that were captured")
    if unknown:
        notes.append(f"{unknown} byte(s) vary but could not be explained")
    return Command(name, t0.endpoint, t0.xfer_type, t0.setup, length, fields, round(conf, 2),
                   frames, [(a.label, t.data.hex(" "), t.frame) for a, t in items], notes)
