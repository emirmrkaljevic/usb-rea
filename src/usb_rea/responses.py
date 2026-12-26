"""Device replies: pair host->device queries with the device->host data that answers them.

A query is a host->device message (bulk/interrupt OUT, control SET_REPORT/vendor OUT) or a
class/vendor control IN request (GET_REPORT). Its reply is the IN data that follows it:
the completion of the same control request, or a bulk/interrupt IN transfer shortly after.

Pairing runs in two passes. Pass 1 takes, for every query, the first IN transfer before the next
host->device message; that tells which query groups get replies at all, on which endpoint, of
what length and after what typical delay. Pass 2 assigns each IN transfer of such a shape to the
outstanding query whose delay is closest to its group's typical delay, so a poll that lands
between a command and the command's reply does not steal it.

Reply bytes are explained with the same machinery as commands (constants, checksums, linear fits
to label values with the leave-one-out guard), plus echo (repeats a query byte), counter, and
reading (varies on its own; reported with its observed range, nothing more is claimed). A reading
gets a name and a scale when 'seen <name> <value>' markers (what the vendor app displayed) fit it,
and a value -> label map when the app showed words ('seen mode turbo').

Status reports: some devices (HID coolers, for one) send a status report on their own every few
hundred milliseconds, with no query. Same-shape IN transfers that arrive at a steady rhythm and
mostly not right after a host->device message are set aside as one report stream before pairing
(so a command does not take the next report as its reply) and decoded together.
"""
from __future__ import annotations
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from statistics import median

from .infer import Command, Field, _find_counters, _fit_linear, _infer_command, _get, curve_value
from .model import Action, Transfer

WINDOW = 0.5  # seconds: a reply later than this is not paired
MAX_REPLY = 64  # longer bulk IN transfers are data streams (sectors, frames), not answers to a query
MAX_HID_REPLY = 512  # interrupt/control HID reports (65-byte report-ID + 64B, or 200-350B status reports)
SEEN_WINDOW = 1.0  # seconds: an observation is compared with replies at most this far away


def reply_size_ok(xfer_type: int, length: int) -> bool:
    return length <= (MAX_HID_REPLY if xfer_type in (1, 2) else MAX_REPLY)


@dataclass
class Response:
    query: str                    # command name, "poll N", "GET_REPORT ..." or "status report N"
    source: str                   # command | background | control read | report
    query_endpoint: int
    query_xfer_type: int
    query_setup: bytes | None
    query_payload: str            # query bytes, '??' where they vary
    endpoint: int                 # IN endpoint the reply arrives on
    xfer_type: int
    length: int
    fields: list[Field]
    answered: int
    queries: int
    latency_ms: float
    samples: list[tuple[str, int, str, int]]   # (label, query frame, reply hex, reply frame)
    packet: int = 0               # which packet of a multi-packet command it answers
    request: Command | None = None  # how to send the query again (background polls)
    notes: list[str] = field(default_factory=list)
    period_ms: float | None = None  # status reports: typical time between two reports
    absent: dict | None = None    # replies with byte `offset` = `value` are another message: the app
                                  # showed `name` as `shown` (headset off), set aside before decoding;
                                  # `seen`: the times of the observations they explain
    reply_setup: bytes | None = None  # the control read that fetches the reply after the query (a poll
                                      # written as a feature report and then read back with GET_REPORT)
    skip_other: bool = False          # unrelated IN packets arrived before some replies: driver skips them

    @property
    def explained(self) -> int:
        offs: set[int] = set()
        for f in self.fields:
            if f.kind not in ("reading", "unknown") or f.name:
                offs.update(range(f.offset, f.offset + f.width))
                if f.frac and f.frac_offset is not None:
                    offs.add(f.frac_offset)
        return len(offs)


REPORT_MIN = 8  # a status report stream needs at least this many reports


def find_reports(transfers: list[Transfer], min_count: int = REPORT_MIN) -> list[list[Transfer]]:
    """Status reports the device sends on its own: bulk/interrupt IN transfers of one endpoint, length
    and first byte, at least `min_count` of them, at a steady rhythm (most gaps within 35% of the
    median gap, and no long pauses: the stream spans at most twice the median gap per report) and
    mostly unprompted (at least 80% have no host->device message in the tenth of a
    period before them; a reply to a poll always has one)."""
    ordered = sorted(transfers, key=lambda t: t.ts)
    outs = [t.ts for t in ordered if t.is_out and t.data]
    groups: dict[tuple, list[Transfer]] = defaultdict(list)
    for t in ordered:
        if t.is_in and t.data and t.xfer_type in (1, 3) and reply_size_ok(t.xfer_type, len(t.data)):
            groups[(t.endpoint, t.xfer_type, len(t.data), t.data[0])].append(t)
    found = []
    for ts in groups.values():
        if len(ts) < min_count:
            continue
        iv = sorted(b.ts - a.ts for a, b in zip(ts, ts[1:]))
        period = iv[len(iv) // 2]
        if period <= 0 or sum(abs(x - period) <= 0.35 * period for x in iv) < 0.6 * len(iv):
            continue
        if ts[-1].ts - ts[0].ts > 2 * period * len(iv):
            continue  # bursts (several replies close together, then a long pause), not a rhythm
        window = 0.1 * period
        prompted = 0
        for t in ts:
            i = bisect_left(outs, t.ts)
            prompted += bool(i and t.ts - outs[i - 1] <= window)
        if prompted <= 0.2 * len(ts):
            found.append(ts)
    return found


def is_control_read(t: Transfer) -> bool:
    """Class or vendor control IN request (GET_REPORT, vendor reads); standard requests are skipped."""
    return t.is_in and t.xfer_type == 2 and t.setup is not None and not t.data and (t.setup[0] >> 5) & 3 in (1, 2)


def _shape(t: Transfer) -> tuple:
    return (t.endpoint, t.xfer_type, len(t.data))


def pair(groups: dict, transfers: list[Transfer], window: float = WINDOW) -> dict:
    """groups: name -> list of query transfers. Returns name -> (shape, [(query, reply|None)], median latency s)
    for the groups that get replies (at least 2 and at least half of their queries answered)."""
    ordered = sorted(transfers, key=lambda t: t.frame)
    frames = [t.frame for t in ordered]
    out = {}
    # control reads: the reply is the completion of the same request (EP0 transfers are serialised)
    reads = {n: qs for n, qs in groups.items() if qs and is_control_read(qs[0])}
    for name, qs in reads.items():
        pairs = []
        for q in qs:
            r = None
            for j in range(bisect_right(frames, q.frame), len(ordered)):
                t = ordered[j]
                if t.ts - q.ts > window:
                    break
                if t.xfer_type == 2 and t.is_in and t.data and t.setup is None:
                    r = t
                    break
            pairs.append((q, r))
        got = [(q, r) for q, r in pairs if r is not None]
        shape = Counter(_shape(r) for _, r in got).most_common(1)[0][0] if got else None
        got = [(q, r) for q, r in got if _shape(r) == shape]
        if len(got) >= 2 and len(got) >= 0.5 * len(qs) and reply_size_ok(shape[1], shape[2]):
            pairs = [(q, r if r is not None and _shape(r) == shape else None) for q, r in pairs]
            out[name] = (shape, pairs, median(r.ts - q.ts for q, r in got))

    # pass 1: queries sent back to back (no IN in between) form a run. A run of one takes the first IN
    # transfer before the next host->device message; a longer run is paired in order, but only when it
    # is followed by exactly as many IN transfers (otherwise it is left out of the statistics)
    ins = [t for t in ordered if t.is_in and t.data and t.xfer_type != 2]
    in_frames = [t.frame for t in ins]
    outs = [t for t in ordered if t.is_out and t.data]
    first, decided = {}, set()
    i = 0
    while i < len(outs):
        run = [outs[i]]
        nxt = bisect_right(in_frames, outs[i].frame)
        while i + len(run) < len(outs) and (nxt >= len(ins) or outs[i + len(run)].frame < ins[nxt].frame):
            run.append(outs[i + len(run)])
        i += len(run)
        stop = outs[i].frame if i < len(outs) else None
        after = [r for r in ins[nxt:nxt + len(run) + 1] if stop is None or r.frame < stop]
        if len(run) == 1:
            after = after[:1]
        elif len(after) == 1 and after[0].ts - run[-1].ts < run[-1].ts - run[-2].ts:
            # writes that get no reply (HID SET_REPORT) and then a query: the one reply is closer to
            # the query than the query is to the write before it, so it answers the query. The
            # writes stay undecided
            decided.add(id(run[-1]))
            if after[0].ts - run[-1].ts <= window:
                first[id(run[-1])] = after[0]
            continue
        elif len(after) != len(run):
            continue
        decided |= {id(q) for q in run}
        for q, r in zip(run, after):
            if r.ts - q.ts <= window:
                first[id(q)] = r
    replying = {}
    for name, qs in groups.items():
        if name in reads or not qs:
            continue
        shapes = Counter(_shape(first[id(q)]) for q in qs if id(q) in first)
        if not shapes:
            continue
        shape, n = shapes.most_common(1)[0]
        if n >= 2 and n >= 0.5 * sum(id(q) in decided for q in qs) and reply_size_ok(shape[1], shape[2]):
            lat = median(first[id(q)].ts - q.ts for q in qs if id(q) in first and _shape(first[id(q)]) == shape)
            replying[name] = (shape, lat)

    # pass 2: each reply goes to the outstanding query whose delay best matches its group's typical delay
    queries = sorted(((q, n) for n in replying for q in groups[n]), key=lambda x: x[0].frame)
    shapes = {s for s, _ in replying.values()}
    got: dict[int, Transfer] = {}
    pending: list[tuple[Transfer, str]] = []
    qi = 0
    for r in ins:
        if _shape(r) not in shapes:
            continue
        while qi < len(queries) and queries[qi][0].frame < r.frame:
            pending.append(queries[qi])
            qi += 1
        pending = [(q, n) for q, n in pending if r.ts - q.ts <= window and id(q) not in got]
        best = None
        for q, n in pending:
            shape, lat = replying[n]
            if shape != _shape(r):
                continue
            err = abs((r.ts - q.ts) - lat)
            if err <= max(4 * lat, 0.05) and (best is None or err < best[0]):
                best = (err, q)
        if best:
            got[id(best[1])] = r
    # pass 2b: alternate-length replies for queries that got no dominant-shape reply (e.g. a shorter
    # offline/error reply such as 7-byte status-only vs 8-byte status+reading). Only paired when >= 2
    # unmatched queries get the same alternate length on the same endpoint and share constant header
    # bytes with the dominant replies.
    used_in = {id(r) for r in got.values()}
    out_frames = [t.frame for t in outs]
    for name, (shape, lat) in replying.items():
        unmatched = [q for q in groups[name] if id(q) not in got]
        dom_rs = [got[id(q)] for q in groups[name] if id(q) in got]
        if len(unmatched) < 2 or len(dom_rs) < 2:
            continue
        dom_consts = {k: dom_rs[0].data[k] for k in range(shape[2]) if len({r.data[k] for r in dom_rs}) == 1}
        by_len: dict[int, dict[int, tuple[float, Transfer]]] = defaultdict(dict)
        for q in unmatched:
            oi = bisect_right(out_frames, q.frame)
            stop = out_frames[oi] if oi < len(out_frames) else None
            ii = bisect_right(in_frames, q.frame)
            for r in ins[ii:]:
                if stop is not None and r.frame >= stop:
                    break
                if r.ts - q.ts > window:
                    break
                if id(r) in used_in or (r.endpoint, r.xfer_type) != (shape[0], shape[1]):
                    continue
                if len(r.data) == shape[2] or not reply_size_ok(r.xfer_type, len(r.data)):
                    continue
                err = abs((r.ts - q.ts) - lat)
                if err <= max(4 * lat, 0.05):
                    prev = by_len[len(r.data)].get(id(q))
                    if prev is None or err < prev[0]:
                        by_len[len(r.data)][id(q)] = (err, r)
        best_alt = None
        for alt_len, hits in by_len.items():
            if len(hits) < 2:
                continue
            rs = [r for _, r in hits.values()]
            shared = sum(1 for k, v in dom_consts.items() if k < alt_len and all(r.data[k] == v for r in rs))
            if shared >= 1:
                score = (shared, len(hits))
                if best_alt is None or score > best_alt[0]:
                    best_alt = (score, hits)
        if best_alt:
            for qid, (_, r) in best_alt[1].items():
                got[qid] = r
                used_in.add(id(r))

    for name, (shape, lat) in replying.items():
        pairs = [(q, got.get(id(q))) for q in groups[name]]
        done = [(q, r) for q, r in pairs if r is not None]
        if len(done) >= 2:
            out[name] = (shape, pairs, median(r.ts - q.ts for q, r in done))
    return out


def read_back(polls: list[Transfer], reads: list[Transfer], window: float = WINDOW) -> int:
    """How many copies of a poll are followed by one of these control reads, when every read comes
    shortly after a copy of the poll (0 otherwise). A device that answers a feature report write only
    when the host reads the report back: the read fetches the poll's reply."""
    pts = sorted(p.ts for p in polls)
    rts = sorted(r.ts for r in reads)
    if len(pts) < 2 or not rts:
        return 0
    for t in rts:
        i = bisect_left(pts, t) - 1
        if i < 0 or t - pts[i] > window:
            return 0
    n = 0
    for k, p in enumerate(pts):
        end = min(p + window, pts[k + 1] if k + 1 < len(pts) else p + window)
        j = bisect_right(rts, p)
        n += j < len(rts) and rts[j] <= end
    return n


def _pattern(datas: list[bytes]) -> str:
    n = min(len(d) for d in datas)
    return " ".join(f"{datas[0][i]:02x}" if len({d[i] for d in datas}) == 1 else "??" for i in range(n))


def _near(replies: list[Transfer], ts: float, after: bool, rts: list[float] | None = None) -> Transfer | None:
    """The reply the app was showing at ts: the last one before it (or the first one after it, when
    `after`), falling back to the other side, within SEEN_WINDOW. rts: the replies' times."""
    rts = rts if rts is not None else [r.ts for r in replies]
    i = bisect_left(rts, ts)
    a = replies[i] if i < len(replies) and rts[i] - ts <= SEEN_WINDOW else None
    b = replies[i - 1] if i and ts - rts[i - 1] <= SEEN_WINDOW else None
    return (a or b) if after else (b or a)


def _status_absent(off: int, v: int, rest: set[int], shown: list[tuple[dict, Transfer]],
                   by_name: dict[str, list[dict]], name: str, replies: list[Transfer],
                   after: bool, rts: list[float]) -> bool:
    """True when byte `off` is a multi-value status byte whose value `v` means absent (e.g. 0x01
    offline, 0x02 charging, 0x08 online), rather than the reading `name` itself or one byte of it."""
    if not (2 <= len(rest) <= 4):
        return False
    svals = [o["value"] for o, _ in shown]
    sraws = [r.data[off] for _, r in shown]
    if _one_value_each(svals, sraws):
        return False
    for other, obs in by_name.items():
        if other == name:
            continue
        pairs = [(o["value"], r.data[off]) for o in obs
                 if isinstance(o["value"], str) and (r := _near(replies, o["ts"], after, rts)) and r.data[off] != v]
        if len({w for w, _ in pairs}) >= 2:
            by_raw = defaultdict(set)
            for w, b in pairs:
                by_raw[b].add(w)
            if len(by_raw) >= 2 and all(len(ws) == 1 for ws in by_raw.values()):
                return True
    by_b = defaultdict(list)
    for x, b in zip(svals, sraws):
        by_b[b].append(x)
    if len(by_b) < 2:
        return False
    spans = [(min(xs), max(xs)) for _, xs in sorted(by_b.items())]
    inc = all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))
    dec = all(a[0] >= b[1] for a, b in zip(spans, spans[1:]))
    return not (inc or dec)


def find_absent(replies: list[Transfer], seen: list[dict]) -> dict | None:
    """A reply that is another message, sent when there is nothing to read: a headset that is off
    answers a battery query with an error ('11 ff ff ...', byte 2 = ff) or a status byte (01 offline,
    02 charging, 08 online) and the app shows the battery as unavailable. Found from a name seen both
    as numbers and as one word ('seen battery 40', 'seen battery unavailable'): first look for a byte
    that holds one value in every reply the app showed the word for (2+ of them), never in a reply it
    showed a number for, and only one other value in all the other replies (or marking 2+ of them when
    the app shows the same word for another reason too, e.g. a battery too low to read). If none fits,
    look for a multi-value status byte (2 to 4 other values) that is not the reading itself or monotone
    with it, or is explained by another observed flag/mode such as charging. `seen` lists the times
    of the observations the message explains (seconds into the capture)."""
    by_name = defaultdict(list)
    for o in seen:
        by_name[o["name"]].append(o)
    rts = [r.ts for r in replies]
    n = min(len(r.data) for r in replies)
    for only_one in (True, False):
        for every in (True, False):
            for name, obs in by_name.items():
                words = {o["value"] for o in obs if isinstance(o["value"], str)}
                nums = [o for o in obs if not isinstance(o["value"], str)]
                if len(words) != 1 or not nums:
                    continue
                word = words.pop()
                for after in (False, True):
                    said = [(o, r) for o in obs if o["value"] == word and (r := _near(replies, o["ts"], after, rts))]
                    gone = [r for _, r in said]
                    shown_pairs = [(o, r) for o in nums if (r := _near(replies, o["ts"], after, rts))]
                    shown = [r for _, r in shown_pairs]
                    if len({r.frame for r in gone}) < 2 or not shown:
                        continue
                    for off in range(n):
                        for v in ([gone[0].data[off]] if every else sorted({r.data[off] for r in gone})):
                            mine = [r for r in gone if r.data[off] == v]
                            if every and len(mine) < len(gone) or len({r.frame for r in mine}) < 2:
                                continue
                            if not all(r.data[off] != v for r in shown):
                                continue
                            rest = {r.data[off] for r in replies if r.data[off] != v}
                            ok = (len(rest) == 1 if only_one
                                  else _status_absent(off, v, rest, shown_pairs, by_name, name, replies, after, rts))
                            if ok:
                                hit = [r for r in replies if r.data[off] == v]
                                hit_lens = {len(r.data) for r in hit}
                                other_lens = {len(r.data) for r in replies if r.data[off] != v}
                                alt_len = next(iter(hit_lens)) if len(hit_lens) == 1 and len(other_lens) == 1 and hit_lens != other_lens else None
                                out = dict(offset=off, value=v, name=name, shown=word, count=len(hit),
                                           frames=[r.frame for r in hit][:8],
                                           seen=[o["time"] for o, r in said if r.data[off] == v])
                                if alt_len is not None:
                                    out["length"] = alt_len
                                return out
    return None


def decode(name: str, source: str, pairs: list, shape: tuple, latency: float,
           labels: dict[int, str] | None = None, packet: int = 0, driven: set[int] = frozenset(),
           seen: list[dict] = ()) -> Response:
    """Infer the byte roles of one group's replies. labels: query frame -> action label;
    driven: query offsets that carry the label value (a reply byte copying those is fitted, not echoed);
    seen: observations ('seen rpm 1180' markers, see actions.observations) used to name readings."""
    labels = labels or {}
    got = sorted([(q, r) for q, r in pairs if r is not None], key=lambda p: p[1].frame)
    absent = find_absent([r for _, r in got], seen) if seen else None
    if absent:
        # decode the replies that carry the readings; the other message only says there are none
        alen = absent.get("length")
        got = [(q, r) for q, r in got
               if not (r.data[absent["offset"]] == absent["value"] and (alen is None or len(r.data) == alen))
               and len(r.data) == shape[2]]
        seen = [o for o in seen if not (o["name"] == absent["name"] and o["time"] in absent["seen"])]
    else:
        got = [(q, r) for q, r in got if len(r.data) == shape[2]]
    q0 = got[0][0]
    length = shape[2]
    notes: list[str] = []
    acts = [Action(labels.get(q.frame, ""), 0, 0) for q, _ in got]
    items = list(zip(acts, [r for _, r in got]))
    labelled = any(a.values for a in acts)
    datas = [r.data for _, r in got]
    qdatas = [q.data for q, _ in got]
    frames = [r.frame for _, r in got]
    qlen = min((len(d) for d in qdatas), default=0)

    def echo_of(o, skip=()):
        for k in range(qlen):
            if k not in skip and len({d[k] for d in qdatas}) > 1 and all(r[o] == q[k] for q, r in zip(qdatas, datas)):
                return k
        return None

    # echo of a sequence number or other non-label byte: claimed before fitting, so a counter that
    # happens to rise with the values is not mistaken for one
    preset = {}
    for o in range(length):
        k = echo_of(o, driven)
        if k is not None:
            preset[o] = Field(o, "echo", echo=k, frames=frames)
    c = _infer_command(name, items, length, [], {}, lookups=False, preset=preset)
    by_off = {f.offset: f for f in c.fields}
    covered = {i for f in c.fields for i in range(f.offset, f.offset + f.width)}

    def unknown(o):
        return o in by_off and by_off[o].kind == "unknown"

    # echo of a label-driven query byte that no fit explained
    for o in range(length):
        if unknown(o) and echo_of(o) is not None:
            by_off[o] = Field(o, "echo", echo=echo_of(o), frames=frames)
    # counter: steps by the same non-zero amount from one reply to the next
    if len(datas) >= 4:
        for o in range(length):
            if unknown(o):
                steps = {(b[o] - a[o]) & 0xFF for a, b in zip(datas, datas[1:])}
                if len(steps) == 1 and 0 not in steps:
                    by_off[o] = Field(o, "counter", step=steps.pop(), frames=frames)
    # readings: whatever still varies. Two neighbouring bytes are read as one 16-bit number only when
    # one byte order changes smoothly and the other jumps (needs 8+ replies). A high byte with only two
    # values must also carry: in a real 16-bit number near a multiple of 256 the low byte wraps when
    # the high byte steps, so the joined number is far smoother than the two bytes read apart. A flag
    # byte (0 or 1 for charging) beside a level never carries, and is not the top of a 16-bit reading
    o = 0
    while o < length:
        if not unknown(o):
            o += 1
            continue
        width, end = 1, "le"
        if unknown(o + 1) and len(datas) >= 8:
            tv = {e: sum(abs(_get(b, o, 2, e) - _get(a, o, 2, e)) for a, b in zip(datas, datas[1:])) for e in ("le", "be")}
            apart = [sum(abs(b[i] - a[i]) for a, b in zip(datas, datas[1:])) for i in (o, o + 1)]
            for e, other in (("le", "be"), ("be", "le")):
                lo, hi = apart if e == "le" else apart[::-1]
                two = len({d[o + 1 if e == "le" else o] for d in datas}) == 2
                if tv[e] * 8 < tv[other] and not (two and tv[e] * 2 > lo + 256 * hi):
                    width, end = 2, e
        vals = [_get(d, o, width, end) for d in datas]
        by_off[o] = Field(o, "reading", width, end, limits=(min(vals), max(vals)), frames=frames)
        if width == 2:
            del by_off[o + 1]
        o += width
    fields = [by_off[k] for k in sorted(by_off)]
    for f in fields:
        f.observed, f.frames = [], f.frames[:20]
    if seen:
        fields = name_readings(fields, [r for _, r in got], seen, notes)
    readings = [f for f in fields if f.kind == "reading" and not f.name]
    hint = "mark what the vendor app displays (e.g. `usb-rea mark \"seen rpm 1180\"`) to name them"
    if readings:
        where = ("byte " if len(readings) == 1 and readings[0].width == 1 else "bytes ") + ", ".join(
            f"{f.offset}" + (f"-{f.offset + 1}" if f.width == 2 else "") for f in readings)
        if labelled:
            notes.append(f"{where} vary but do not follow the action values; they are listed as readings "
                         f"(meaning unknown, only the observed range is given); {hint}")
        else:
            notes.append(f"{where} vary with no label to explain them: listed as readings with their observed "
                         "range; label actions with the value you set (e.g. 'fan 1200') to fit them, or " + hint)
        if any(f.width == 2 for f in readings):
            notes.append("16-bit readings: byte order chosen because that order changes smoothly between replies "
                         "and the other jumps")
    if len(got) < 3:
        notes.append("fewer than 3 replies: record more to raise confidence")
    missing = len(pairs) - len(got) - (absent["count"] if absent else 0)
    if missing:
        notes.append(f"{missing} of {len(pairs)} queries got no reply of this shape within {WINDOW:g} s")
    samples = [(labels.get(q.frame, ""), q.frame, r.data.hex(" "), r.frame) for q, r in got[:20]]
    payload = _pattern(qdatas) if qdatas and qlen else ""
    if absent:
        what = f"{absent['length']}-byte replies" if absent.get("length") else "replies"
        notes.append(f"{absent['count']} {what} with byte {absent['offset']} = 0x{absent['value']:02x} are another "
                     f"message, sent while the app showed {absent['name']} {absent['shown']}; they are left out of "
                     "the table, and the driver returns None for every named reading when it gets one")
    return Response(name, source, q0.endpoint, q0.xfer_type, q0.setup, payload, shape[0], shape[1], length,
                    fields, len(got) + (absent["count"] if absent else 0), len(pairs), round(latency * 1000, 1),
                    samples, packet, None, notes, absent=absent)


def _tol(v: float) -> float:
    return max(1.0, 0.01 * abs(v))  # the app rounds what it shows: one unit, or 1% of big numbers


def _linear11(raw: int) -> float:
    """Decode a 16-bit PMBus LINEAR11 floating-point value (5-bit signed exp, 11-bit signed mantissa)."""
    exp = raw >> 11
    if exp >= 16:
        exp -= 32
    man = raw & 0x7FF
    if man >= 1024:
        man -= 2048
    return man * (2.0 ** exp)


def name_readings(fields: list[Field], replies: list[Transfer], seen: list[dict], notes: list[str]) -> list[Field]:
    """Give readings the names of what the vendor app showed ('seen rpm 1180').

    Each observation is compared with the last reply before it (what the app was showing when the
    marker was typed) or, failing that, the first one after it, within SEEN_WINDOW; if that does not
    fit, the other way round. A reading takes the name when it equals every observation of that name
    (2+ observations, within one unit or 1%; a value shown with decimals may also be sent as tenths,
    hundredths or thousandths, 'seen temp 41.5' as raw 415), or when a linear raw = value * scale + bias fits them
    exactly and survives leave-one-out (3+ observations, as for commands). Two neighbouring byte
    readings are also tried as one 16-bit LE/BE number, and four (or three plus a 0x00 high byte) as one
    32-bit LE/BE number, e.g. energy counters or uptime. When the app showed a negative value ('seen
    temp -5'), 8/16-bit readings are also tried as signed (two's complement) numbers. A name only ever
    seen as on/off ('seen pump on', 'seen pump off') is a status flag: it takes the one bit of a byte
    reading that is 1 exactly when the app showed 'on' (see name_flag); one seen as words ('seen mode
    silent', 'seen mode turbo') is a mode with one raw value per word (see name_mode). A name that
    fits more than one place is left out, with a note."""
    rts = [r.ts for r in replies]

    def near(ts, after):
        return _near(replies, ts, after, rts)

    by_name = defaultdict(list)
    for o in seen:
        by_name[o["name"]].append(o)
    # on/off flags first, words last: a mode or a small level may share its byte with flags
    def order(kv):
        vals = [o["value"] for o in kv[1]]
        return 2 if any(isinstance(v, str) for v in vals) else int(set(vals) != {0.0, 1.0})
    blanks = {}
    for name, obs in list(by_name.items()):
        # one word where the app usually shows a number ('seen battery unavailable'): the number is
        # named from the other observations, and the word may mark raw values past one end
        words = {o["value"] for o in obs if isinstance(o["value"], str)}
        if len(words) == 1 and len(words) < len(obs) and any(not isinstance(o["value"], str) for o in obs) \
                and len({o["value"] for o in obs} - words) > 2:
            blanks[name] = [o for o in obs if isinstance(o["value"], str)]
            by_name[name] = [o for o in obs if not isinstance(o["value"], str)]
    # Match in order of specificity: on/off flags, then exact numeric readings (zero-bias /
    # split-decimal / LINEAR11), then exact word modes (1-to-1 bijection), and only last arbitrary
    # linear / clamped / level / curve fallbacks. Otherwise a correlated sensor (e.g. pump_rpm
    # rising from quiet -> balanced -> performance) can steal a mode byte via a nonzero-bias line
    # before the mode that actually owns that reply is checked.
    ordered = sorted(by_name.items(), key=order)
    done_num: set[str] = set()
    passes = (
        [(n, o, False) for n, o in ordered if order((n, o)) == 0]
        + [(n, o, True) for n, o in ordered if order((n, o)) == 1]
        + [(n, o, False) for n, o in ordered if order((n, o)) == 2]
        + [(n, o, False) for n, o in ordered if order((n, o)) == 1]
    )
    for name, obs, exact_pass in passes:
        if name in done_num:
            continue
        tries = [[(o, r) for o in obs if (r := near(o["ts"], after))] for after in (False, True)]
        words = {isinstance(o["value"], str) for o in obs}
        if len(words) > 1:
            notes.append(f"'{name}' was seen both as a number and as a word: left unnamed; "
                         "use one kind of value per name")
            continue
        if words == {True}:
            fields = name_mode(name, fields, replies, tries, notes)
            continue
        if {o["value"] for o in obs} == {0.0, 1.0}:
            fields = name_flag(name, fields, replies, tries, notes)
            continue
        free = [f for f in fields if f.kind == "reading" and not f.name and not f.bit_width]
        # every byte of an unnamed reading, so a 16-bit number is found even where the smoothness
        # guess in decode() grouped its bytes the other way (e.g. 16-17 instead of 17-18)
        fb = sorted({i for f in free for i in range(f.offset, f.offset + f.width)})
        consts = {f.offset for f in fields if f.kind == "const" and f.width == 1 and f.const}
        # A 16-bit reading whose values stayed inside one 256-step band (e.g. a +12V or +5V rail)
        # has a non-zero constant high byte during the capture. Offer it for exact (zero-bias)
        # matches only, so it beats a 1-byte fit with a -256*hi bias without adding linear-fit ambiguity.
        const_by_off = {f.offset: f.const for f in fields if f.kind == "const" and f.width == 1}
        const_hi = [(o - 1, 2, "be") for o in fb if o - 1 in consts] + [
            (o, 2, "le") for o in fb if o + 1 in consts]
        # Same idea for 32-bit readings whose upper bytes stayed constant during a short capture
        # (such as a PSU uptime counter): require 1-2 varying low bytes and at least one non-zero
        # constant in the upper two bytes so u16 readings next to 0x00 0x00 padding stay u16.
        const_hi32 = []
        for off in range(max((max(fb, default=-1) + 1), 0)):
            if all(b in fb or b in const_by_off for b in range(off, off + 4)):
                v_cnt = sum(b in fb for b in range(off, off + 4))
                if v_cnt in (1, 2) and all(b in fb for b in range(off, off + v_cnt)) and (
                    const_by_off.get(off + 2, 0) or const_by_off.get(off + 3, 0)
                ):
                    const_hi32.append((off, 4, "le"))
            be_off = off - 3
            if be_off >= 0 and all(b in fb or b in const_by_off for b in range(be_off, be_off + 4)):
                v_cnt = sum(b in fb for b in range(be_off, be_off + 4))
                if v_cnt in (1, 2) and all(b in fb for b in range(be_off + 4 - v_cnt, be_off + 4)) and (
                    const_by_off.get(be_off, 0) or const_by_off.get(be_off + 1, 0)
                ):
                    const_hi32.append((be_off, 4, "be"))
        const_hi32 = sorted(set(const_hi32))
        cands = [(o, 1, "le") for o in fb] + [(o, 2, e) for o in fb if o + 1 in fb for e in ("le", "be")] + [
            (off, 4, e) for off, e in _u32_spans(fields)] + const_hi + const_hi32
        exact_only = {(*c, sg, 0, None) for c in const_hi + const_hi32 for sg in (False, True)}
        # a negative value on screen: 8/16-bit readings whose top bit gets set may be two's complement
        cands = [(*c, False, 0, None) for c in cands] + [
            (*c, True, 0, None) for c in cands if c[1] <= 2 and min(o["value"] for o in obs) < 0
            and any(_get(r.data, c[0], c[1], c[2], True) < 0 for r in replies)]
        decimals = any(o["value"] != int(o["value"]) for o in obs)
        # a value shown with one or two decimals may also be sent as a whole-number byte and a
        # byte with the tenths (0..9) or hundredths (0..99), either adjacent ('seen temp 33.1' as 21 01)
        # or at separate offsets (e.g. byte 10 + byte 14 / 10). Allow a constant whole-number byte
        # when the reading stayed in one integer band during a short capture.
        if decimals and min(o["value"] for o in obs) >= 0:
            whole_offs = sorted(set(fb) | consts)
            frac_offs = [fo for fo in sorted(fb) if len({r.data[fo] for r in replies}) > 1]
            for o in whole_offs:
                for fo in frac_offs:
                    if fo == o:
                        continue
                    for k in (10, 100):
                        if all(r.data[fo] < k for r in replies):
                            cands.append((o, 2 if fo == o + 1 else 1, "le", False, k, fo))
        # a value shown with decimals ('seen temp 41.5') is often sent as tenths, hundredths or thousandths
        scales = (1.0,) + ((10.0, 100.0, 1000.0) if decimals else ())
        # 16-bit binary fixed-point / PMBus ULINEAR16 (raw = value * 2^n, e.g. Q4.12 voltages at 4096)
        pow2_scales = tuple(float(1 << n) for n in range(4, 15)) if decimals else ()
        # PMBus LINEAR11 (16-bit LE float: 5-bit signed exp, 11-bit signed mantissa): also allow
        # a constant high byte when the reading stayed in one exponent/mantissa band during capture.
        lin11_offs = sorted({o for o in fb if o + 1 in fb or o + 1 in consts})

        def find(tries, trim=None):
            """Readings that fit the observations; with trim, each byte is also tried with the app
            holding its top (or bottom) value: see _clamped."""
            exact, pow2, fitted, split = [], [], [], []
            for c in cands:
                off, w, end, sg, frac, frac_off = c
                xy = [([o["value"] for o, _ in pts], [_reading(r.data, c) for _, r in pts], pts) for pts in tries]
                if trim:
                    xy = [t for xs, ys, pts in xy if (t := _clamped(xs, ys, pts, c, held, trim))]
                if frac:
                    # must match what the app showed to its last digit
                    ok = [pts for xs, ys, pts in xy if len(pts) >= 2 and all(abs(y - x) <= 0.5 / frac + 1e-9 for x, y in zip(xs, ys))]
                    if ok:
                        split.append((off, w, end, sg, 1.0, 0.0, ok[0], frac, None, frac_off))
                    continue
                same = sorted((sum(abs(y - x * k) for x, y in zip(xs, ys)) / k, k, i, pts)
                              for k in scales for i, (xs, ys, pts) in enumerate(xy)
                              if len(pts) >= 2 and all(abs(y - x * k) <= _tol(x * k) for x, y in zip(xs, ys)))
                pow2_tol = 0.0055 if any(round(o["value"] * 10) != o["value"] * 10 for o in obs) else 0.055
                pow2_same = sorted(
                    (sum(abs(y / k - x) for x, y in zip(xs, ys)), k, i, pts)
                    for k in pow2_scales for i, (xs, ys, pts) in enumerate(xy)
                    if not same and w == 2 and trim is None
                    and len(pts) >= 2 and len(set(xs)) >= 2 and len(set(ys)) >= 2
                    and all(abs(y / k - x) <= pow2_tol for x, y in zip(xs, ys))
                )
                if c in exact_only:
                    if same:
                        exact.append((off, w, end, sg, same[0][1], 0.0, same[0][3], 0, None, None))
                    elif pow2_same:
                        pow2.append((off, w, end, sg, pow2_same[0][1], 0.0, pow2_same[0][3], 0, None, None))
                    continue
                # a line through raw values of only two kinds is a threshold, not a reading: a 0/1 charging
                # flag splits the battery levels shown at some point, and a rounded line can always put
                # the split there. A fitted reading needs three or more different raw values
                # nor can a byte be the reading when the app showed values far apart while it held one raw
                # value: the high byte of a 16-bit voltage stays 0x0e while the battery shown goes from
                # 20 to 55, and a line of one raw step per 33 percent fitted it
                fits = [(*fit, pts) for xs, ys, pts in xy
                        if len(pts) >= 3 and len(set(ys)) >= 3 and _one_value_each(xs, ys)
                        and (fit := _fit_linear(xs, ys)) not in (None, (1.0, 0.0))]
                # the app may drop the fraction instead of rounding (map() in C: raw * 100 // 19). When a
                # rounded line is only within one of what the app showed, a whole-number division that
                # gives every shown value exactly is the better answer
                floors = [(fl, pts) for xs, ys, pts in xy
                          if not sg and len(pts) >= 5 and all(x == int(x) for x in xs)
                          and (fl := _fit_floor(ys, [int(x) for x in xs]))]
                rounds = [f for f in fits if floors and f[0] and all(round((y - f[1]) / f[0]) == x
                                                 for x, y in zip([o["value"] for o, _ in f[2]],
                                                                 [_reading(r.data, c) for _, r in f[2]]))]
                if same:
                    exact.append((off, w, end, sg, same[0][1], 0.0, same[0][3], 0, None, None))  # the closer pairing and scale
                elif pow2_same:
                    pow2.append((off, w, end, sg, pow2_same[0][1], 0.0, pow2_same[0][3], 0, None, None))
                elif floors and not rounds:
                    (x0, n, d), pts = floors[0]
                    fitted.append((off, w, end, sg, d / n, float(x0), pts, 0, (n, d), None))
                elif fits:
                    fitted.append((off, w, end, sg, *fits[0], 0, None, None))
            lin11 = []
            if trim is None:
                for off in lin11_offs:
                    best = None
                    for i, pts in enumerate(tries):
                        if len(pts) < 2 or len({o["value"] for o, _ in pts}) < 2:
                            continue
                        raws = [_get(r.data, off, 2, "le", False) for _, r in pts]
                        if not any(raw >> 11 for raw in raws):  # exp == 0 everywhere is plain u16le
                            continue
                        decs = [_linear11(raw) for raw in raws]
                        if all(abs(dec - o["value"]) <= max(0.05 if decimals else 0.5, 0.005 * abs(o["value"]))
                               for (o, _), dec in zip(pts, decs)):
                            err = sum(abs(dec - o["value"]) for (o, _), dec in zip(pts, decs))
                            cand = (err, i, pts)
                            if best is None or cand[:2] < best[:2]:
                                best = cand
                    if best is not None:
                        lin11.append((off, 2, "le", False, 1.0, 0.0, best[2], -1, None, None))
            # a split decimal that matches every digit beats a whole byte that is only within one unit;
            # prefer adjacent pairs when both an adjacent and a non-adjacent pair match the same scale
            adj_split = [h for h in split if h[9] == h[0] + 1]
            if adj_split:
                split = adj_split
            hits = split[:1] if len(split) == 1 or len({h[7] for h in split}) == len(split) else split
            if exact_pass:
                return hits or exact or pow2 or lin11
            return hits or exact or pow2 or lin11 or fitted

        held = {}
        hits = find(tries)
        if exact_pass:
            if not hits:
                continue
            done_num.add(name)
        if not exact_pass and not hits and not decimals:
            # the app may hold its end value past a raw value (map() clamps first: a battery byte above
            # 0x9a still shows 100), and no line goes through those
            for every in ((False, False), (True, False), (False, True), (True, True)):
                hits = [h for h in find(tries, every) if _clamp_holds(h, held)]
                if hits:
                    break
        if not exact_pass and not hits and all(o["value"] >= 0 and o["value"] == int(o["value"]) for o in obs):
            fields = name_level(name, fields, replies, tries, notes)
            if any(f.name == name for f in fields):
                continue
            fields = name_curve(name, fields, [c for c in cands if c not in exact_only], tries, replies, notes)
            continue
        if len(hits) > 1:
            where = ", ".join((f"{o}-{o + w - 1} {e}" if w > 1 else f"{o}") + (" signed" if sg else "")
                              for o, w, e, sg, *_ in hits)
            notes.append(f"'{name}' fits several readings (bytes {where}): left unnamed; "
                         "note values while they differ more")
        if len(hits) != 1:
            continue
        off, w, end, sg, scale, bias, pts, frac, ratio, frac_off = hits[0]
        is_lin11 = frac == -1
        if is_lin11:
            vals = [round(_linear11(_get(r.data, off, 2, "le", False)), 4) for r in replies]
            f = Field(off, "reading", 2, "le", scale=1.0, bias=0.0, limits=(min(vals), max(vals)), name=name,
                      linear11=True, frames=[r.frame for r in replies][:20],
                      observed=[(o["value"], f"0x{_get(r.data, off, 2, 'le', False):04x}", r.frame, o["time"])
                                for o, r in pts])
        else:
            c = (off, w, end, sg, frac, frac_off)
            clamp = None
            if c in held:  # the observations the app held at an end value count as evidence too
                clamp, pts = held[c][id(pts)][1:3]
            vals = [_reading(r.data, c) for r in replies]
            fo = frac_off if frac_off is not None else off + 1
            f = Field(off, "reading", w, end, scale=scale, bias=bias, limits=(min(vals), max(vals)), name=name,
                      signed=sg, frac=frac or None,
                      frac_offset=(fo if frac and fo != off + 1 else None),
                      ratio=ratio, clamp=clamp, frames=[r.frame for r in replies][:20],
                      observed=[(o["value"], f"{r.data[off]}, {r.data[fo]}" if frac else _reading(r.data, c),
                                 r.frame, o["time"]) for o, r in pts])
        fields = _take(fields, f, replies)
    for name, obs in blanks.items():
        fields = name_blank(name, obs, fields, near, notes)
    for off in sorted({f.offset for f in fields if f.bit_width and f.name}):
        rest = 0
        for a, b in zip(replies, replies[1:]):
            rest |= a.data[off] ^ b.data[off]
        rest &= ~_named_bits(fields, off) & 0xFF
        if rest:
            notes.append(f"byte {off}: bits other than the named ones also change (mask 0x{rest:02x}); not described")
    return fields


def _clamped(xs: list, ys: list, pts: list, c: tuple, held: dict, every: tuple = (False, False)):
    """xs (shown) and ys (raw) without the observations where the app held its top or bottom value
    past a raw value: at the top shown value only the raw nearest the others is kept (the lowest one
    for a rising reading), at the bottom likewise. every: (bottom, top) drop every observation at
    that end instead, for an end value seen once. Returns None when nothing was dropped or the
    direction is unclear; held[c][id(trimmed pts)] keeps (dropped, clamp, all pts, trimmed pts)."""
    if len(xs) < 4 or any(isinstance(x, str) for x in xs):
        return None
    lo, hi = min(xs), max(xs)
    mid = sorted((x, y) for x, y in zip(xs, ys) if lo < x < hi)
    if len({y for _, y in mid}) < 2:
        return None
    my = [y for _, y in mid]
    sign = 1 if my == sorted(my) else -1 if my == sorted(my, reverse=True) else 0
    if not sign:
        return None
    top = [y for x, y in zip(xs, ys) if x == hi]
    bot = [y for x, y in zip(xs, ys) if x == lo]
    keep_top = min(top) if sign > 0 else max(top)
    keep_bot = max(bot) if sign > 0 else min(bot)
    drop = [i for i, (x, y) in enumerate(zip(xs, ys))
            if x == hi and (every[1] or y != keep_top) or x == lo and (every[0] or y != keep_bot)]
    if not drop:
        return None
    dropped = [(xs[i], ys[i]) for i in drop]
    clamp = (lo if any(x == lo for x, _ in dropped) else None, hi if any(x == hi for x, _ in dropped) else None)
    kept = [i for i in range(len(xs)) if i not in drop]
    sub = [pts[i] for i in kept]
    held.setdefault(c, {})[id(sub)] = (dropped, clamp, pts, sub)
    return [xs[i] for i in kept], [ys[i] for i in kept], sub


def _clamp_holds(h: tuple, held: dict) -> bool:
    """The fit h, made without the held observations, gives the held end value or more past it
    for each of them, so the app holding that value explains them."""
    off, w, end, sg, scale, bias, pts, frac, ratio, frac_off = h
    c = (off, w, end, sg, frac, frac_off)
    if frac or c not in held or id(pts) not in held[c]:
        return False
    dropped, (lo, hi), _, _ = held[c][id(pts)]
    for x, raw in dropped:
        v = (raw - bias) * ratio[0] // ratio[1] if ratio else (raw - bias) / scale
        if not (hi is not None and x == hi and v >= hi or lo is not None and x == lo and v <= lo):
            return False
    return True


def name_blank(name: str, obs: list[dict], fields: list[Field], near, notes: list[str]) -> list[Field]:
    """The app showed a word instead of the number (obs: 'seen battery unavailable') for raw values
    past one end of those it showed numbers for: HeadsetControl calls a voltage below its lowest
    calibration point unavailable. The reading gets `blank` (lo, hi, word), the cut at the last raw
    value the app showed a number for, and the driver returns None past it. Words among the numbers
    are left unexplained, with a note."""
    word = obs[0]["value"]
    f = next((x for x in fields if x.name == name and x.kind == "reading" and not x.bit_width), None)
    if f is None or not f.observed:
        return fields
    c = (f.offset, f.width, f.endian, f.signed, f.frac or 0, f.frac_offset)
    raws = [_reading(r.data, c) for o in obs if (r := near(o["ts"], False))]
    shown = [x[1] for x in f.observed]
    if not raws or isinstance(shown[0], str):
        return fields
    lo, hi = min(shown), max(shown)
    if max(raws) < lo:
        f.blank = (lo, None, word)
    elif min(raws) > hi:
        f.blank = (None, hi, word)
    else:
        notes.append(f"'{name}' was seen as {word} at raw values among those it was seen as a number for "
                     f"({min(raws):g}..{max(raws):g}); not explained")
        return fields
    cut = f"below {lo:g} (the highest raw seen as {word}: {max(raws):g})" if f.blank[0] is not None else \
        f"above {hi:g} (the lowest raw seen as {word}: {min(raws):g})"
    notes.append(f"'{name}' was seen as {word} {len(raws)} times, always {cut}; the driver returns None there. "
                 "The exact cut lies between those two values")
    return fields


def _one_value_each(shown: list, raws: list) -> bool:
    """Every raw value goes with one shown value, give or take what the app rounds (see _tol)."""
    by = defaultdict(list)
    for x, y in zip(shown, raws):
        by[y].append(x)
    return all(max(v) - min(v) <= 2 * _tol(max(abs(x) for x in v)) for v in by.values())


def _fit_curve(raws: list, shown: list[int], most: int = 400) -> list[tuple[int, int]] | None:
    """Calibration points (raw, shown) that give every shown value: a battery percentage the app reads
    off the voltage through a table, straight between two points and the fraction dropped (see
    infer.curve_value). The points are whole numbers, captured ones or ones between two captured
    values (the app's own points are rarely among the voltages captured), as few as can be. Among
    those, round values (multiples of 10, then 5) and captured points are taken first, and a point
    between two captured values sits in the middle of the places that work. Every stretch must hold
    a captured value it gets right (two when neither end was captured), and there must be four or
    more captured values per stretch, so the curve is never just the capture joined up. Needs 5+
    different raw values and 3+ shown ones that only rise (or only fall), one shown value per raw
    value. Between captured values the curve can be one off where the app's point lies between two
    of them."""
    got = {}
    for x, y in zip(raws, shown):
        if x != int(x) or got.setdefault(int(x), y) != y:
            return None
    pts = sorted(got.items())
    n = len(pts)
    ys = [y for _, y in pts]
    if n < 5 or n > most or len(set(ys)) < 3:
        return None
    sign = 1 if ys == sorted(ys) else -1 if ys == sorted(ys, reverse=True) else 0
    if not sign:
        return None
    # a falling curve is a rising one upside down: the fraction dropped towards zero is then
    # rounding up, which is rounding down of the negated values
    P = [(x, sign * y) for x, y in pts]
    step = median(b[0] - a[0] for a, b in zip(P, P[1:]))
    # knots: (x, y, index of the captured point at or before x, captured?). Past either end the
    # curve stays at the end value, so a knot out there has that value
    point = {i: (x, y, i, True) for i, (x, y) in enumerate(P)}
    between = defaultdict(list)
    for i in range(-1, n):
        xa, ya = P[i] if i >= 0 else (P[0][0] - int(step), P[0][1])
        xb, yb = P[i + 1] if i + 1 < n else (P[-1][0] + int(step), P[-1][1])
        if (xb - xa - 1) * (yb - ya + 1) <= 400:
            between[i] = [(x, y, i, False) for x in range(xa + 1, xb) for y in range(ya, yb + 1)]

    def reach(a):
        """Knots that a straight stretch from knot a reaches with every captured value on it right."""
        xa, ya, i, cap = a
        lo, hi, inside, out = Fraction(-1 << 32), Fraction(1 << 32), 0, []

        def take(b):
            if b[0] > xa and inside >= (1 if cap or b[3] else 2) and lo <= Fraction(b[1] - ya, b[0] - xa) < hi:
                out.append(b)
        for j in range(i + 1, n + 1):
            for b in between.get(j - 1, ()):
                take(b)
            if j == n:
                break
            take(point[j])
            x, y = P[j]
            if x > xa:
                lo, hi = max(lo, Fraction(y - ya, x - xa)), min(hi, Fraction(y + 1 - ya, x - xa))
                if lo >= hi:
                    break
                inside += 1
        return out

    def score(k):
        return 2 * (2 if k[1] % 10 == 0 else 1 if k[1] % 5 == 0 else 0) + k[3]

    starts = [point[0]] + between.get(-1, [])
    best = {a: (score(a), None) for a in starts}
    frontier, depth = starts, 0
    while frontier and 4 * depth < n - 1:
        depth += 1
        nxt = {}
        for a in frontier:
            for b in reach(a):
                if b not in best and (b not in nxt or best[a][0] + score(b) > nxt[b][0]):
                    nxt[b] = (best[a][0] + score(b), a)
        best.update(nxt)
        done = [b for b in nxt if b[2] == n - 1]
        if done:
            if 4 * depth > n - 1:
                return None
            k = max(done, key=lambda b: nxt[b][0])
            path = []
            while k is not None:
                path.append(k)
                k = best[k][1]
            path.reverse()
            for j in range(1, len(path) - 1):
                if not path[j][3]:
                    same = [b for b in between[path[j][2]] if b[1] == path[j][1]
                            and b in reach(path[j - 1]) and path[j + 1] in reach(b)]
                    path[j] = same[len(same) // 2]
            return [(x, sign * y) for x, y, _, _ in path]
        frontier = list(nxt)
    return None


def name_curve(name: str, fields: list[Field], cands: list, tries: list, replies: list[Transfer],
               notes: list[str]) -> list[Field]:
    """A reading the app shows through calibration points (see _fit_curve), tried when no formula
    and no bit group fits. A curve that fits more than one place is left out, with a note."""
    hits = []
    for c in cands:
        off, w, end, sg, frac, _ = c
        if sg or frac or w > 2:
            continue
        for pts in tries:
            curve = _fit_curve([_reading(r.data, c) for _, r in pts], [int(o["value"]) for o, _ in pts])
            if curve:
                hits.append((c, curve, pts))
                break
    if len(hits) > 1:
        where = ", ".join(f"{o}-{o + w - 1} {e}" if w > 1 else f"{o}" for (o, w, e, *_), _, _ in hits)
        notes.append(f"'{name}' fits a curve in several readings (bytes {where}): left unnamed; "
                     "note values while they differ more")
    if len(hits) != 1:
        return fields
    c, curve, pts = hits[0]
    off, w, end, _, _, _ = c
    vals = [_reading(r.data, c) for r in replies]
    f = Field(off, "reading", w, end, scale=1.0, bias=0.0, limits=(min(vals), max(vals)), name=name,
              curve=curve, frames=[r.frame for r in replies][:20],
              observed=[(o["value"], _reading(r.data, c), r.frame, o["time"]) for o, r in pts])
    raws = {_reading(r.data, c) for _, r in pts}
    loose = [f"{x}" for x, _ in curve if x not in raws]
    if loose:
        notes.append(f"'{name}' is read through {len(curve)} points; {len(loose)} of them ({', '.join(loose)}) lie "
                     "between two captured values and their exact place there is a guess, so between captured "
                     "values the driver can be one off; capture values near them to pin them down")
    else:
        notes.append(f"'{name}' is read through {len(curve)} points taken from the captured values; between "
                     "them the driver draws straight lines, which match the app everywhere only when the "
                     "app's own calibration points were captured")
    return _take(fields, f, replies)


def _fit_floor(raws: list, shown: list[int], nums=(1, 10, 100, 1000)) -> tuple[int, int, int] | None:
    """shown = (raw - x0) * n // d with whole numbers, the way C code such as map() scales a raw byte
    to a percentage and drops the fraction. n is tried as 1, 10, 100 and 1000 in turn; for the first
    one that fits, every d and x0 that give each shown value exactly are collected, and the fit is
    only kept when there is exactly one. Needs 5+ different raw values and 3+ shown ones, all >= 0."""
    pts = sorted(set(zip(raws, shown)))
    if (len({x for x, _ in pts}) < 5 or len({y for _, y in pts}) < 3 or min(y for _, y in pts) < 0
            or any(x != int(x) for x, _ in pts)):
        return None
    pts = [(int(x), y) for x, y in pts]
    (x1, y1), (x2, y2) = pts[0], pts[-1]
    if y2 <= y1 or any(b[1] < a[1] for a, b in zip(pts, pts[1:])):
        return None
    for n in nums:
        # (y2 - y1) <= (x2 - x1) * n / d < (y2 - y1) + 2 bounds d
        dlo = max(1, n * (x2 - x1) // (y2 - y1 + 2))
        dhi = n * (x2 - x1) // max(y2 - y1 - 1, 1) + 1
        sols = []
        for d in range(dlo, min(dhi, 1 << 16) + 1):
            # y <= (x - x0) * n / d < y + 1 for every point: x * n - (y + 1) * d < x0 * n <= x * n - y * d
            lo = max(x * n - (y + 1) * d for x, y in pts) // n + 1
            hi = min(x * n - y * d for x, y in pts) // n
            sols += [(x0, n, d) for x0 in range(lo, hi + 1)]
            if len(sols) > 1:
                return None
        if sols:
            return sols[0]
    return None


def name_level(name: str, fields: list[Field], replies: list[Transfer], tries: list, notes: list[str]) -> list[Field]:
    """Small number packed into part of a byte ('seen level 3', 'seen battery 2'), tried only when no
    whole reading fits: the free bits beside named flags or modes (each contiguous run, trimmed to the
    bits that change between replies, so reserved bits that stay fixed are left out), or either nibble
    of an unnamed byte reading. The raw bits must equal every observation of a pairing
    with 2+ observations and 2+ different values. A level that fits more than one place is left out."""
    groups = []
    for off in sorted({f.offset for f in fields if f.kind == "reading" and f.name and f.bit_width}):
        used, bit = _named_bits(fields, off), 0
        while bit < 8:
            if used >> bit & 1:
                bit += 1
                continue
            lo = bit
            while bit < 8 and not used >> bit & 1:
                bit += 1
            ch = 0
            for a, b in zip(replies, replies[1:]):
                ch |= (a.data[off] ^ b.data[off]) >> lo & ((1 << (bit - lo)) - 1)
            if ch & (ch - 1):  # 2+ changing bits: from the lowest to the highest of them
                a, z = (ch & -ch).bit_length() - 1, ch.bit_length()
                groups.append((off, lo + a, z - a))
    unnamed = [f for f in fields
               if f.kind == "reading" and f.width == 1 and not f.name and not f.bit_width]
    groups += [(f.offset, lo, 4) for f in unnamed for lo in (0, 4)]
    # a number in seven bits of a byte whose other bit is a flag the app did not label, e.g. a
    # battery percentage in bits 0-6 with a microphone-up bit in bit 7 (Corsair Void). The 7-bit
    # group is only offered when the bit outside it changes, so a byte that is one plain reading
    # is not also offered as a 7-bit one.
    for f in unnamed:
        for lo, bw in ((0, 7), (1, 7)):
            outside = 7 if lo == 0 else 0
            changed = 0
            for a, b in zip(replies, replies[1:]):
                changed |= a.data[f.offset] ^ b.data[f.offset]
            if changed & (1 << outside):
                groups.append((f.offset, lo, bw))
    hits = []
    for off, lo, bw in groups:
        get = lambda d: (d[off] >> lo) & ((1 << bw) - 1)
        pts = next((pts for pts in tries if len(pts) >= 2 and len({o["value"] for o, _ in pts}) >= 2
                    and all(get(r.data) == o["value"] for o, r in pts)), None)
        if pts:
            hits.append((off, lo, bw, pts))
    if len(hits) > 1:
        where = ", ".join(f"byte {o} bits {lo}-{lo + bw - 1}" for o, lo, bw, _ in hits)
        notes.append(f"'{name}' fits several bit groups ({where}): left unnamed; note values while they differ more")
    if len(hits) != 1:
        return fields
    off, lo, bw, pts = hits[0]
    get = lambda d: (d[off] >> lo) & ((1 << bw) - 1)
    vals = [get(r.data) for r in replies]
    f = Field(off, "reading", 1, "le", scale=1.0, bias=0.0, limits=(min(vals), max(vals)), name=name,
              bit_offset=lo, bit_width=bw, frames=[r.frame for r in replies][:20],
              observed=[(o["value"], get(r.data), r.frame, o["time"]) for o, r in pts])
    return sorted([x for x in fields if not (x.offset == off and not x.name)] + [f],
                  key=lambda x: (x.offset, x.bit_offset or 0))


def _reading(data: bytes, c: tuple) -> float:
    """Value of candidate c = (offset, width, endian, signed, frac[, frac_offset]): frac > 0 is a
    whole-number byte plus a byte of tenths (10) or hundredths (100) at frac_offset (default offset+1)."""
    off, w, end, sg, frac, *rest = c
    if frac:
        fo = rest[0] if rest and rest[0] is not None else off + 1
        return round(data[off] + data[fo] / frac, 2)
    return _get(data, off, w, end, sg)


def _take(fields: list[Field], f: Field, replies: list[Transfer]) -> list[Field]:
    """Put the named reading f in place of the unnamed readings it overlaps; their other bytes stay
    behind as byte readings."""
    span = set(range(f.offset, f.offset + f.width))
    if f.frac and f.frac_offset is not None:
        span.add(f.frac_offset)
    keep, left = [], set()
    for x in fields:
        mine = set(range(x.offset, x.offset + x.width))
        if mine & span:
            left |= mine - span
        else:
            keep.append(x)
    for o in sorted(left):
        vals = [r.data[o] for r in replies]
        keep.append(Field(o, "reading", limits=(min(vals), max(vals)), frames=[r.frame for r in replies][:20]))
    return sorted(keep + [f], key=lambda x: x.offset)


def _named_bits(fields: list[Field], off: int) -> int:
    """Mask of the bits of byte `off` already taken by named flags and modes."""
    return sum(((1 << f.bit_width) - 1) << f.bit_offset for f in fields
               if f.offset == off and f.name and f.bit_width)


def _u32_spans(fields: list[Field]) -> list[tuple[int, str]]:
    """(offset, byte order) of 4-byte windows that could hold one 32-bit reading: unnamed 8/16-bit
    readings that fill it exactly, or fill three bytes with a constant 0x00 as the high byte (a
    counter that has not reached 2**24 yet). Needs 3+ varying bytes, so a u16 reading next to zero
    padding is never also offered as u32."""
    at = {f.offset: f for f in fields}
    out = []
    for off in sorted(at):
        free, end = [], off
        while end in at and end < off + 4:
            f = at[end]
            if f.kind == "reading" and not f.name and not f.bit_width:
                free += range(end, end + f.width)
            elif not (f.kind == "const" and f.const == 0 and f.width == 1):
                break
            end += f.width
        if end != off + 4 or len(free) < 3:
            continue
        for e, high in (("le", off + 3), ("be", off)):
            if len(free) == 4 or high not in free:
                out.append((off, e))
    return out


def name_flag(name: str, fields: list[Field], replies: list[Transfer], tries: list, notes: list[str]) -> list[Field]:
    """Status flag ('seen pump on' / 'seen pump off'): the bit of a byte reading that is 1 every time
    the app showed on and 0 every time it showed off (both states must be seen). Several flags can share
    a byte; a bit that is not alone in fitting (two bits that always flip together) is left unnamed."""
    offs = sorted({f.offset for f in fields if f.kind == "reading" and f.width == 1 and (not f.name or f.bit_width)})
    hits = []
    for off in offs:
        for bit in range(8):
            if _named_bits(fields, off) >> bit & 1:
                continue
            pts = next((pts for pts in tries if {o["value"] for o, _ in pts} == {0.0, 1.0}
                        and all((r.data[off] >> bit) & 1 == o["value"] for o, r in pts)), None)
            if pts:
                hits.append((off, bit, pts))
    if len(hits) > 1:
        where = ", ".join(f"byte {o} bit {b}" for o, b, _ in hits)
        notes.append(f"'{name}' (on/off) fits several bits ({where}): left unnamed; note it while other states differ")
    if len(hits) != 1:
        return fields
    off, bit, pts = hits[0]
    f = Field(off, "reading", 1, "le", limits=(0, 1), name=name, bit_offset=bit, bit_width=1,
              frames=[r.frame for r in replies][:20],
              observed=[(o["value"], (r.data[off] >> bit) & 1, r.frame, o["time"]) for o, r in pts])
    return sorted([x for x in fields if not (x.offset == off and not x.name)] + [f],
                  key=lambda x: (x.offset, x.bit_offset or 0))


def name_mode(name: str, fields: list[Field], replies: list[Transfer], tries: list, notes: list[str]) -> list[Field]:
    """Mode or other enum value ('seen mode silent', 'seen mode turbo', 'seen profile gaming'): a byte
    reading whose raw value is the same every time the app showed one word and differs between words.
    Needs 2+ different words and 3+ observations, so at least one word is seen twice and could have
    disagreed. When the whole byte does not give one value per word (other bits change on their own),
    or it holds named flags, only the bits that differ between the words are tried (one contiguous
    group, e.g. bits[4:6]). Both bytes of an unnamed 16-bit reading are tried too (a rarely changing
    mode byte next to a drifting one looks like one u16), and the other byte becomes a u8 reading again.
    A mode that fits more than one place is left unnamed, with a note."""
    offs = sorted({f.offset for f in fields if f.kind == "reading" and f.width == 1 and (not f.name or f.bit_width)}
                  | {o for f in fields if f.kind == "reading" and f.width == 2 and not f.name
                     for o in (f.offset, f.offset + 1)})
    hits = []
    for off in offs:
        used = _named_bits(fields, off)
        for pts in tries:
            if len(pts) < 3 or len({o["value"] for o, _ in pts}) < 2:
                continue
            raws = [r.data[off] & ~used for _, r in pts]
            diff = 0
            for x in raws:
                diff |= x ^ raws[0]
            if not diff:
                continue
            lo, bw = (diff & -diff).bit_length() - 1, diff.bit_length() - (diff & -diff).bit_length() + 1
            mask = ((1 << bw) - 1) << lo
            if mask & used:
                continue
            # the whole byte first (other bits may still change between modes); if it is not one value
            # per word, or the byte holds named flags, only the bits that differ between the words
            for group in ((False, True) if not used else (True,)):
                table: dict[int, str] = {}
                if all(table.setdefault((x >> lo) & ((1 << bw) - 1) if group else x, o["value"]) == o["value"]
                       for x, (o, _) in zip(raws, pts)) and len(table) == len({o["value"] for o, _ in pts}):
                    break
            else:
                continue
            hits.append((off, (lo, bw) if group else (None, None), table, pts))
            break
    if len(hits) > 1:
        where = ", ".join(f"byte {o}" + (f" bits[{bo}:{bo + bw}]" if bo is not None else "") for o, (bo, bw), _, _ in hits)
        words = ", ".join(sorted({o["value"] for pts in tries for o, _ in pts}))
        notes.append(f"'{name}' ({words}) fits several places ({where}): left unnamed; "
                     "note it while other readings differ")
    if len(hits) != 1:
        return fields
    off, (bo, bw), table, pts = hits[0]
    get = (lambda d: d[off]) if bo is None else (lambda d: (d[off] >> bo) & ((1 << bw) - 1))
    vals = [get(r.data) for r in replies]
    f = Field(off, "reading", 1, "le", limits=(min(vals), max(vals)), name=name, table=dict(sorted(table.items())),
              bit_offset=bo, bit_width=bw, frames=[r.frame for r in replies][:20],
              observed=[(o["value"], get(r.data), r.frame, o["time"]) for o, r in pts])
    rest = []
    for x in fields:
        if x.kind == "reading" and not x.name and x.width == 2 and x.offset <= off <= x.offset + 1:
            other = x.offset + (off == x.offset)   # the byte of the u16 reading that is not the mode
            vals = [r.data[other] for r in replies]
            rest.append(Field(other, "reading", limits=(min(vals), max(vals)), frames=x.frames))
        elif not (x.offset == off and not x.name):
            rest.append(x)
    return sorted(rest + [f], key=lambda x: (x.offset, x.bit_offset or 0))


def link_command_ids(responses: list[Response], qconsts: dict[str, dict[int, int]]):
    """A constant reply byte that equals a constant query byte, with different values for different
    queries on the same reply endpoint, is an echoed command id."""
    by_ep = defaultdict(list)
    for r in responses:
        if r.query in qconsts:
            by_ep[r.endpoint].append(r)
    for rs in by_ep.values():
        if len(rs) < 2:
            continue
        for o in range(max(r.length for r in rs)):
            hit = [(r, f) for r in rs for f in r.fields if f.offset == o and f.kind == "const"]
            if len(hit) < 2 or len({f.const for _, f in hit}) < 2:
                continue
            ks = set.intersection(*({k for k, v in qconsts[r.query].items() if v == f.const} for r, f in hit))
            fs = [f for _, f in hit]
            if ks:
                for f in fs:
                    f.kind, f.echo = "echo", min(ks)


def query_command(name: str, qs: list[Transfer], counters: dict | None = None) -> Command:
    """Explain a background poll's own bytes (constant, sequence counter, checksum) so a driver can send it."""
    qs = sorted(qs, key=lambda t: t.frame)
    n = min(len(t.data) for t in qs)
    qs = [t for t in qs if len(t.data) == n]
    # checksums first: a sum over a +1 sequence byte also counts up by one
    c = _infer_command(name, [(Action(name, 0, 0), t) for t in qs], n, [], {}, lookups=False)
    for f in c.fields:
        if f.kind == "unknown":
            if counters and f.offset in counters:
                f.kind, f.step = "counter", counters[f.offset][0]
            elif len(qs) >= 4:
                steps = {(b.data[f.offset] - a.data[f.offset]) & 0xFF for a, b in zip(qs, qs[1:])}
                if len(steps) == 1 and 0 not in steps:
                    f.kind, f.step = "counter", steps.pop()
    for f in c.fields:
        f.observed, f.frames = [], f.frames[:20]
    c.frames, c.samples, c.notes = c.frames[:20], c.samples[:5], []
    return c


def analyze_responses(transfers: list[Transfer], commands: list[Command], background: list[dict],
                      seen: list[dict] = ()) -> list[Response]:
    """Find and decode the replies to inferred commands, background polls and control reads.
    seen: 'seen <name> <value>' observations (actions.observations) that can name readings."""
    by_frame = {t.frame: t for t in transfers}
    groups: dict[str, list[Transfer]] = {}
    meta: dict[str, tuple] = {}
    for c in commands:
        for j, step in enumerate([c, *c.steps]):
            qs = [by_frame[fr] for _, _, fr in step.samples if fr in by_frame]
            if qs:
                key = f"{c.name}\x00{j}"
                groups[key] = qs
                driven = {i for f in step.fields if f.kind in ("value", "bitfield", "lookup")
                          for i in range(f.offset, f.offset + f.width)}
                meta[key] = (c.name, "command", {fr: lb for lb, _, fr in step.samples}, j, driven)
    ids = {id(t): t for t in transfers}
    for i, b in enumerate(background, 1):
        qs = [ids[x] for x in b["ids"] if x in ids]
        if qs:
            groups[f"poll {i}"] = qs
            meta[f"poll {i}"] = (f"poll {i}", "background", {}, 0, set())
    reads = defaultdict(list)
    for t in transfers:
        if is_control_read(t):
            reads[t.setup].append(t)
    for setup, qs in reads.items():
        kind = {1: "Input", 2: "Output", 3: "Feature"}.get(setup[3], f"type {setup[3]}")
        name = f"GET_REPORT {kind} 0x{setup[2]:02x}" if setup[0] & 0x60 == 0x20 and setup[1] == 0x01 \
            else f"control read {setup[:4].hex()}"
        groups[name] = qs
        meta[name] = (name, "control read", {}, 0, set())

    reports = find_reports(transfers)
    taken = {id(t) for ts in reports for t in ts}
    shared_counters = _find_counters([(k, t) for k, qs in groups.items() for t in qs if t.is_out and t.data])
    avail = [t for t in transfers if id(t) not in taken]
    paired = pair(groups, avail)
    paired_in = {id(r) for _, pairs, _ in paired.values() for _, r in pairs if r is not None}
    extra_in = defaultdict(list)
    for t in avail:
        if t.is_in and t.data and t.xfer_type != 2 and id(t) not in paired_in:
            extra_in[(t.endpoint, t.xfer_type)].append(t.frame)
    for fs in extra_in.values():
        fs.sort()
    out, used = [], {}
    for key in groups:
        if key not in paired:
            continue
        name, source, labels, j, driven = meta[key]
        if name in used:
            continue  # one reply per command: the first packet of the transaction that gets one
        used[name] = key
        shape, pairs, lat = paired[key]
        r = decode(name, source, pairs, shape, lat, labels, j, driven, seen)
        fs = extra_in.get((shape[0], shape[1]), [])
        if fs and any(bisect_right(fs, q.frame) < bisect_right(fs, rep.frame) for q, rep in pairs if rep is not None):
            r.skip_other = True
            r.notes.append("unrelated IN packets arrived on this endpoint before some replies; "
                           "the driver skips them until a matching reply arrives")
        if source == "background":
            r.request = query_command(name, groups[key], shared_counters.get(groups[key][0].key(), {}))
        out.append(r)
    # a poll that gets no IN transfer of its own, but is followed every time by the same control read
    # (the app writes a feature report, then reads it back): the read fetches the poll's reply. Before,
    # the read was decoded on its own and the driver read the report without sending the poll first
    for r in out:
        if r.source != "control read":
            continue
        for i in range(1, len(background) + 1):
            key = f"poll {i}"
            if key not in groups or key in paired or key in used:
                continue
            ps = groups[key]
            n = read_back(ps, groups[r.query])
            if n >= 0.9 * len(ps):
                r.notes.append(f"the reply is read back with `{r.query}` (setup {r.query_setup.hex(' ')}) after "
                               "the poll: every such read in the capture follows a copy of the poll")
                r.query, r.source, r.reply_setup = key, "background", r.query_setup
                r.query_endpoint, r.query_xfer_type, r.query_setup = ps[0].endpoint, ps[0].xfer_type, ps[0].setup
                r.query_payload = _pattern([q.data for q in ps])
                r.answered, r.queries = n, len(ps)
                r.request = query_command(key, ps)
                used[key] = key
                break
    qconsts = {}
    for name, key in used.items():
        qs = groups[key]
        if qs[0].data:
            n = min(len(t.data) for t in qs)
            qconsts[name] = {k: qs[0].data[k] for k in range(n) if len({t.data[k] for t in qs}) == 1}
    link_command_ids(out, qconsts)
    for i, ts in enumerate(reports, 1):
        # no query: each report stands in for its own (empty) query, so nothing is read as an echo
        pairs = [(Transfer(t.frame, t.ts, t.bus, t.device, t.endpoint, t.xfer_type, None, b""), t) for t in ts]
        shape = (ts[0].endpoint, ts[0].xfer_type, len(ts[0].data))
        r = decode(f"status report {i}", "report", pairs, shape, 0.0, seen=seen)
        r.period_ms = round(1000 * median(b.ts - a.ts for a, b in zip(ts, ts[1:])), 1)
        r.notes = [n for n in r.notes if not n.startswith("fewer than 3")]
        out.append(r)
    return out
