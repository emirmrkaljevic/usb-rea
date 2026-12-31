"""Action markers: which transfers belong to which user action."""
from __future__ import annotations
import json
import time
from pathlib import Path

from .model import Action, Transfer, is_observation, split_observation


def load_markers(path: str | Path) -> list[dict]:
    """Markers file: JSON list of {label, start, end?} (epoch seconds).

    Missing `end` means "until the next action marker starts" (or +infinity). Observation markers
    ('seen rpm 1180': what the vendor app displayed at that moment) are points in time: end = start.
    """
    marks = _check_markers(path, Path(path).read_text(encoding="utf-8"))
    marks.sort(key=lambda m: m["start"])
    acts = [m for m in marks if not is_observation(m["label"])]
    for i, m in enumerate(acts):
        if m.get("end") is None:
            m["end"] = acts[i + 1]["start"] if i + 1 < len(acts) else float("inf")
    for m in marks:
        if m.get("end") is None:
            m["end"] = m["start"]
    return marks


def _check_markers(path, text: str) -> list[dict]:
    """Parse a markers file and say what is wrong with it instead of failing deep inside the analysis."""
    try:
        marks = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise ValueError(f"{path}: not valid JSON ({str(e)[:80]})") from None
    if not isinstance(marks, list):
        raise ValueError(f"{path}: expected a JSON list of markers, "
                         'e.g. [{"label": "fan 50", "start": 1700000000.5}]')
    for i, m in enumerate(marks):
        if not isinstance(m, dict):
            raise ValueError(f"{path}: marker {i + 1} is not an object with label and start")
        if not isinstance(m.get("label"), str) or not m["label"].strip():
            raise ValueError(f"{path}: marker {i + 1} needs a text label")
        for k in ("start", "end"):
            v = m.get(k)
            if (k == "start" or v is not None) and (isinstance(v, bool) or not isinstance(v, (int, float))):
                raise ValueError(f"{path}: marker {i + 1} ({m['label'][:40]}): {k} must be a number "
                                 "(seconds since the epoch)")
    return marks


def append_marker(path: str | Path, label: str, ts: float | None = None) -> dict:
    p = Path(path)
    marks = _check_markers(p, p.read_text(encoding="utf-8")) if p.exists() else []
    now = time.time() if ts is None else ts
    if is_observation(label):  # a reading of the screen does not end the action in progress
        m = {"label": label, "start": now, "end": now}
    else:
        for old in marks:
            if old.get("end") is None:
                old["end"] = now
        m = {"label": label, "start": now, "end": None}
    marks.append(m)
    p.write_text(json.dumps(marks, indent=1), encoding="utf-8")
    return m


def observations(marks: list[dict], t0: float = 0.0) -> list[dict]:
    """One entry per name/value pair of each 'seen ...' marker; time is seconds after t0."""
    return [{"label": m["label"], "ts": m["start"], "time": round(m["start"] - t0, 3), "name": n, "value": v}
            for m in marks for n, v in split_observation(m["label"])]


def assign(transfers: list[Transfer], marks: list[dict]) -> list[Action]:
    acts = [Action(m["label"], m["start"], m["end"]) for m in marks if not is_observation(m["label"])]
    for t in transfers:
        for a in acts:
            if a.start <= t.ts <= a.end:
                a.transfers.append(t)
                break
    return acts


def commands_of(action: Action) -> list[Transfer]:
    """Host->device messages that carry data, or zero-length vendor control OUT requests."""
    return [t for t in action.transfers if t.is_host_message]


def _rhythm(ts: list[Transfer]) -> float | None:
    """Median period if `ts` is sent at a steady rhythm, else None."""
    iv = sorted(b.ts - a.ts for a, b in zip(ts, ts[1:]))
    period = iv[len(iv) // 2]
    if period <= 0:
        return None
    # steady rhythm: most intervals within 35% of the median (a missed or late poll is fine)
    if sum(abs(x - period) <= 0.35 * period for x in iv) < 0.6 * len(iv):
        return None
    return period


def _periodic(ts: list[Transfer], outs: list[Transfer], cycle: set | None = None) -> float | None:
    """Median period if `ts` is sent at a steady rhythm and mostly on its own, else None.
    `cycle` holds the ids of other polls sent at the same rhythm: an app that asks several
    questions in a row each cycle (connected?, charging?, battery level) sends them close together,
    and those do not count as company. A chain of same-rhythm packets attached to a non-periodic
    write (enter -> write -> commit -> leave) shares a burst with that write and is not alone."""
    period = _rhythm(ts)
    if period is None:
        return None
    window = 0.1 * period
    mine = {id(t) for t in ts} | (cycle or set())
    # partition outs into bursts separated by > window; a copy is alone iff its burst has no outsiders
    burst_has_other: dict[int, bool] = {}
    start = 0
    for i in range(len(outs)):
        if i + 1 == len(outs) or outs[i + 1].ts - outs[i].ts > window:
            dirty = any(id(outs[k]) not in mine for k in range(start, i + 1))
            for k in range(start, i + 1):
                burst_has_other[id(outs[k])] = dirty
            start = i + 1
    alone = sum(not burst_has_other.get(id(t), False) for t in ts)
    return period if alone >= 0.5 * len(ts) else None


def _counter_candidates(outs: list[Transfer], skip: set, min_count: int) -> list[tuple]:
    """Groups of same-shape messages that differ only in a +1 sequence byte (and maybe one checksum
    byte that changes with it, at the end or inside a zero-padded report). Also handles a +1
    transaction counter shared across commands and multiple polls on the same channel.
    Returns (key, template, masked positions, transfers)."""
    shapes: dict[tuple, list[Transfer]] = {}
    for t in outs:
        if id(t) not in skip and len(t.data) <= 64:
            shapes.setdefault((t.key(), len(t.data)), []).append(t)
    cands = []
    for (key, n), ts in shapes.items():
        if len(ts) < min_count:
            continue
        varying = [i for i in range(n) if len({t.data[i] for t in ts}) > 1]
        for j in varying:
            all_steps = [(b.data[j] - a.data[j]) % 256 for a, b in zip(ts, ts[1:])]
            shared = len(all_steps) >= 3 and sum(x == 1 for x in all_steps) >= 0.8 * len(all_steps)
            masks = [{j}] + [{j, k} for k in varying if k != j]
            for mask in masks:
                groups: dict[bytes, list[Transfer]] = {}
                for t in ts:
                    groups.setdefault(bytes(0 if i in mask else b for i, b in enumerate(t.data)), []).append(t)
                for tpl, g in groups.items():
                    if len(g) < min_count:
                        continue
                    if len(mask) == 2 and any(len({t.data[i] for t in g}) < 2 for i in mask):
                        continue
                    steps = [(b.data[j] - a.data[j]) % 256 for a, b in zip(g, g[1:])]
                    own = sum(x == 1 for x in steps) >= 0.8 * len(steps)
                    via_shared = shared and sum(1 <= x <= 16 for x in steps) >= 0.8 * len(steps)
                    if own or via_shared:
                        cands.append((key, tpl, tuple(sorted(mask)), g))
    # prefer the biggest groups, then the fewest masked bytes
    cands.sort(key=lambda c: (-len(c[3]), len(c[2])))
    return cands


def _command_value(ts: list[Transfer], outs: list[Transfer], acts: list[Action]) -> bool:
    """The copies are one value of a command, not a poll: each sits in its own labelled action, all
    of one name, and another action of that name sends the same kind of message with other bytes. A
    level the device caps (sidetone 100 to 128 all send 100) repeats one message in several actions,
    and the clicks can happen to fall at a steady pace."""
    mine = []
    for t in ts:
        a = next((a for a in acts if a.start <= t.ts <= a.end), None)
        if a is None or a.value is None or any(a is b for b in mine):
            return False
        mine.append(a)
    if len({a.name for a in mine}) != 1:
        return False
    data, key = ts[0].data, ts[0].key()
    rest = [a for a in acts if a.name == mine[0].name and not any(a is b for b in mine)]
    return any(a.start <= t.ts <= a.end and t.key() == key and len(t.data) == len(data) and t.data != data
               for a in rest for t in outs)


def _command_step(ts: list[Transfer], outs: list[Transfer], acts: list[Action]) -> bool:
    """The copies are one fixed step of a command that sends several messages, not a poll: every
    action of one name has exactly one copy, at the same place among the messages it sends, and
    sends other messages too; no copy falls outside those actions. An app that sends a fixed
    message before each lighting change looks like a lone poll when the clicks fall at a steady
    pace and it waits a while before the next message."""
    mine = []
    for t in ts:
        a = next((a for a in acts if a.start <= t.ts <= a.end), None)
        if a is None or any(a is b for b in mine):
            return False
        mine.append(a)
    if len({a.name for a in mine}) != 1:
        # a commit, apply or mode packet shared by several commands (X-39 PRO: commit and leave
        # around every write): keep it when every action sends it once, at the same step, and the
        # packet before it is the same every time
        if len(mine) != len(acts):
            return False
        # trailing step (commit / leave) at the same position from the end, or leading step
        # (enter / unlock) at the same position from the start, tightly coupled to its neighbour
        trail_places, trail_gaps = set(), []
        lead_places, lead_gaps = set(), []
        for a, t in zip(mine, ts):
            sent = [o for o in outs if a.start <= o.ts <= a.end]
            if len(sent) < 2:
                return False
            i = next(i for i, o in enumerate(sent) if o is t)
            if i > 0:
                trail_places.add(len(sent) - i)
                trail_gaps.append(t.ts - sent[i - 1].ts)
            if i + 1 < len(sent):
                lead_places.add(i)
                lead_gaps.append(sent[i + 1].ts - t.ts)
        trailing = (len(trail_gaps) == len(mine) and len(trail_places) == 1
                    and max(trail_gaps) <= 0.25 and max(trail_gaps) - min(trail_gaps) <= 0.05)
        leading = (len(lead_gaps) == len(mine) and len(lead_places) == 1
                   and max(lead_gaps) <= 0.25 and max(lead_gaps) - min(lead_gaps) <= 0.05)
        return trailing or leading
    if len(mine) != sum(a.name == mine[0].name for a in acts):
        return False
    places = set()
    for a, t in zip(mine, ts):
        sent = [o for o in outs if a.start <= o.ts <= a.end]
        if len(sent) < 2:
            return False
        places.add(next(i for i, o in enumerate(sent) if o is t))
    return len(places) == 1


def _repeated_burst(ts: list[Transfer], acts: list[Action], mask) -> bool:
    """The copies are a fixed run of messages one command sends every time, not a counter poll: two
    or more actions of one name each hold the same run of two or more values of the varying byte, in
    the same order (Gigabyte RGB Fusion 2.0 reset: cc 20 00, cc 21 00, ... cc 27 00 for its eight LED
    channels). A poll's counter keeps counting up from one action to the next, so its runs differ."""
    runs: dict[str, list[tuple[int, ...]]] = {}
    for a in acts:
        run = tuple(t.data[i] for t in ts if a.start <= t.ts <= a.end for i in sorted(mask)[:1])
        if len(run) >= 2:
            runs.setdefault(a.name, []).append(run)
    return any(len(v) >= 2 and len(set(v)) < len(v) for v in runs.values())


def find_background(transfers: list[Transfer], min_count: int = 4, marks: list[dict] | None = None) -> list[dict]:
    """Host->device messages the vendor app sends on its own (status polls, keep-alives).

    A payload counts as background when the identical message (same channel, same bytes) is sent
    at least `min_count` times, at a steady rhythm, and mostly on its own: at least half of the
    copies have no other host->device message close by. That keeps a constant "apply" packet,
    which always follows a real command, out of this list.
    Polls that carry a sequence number are found too: same-shape messages that differ only in a
    byte counting up by one (plus, optionally, a trailing checksum byte). Because a user could step
    a value by one at a steady pace, these need at least 2 * min_count (and 8) copies.
    With `marks`, a message repeated in several actions of one command whose other actions send it
    with other bytes is that command (a capped level), not background, and so is a message sent
    once, at the same step, in every action of one name that sends several messages.
    Returns one dict per payload: key, data, mask (positions that vary), count, period (s), frames.
    """
    outs = sorted((t for t in transfers if t.is_out and t.data), key=lambda t: t.ts)
    acts = [Action(m["label"], m["start"], m["end"]) for m in marks or () if not is_observation(m["label"])]
    groups: dict[tuple, list[Transfer]] = {}
    for t in outs:
        groups.setdefault((t.key(), t.data), []).append(t)
    rhythms = {g: _rhythm(ts) for g, ts in groups.items() if len(ts) >= min_count}
    out_groups = ({g: [t for t in ts if not any(a.start <= t.ts <= a.end for a in acts)]
                   for g, ts in groups.items()} if acts else {})
    out_rhythms = {g: _rhythm(ots) for g, ots in out_groups.items()
                   if len(ots) >= min_count and len(ots) < len(groups[g])}

    def cycle(g, period):
        # copies of other steady messages at the same rhythm (within 10%): one poll cycle
        ids = {id(t) for h, p in rhythms.items() if h != g and p and abs(p - period) <= 0.1 * period
               for t in groups[h]}
        ids |= {id(t) for h, p in out_rhythms.items() if h != g and p and abs(p - period) <= 0.1 * period
                for t in out_groups[h]}
        return ids

    found, claimed = [], set()
    for (key, data), ts in groups.items():
        if len(ts) < min_count:
            continue
        use, period = ts, rhythms[(key, data)]
        period = period and _periodic(ts, outs, cycle((key, data), period))
        if period is None or (acts and (_command_value(ts, outs, acts) or _command_step(ts, outs, acts))):
            # A status poll reused inside a read-modify-write command has extra in-action copies
            # that disturb its overall rhythm; check its outside-action copies alone.
            p_out = out_rhythms.get((key, data))
            ots = out_groups.get((key, data), ())
            period = p_out and _periodic(ots, outs, cycle((key, data), p_out))
            if period is None:
                continue
            use = ots
        claimed |= {id(t) for t in use}
        found.append({"key": key, "data": data, "mask": [], "count": len(use), "period": round(period, 3),
                      "frames": [t.frame for t in use], "ids": {id(t) for t in use}})
    ccands = []
    seen_ids = set(claimed)
    for key, tpl, mask, ts in _counter_candidates(outs, claimed, max(2 * min_count, 8)):
        if any(id(t) in seen_ids for t in ts):
            continue
        p = _rhythm(ts)
        if p is None:
            continue
        seen_ids |= {id(t) for t in ts}
        ccands.append((key, tpl, mask, ts, p))
    for key, tpl, mask, ts, p in ccands:
        if any(id(t) in claimed for t in ts):
            continue
        cyc = {id(t) for h, rp in rhythms.items() if rp and abs(rp - p) <= 0.1 * p for t in groups[h]}
        cyc |= {id(t) for h, rp in out_rhythms.items() if rp and abs(rp - p) <= 0.1 * p for t in out_groups[h]}
        cyc |= {id(t) for _, _, _, ots, op in ccands if ots is not ts and abs(op - p) <= 0.1 * p for t in ots}
        period = _periodic(ts, outs, cyc)
        if period is None or (acts and (_command_step(ts, outs, acts) or _repeated_burst(ts, acts, mask))):
            continue
        claimed |= {id(t) for t in ts}
        found.append({"key": key, "data": tpl, "mask": list(mask), "count": len(ts),
                      "period": round(period, 3), "frames": [t.frame for t in ts],
                      "ids": {id(t) for t in ts}})
    return found


def drop_background(transfers: list[Transfer], background: list[dict]) -> list[Transfer]:
    ids = set().union(*(b["ids"] for b in background)) if background else set()
    return [t for t in transfers if id(t) not in ids]


def pattern(data: bytes, mask) -> str:
    """Hex payload with the varying (sequence/checksum) bytes shown as ??."""
    return " ".join("??" if i in mask else f"{b:02x}" for i, b in enumerate(data))


def segment_by_gaps(transfers: list[Transfer], labels: list[str]) -> list[dict]:
    """Build markers without timestamps: split host->device traffic at the largest pauses.

    For captures made in Wireshark/USBPcap where you simply clicked the actions in order with a
    short pause between them. Returns markers usable by `assign`.
    """
    outs = sorted((t for t in transfers if t.is_out and t.data), key=lambda t: t.ts)
    n = len(labels)
    if n == 0 or len(outs) < n:
        raise ValueError(f"{len(labels)} labels but only {len(outs)} host->device messages in the capture")
    gaps = sorted(range(1, len(outs)), key=lambda i: outs[i].ts - outs[i - 1].ts, reverse=True)[:n - 1]
    cuts = [0] + sorted(gaps) + [len(outs)]
    marks = []
    for label, a, b in zip(labels, cuts, cuts[1:]):
        marks.append({"label": label, "start": outs[a].ts - 1e-6, "end": outs[b - 1].ts + 1e-6})
    return marks


def read_labels(spec: str) -> list[str]:
    """Labels from a file (one per line) or a ';'-separated string."""
    p = Path(spec)
    if p.is_file():
        return [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    return [s.strip() for s in spec.split(";") if s.strip()]
