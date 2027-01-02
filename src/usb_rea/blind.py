"""Blind analysis of a capture that has no action markers and no labels.

Without labels usb-rea cannot know what the user clicked, so nothing here is named after a
setting. The host->device messages are grouped by channel and by their first bytes, and each
group is described structurally: constant bytes, bytes that vary, candidate rolling counters,
candidate checksums, and repeated periodic polls. Everything is a hypothesis to check in
Wireshark at the listed frame numbers.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from .actions import find_background, pattern
from .checksums import CHECKSUMS, compute, covered
from .model import Transfer
from .pcap import read_transfers
from .report import _md_code

PREFIX = 2          # messages on one channel that share this many first bytes form a group
MAX_GROUPS = 40


def _std_descriptor_ids(ts: list[Transfer]) -> set[int]:
    """Transfer ids of standard USB GET_DESCRIPTOR IN completions (enumeration noise)."""
    pending: dict[int, bool] = {}
    out: set[int] = set()
    for t in ts:
        if t.xfer_type != 2 or not t.is_in:
            continue
        if t.setup:
            pending[t.device] = (t.setup[0] & 0x60) == 0 and t.setup[1] == 6
        elif t.data and pending.pop(t.device, False):
            out.add(id(t))
    return out


def _channel(t: Transfer) -> tuple:
    return (t.endpoint, t.xfer_type, t.setup[:4] if t.setup else None)


def _chan_text(key: tuple) -> str:
    ep, xt, setup = key
    kinds = {0: "isochronous", 1: "interrupt", 2: "control", 3: "bulk"}
    s = f"{kinds.get(xt, xt)} EP 0x{ep:02x}"
    return s + (f", setup `{setup.hex()}`" if setup else "")


def _counters(ts: list[Transfer]) -> list[dict]:
    """Bytes that change by the same nonzero step on most consecutive messages of the group."""
    out = []
    if len(ts) < 4:
        return out
    for off in range(min(len(t.data) for t in ts)):
        col = [t.data[off] for t in ts]
        step, count = Counter((b - a) & 0xFF for a, b in zip(col, col[1:])).most_common(1)[0]
        if step != 0 and count >= 0.8 * (len(col) - 1) and len(set(col)) >= 3:
            out.append({"offset": off, "step": step if step < 128 else step - 256})
    return out


def _checksums(datas: list[bytes], skip: set[int]) -> list[dict]:
    """Bytes that equal a known checksum of a span of the same message, with >= 3 distinct values."""
    distinct = list(dict.fromkeys(datas))
    if len(distinct) < 3:
        return []
    length = min(len(d) for d in distinct)
    cols = [{d[i] for d in distinct} for i in range(length)]

    def span_ok(a, b):
        return b - a >= 2 and any(len(cols[i]) > 1 for i in range(a, b))

    out = []
    for off in range(length):
        if off in skip or len(cols[off]) < 3:
            continue
        found = None
        for algo, (w, _) in CHECKSUMS.items():
            if found or off + w > length:
                break
            stored = {d[off:off + w] for d in distinct}
            if len(stored) < 3:
                continue
            starts = (0, 1, 2, 3) if w == 2 else (0, 1, 2)
            for end in (("le", "be") if w == 2 else ("le",)):
                for a, b in [(s, off) for s in starts] + [(off + w, length)]:
                    if not span_ok(a, b):
                        continue
                    if all(compute(algo, covered(d, (a, b), off, w)) ==
                           int.from_bytes(d[off:off + w], "little" if end == "le" else "big") for d in distinct):
                        found = {"offset": off, "width": w, "algo": algo, "covers": [a, b]}
                        if w == 2:
                            found["endian"] = end
                        break
                if found:
                    break
        if found:
            out.append(found)
            skip |= set(range(off, off + found["width"]))
    return out


def _group_messages(msgs: list[Transfer], poll_ids: set[int] | frozenset[int] = frozenset()) -> list[dict]:
    groups: dict[tuple, list[Transfer]] = defaultdict(list)
    for t in msgs:
        groups[(_channel(t), t.data[:PREFIX])].append(t)

    result = []
    for (chan, prefix), g in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[1][0].frame)):
        lengths = Counter(len(t.data) for t in g)
        n = lengths.most_common(1)[0][0]
        same_len = [t for t in g if len(t.data) == n]
        const, varying = {}, []
        for off in range(n):
            vals = {t.data[off] for t in same_len}
            if len(vals) == 1:
                const[off] = same_len[0].data[off]
            else:
                varying.append(off)
        counters = [c for c in _counters(same_len) if c["offset"] in varying]
        cks = _checksums([t.data for t in same_len], {c["offset"] for c in counters}) if n else []
        result.append({
            "channel": _chan_text(chan),
            "prefix": prefix.hex(" "),
            "count": len(g),
            "lengths": dict(sorted(lengths.items())),
            "distinct": len({t.data for t in g}),
            "constant": {str(o): v for o, v in const.items()},
            "varying": varying,
            "counters": counters,
            "checksums": cks,
            "periodic_poll_copies": sum(id(t) in poll_ids for t in g),
            "frames": [t.frame for t in g[:5]],
            "examples": [d.hex(" ") for d in list(dict.fromkeys(t.data for t in g))[:3]],
        })
    return result


def blind(capture: str, device: int | None = None) -> dict:
    capture_warnings: list[str] = []
    ts = read_transfers(capture, warnings=capture_warnings)
    desc_ids = _std_descriptor_ids(ts)
    from .devices import select_for_analysis
    ts, chosen, note = select_for_analysis(capture, ts, device)
    device = chosen.address if chosen else None
    vid, pid = (chosen.vid, chosen.pid) if chosen else (None, None)
    if vid == 0 and pid == 0:
        vid = pid = None
    outs = sorted((t for t in ts if t.is_out and (t.data or t.is_vendor_control_out)), key=lambda t: t.ts)
    ins_all = [t for t in ts if t.is_in and t.data]
    ins = sorted((t for t in ins_all if id(t) not in desc_ids), key=lambda t: t.ts)
    polls = find_background(ts)
    poll_ids = set().union(*(b["ids"] for b in polls)) if polls else set()

    out_groups = _group_messages(outs, poll_ids)
    in_groups = _group_messages(ins)
    return {
        "mode": "blind",
        "note": "No action markers or labels were given, so this is a structural overview only. "
                "Groups, counters and checksums are hypotheses; nothing is named after a setting.",
        "vid": vid,
        "selection_note": note,
        **({"capture_warning": capture_warnings[0]} if capture_warnings else {}),
        "bus": chosen.bus if chosen else None,
        "address": chosen.address if chosen else None,
        "pid": pid,
        "device": device,
        "host_to_device_messages": len(outs),
        "device_to_host_messages": len(ins_all),
        "groups": out_groups[:MAX_GROUPS],
        "groups_total": len(out_groups),
        "device_groups": in_groups[:MAX_GROUPS],
        "device_groups_total": len(in_groups),
        "periodic_polls": [{"channel": _chan_text((b["key"][1], b["key"][2],
                                                    bytes.fromhex(b["key"][3]) if b["key"][3] else None)),
                            "payload": pattern(b["data"], b["mask"]), "count": b["count"],
                            "period": b["period"], "frames": b["frames"][:5]} for b in polls],
    }


def _ranges(offs: list[int]) -> str:
    parts, start, prev = [], None, None
    for o in list(offs) + [None]:
        if o is not None and start is None:
            start = prev = o
        elif o is not None and o == prev + 1:
            prev = o
        else:
            if start is not None:
                parts.append(str(start) if start == prev else f"{start}-{prev}")
            start = prev = o
    return ", ".join(parts)


def _constant_text(const: dict) -> str:
    """Runs of one value are written as a range, e.g. 0=0x08, 2-1023=0x00."""
    items = sorted((int(o), v) for o, v in const.items())
    parts, i = [], 0
    while i < len(items):
        j = i
        while j + 1 < len(items) and items[j + 1][0] == items[j][0] + 1 and items[j + 1][1] == items[i][1]:
            j += 1
        where = str(items[i][0]) if i == j else f"{items[i][0]}-{items[j][0]}"
        parts.append(f"{where}=0x{items[i][1]:02x}")
        i = j + 1
    if len(parts) > 12:
        rest = len(parts) - 12
        parts = parts[:12] + [f"... ({rest} more ranges)"]
    return ", ".join(parts)


def _short(hexs: str, limit: int = 32) -> str:
    parts = hexs.split(" ")
    if len(parts) <= limit:
        return hexs
    zeros = 0
    while zeros < len(parts) and parts[-1 - zeros] == "00":
        zeros += 1
    if len(parts) - zeros <= limit:
        return " ".join(parts[:len(parts) - zeros]) + f" (then {zeros} zero bytes)"
    return " ".join(parts[:limit]) + f" ... ({len(parts)} bytes)"


def render_blind(d: dict, capture: str = "") -> str:
    lines = ["# usb-rea blind analysis (no labels)", ""]
    if capture:
        lines += [f"Capture: `{_md_code(capture)}`", ""]
    from .devices import device_text
    dev = device_text(d["vid"], d["pid"], d.get("bus"), d.get("address"))
    lines += [f"Device: `{dev}`", ""]
    if d.get("capture_warning"):
        lines += [f"Warning: {d['capture_warning']}", ""]
    if d.get("selection_note"):
        lines += [d["selection_note"], ""]
    lines += [ f"> {d['note']}", "",
              f"Host-to-device messages: {d['host_to_device_messages']}; "
              f"device-to-host messages with data: {d['device_to_host_messages']}.", "",
              "Frame numbers match Wireshark's `frame.number`.", "",
              "## Message groups", "",
              "Grouped by channel and first bytes. To name these groups, capture again with markers "
              "(`usb-rea mark`) or pass `--labels`.", ""]
    def _add_groups(groups: list[dict], total: int) -> None:
        for i, g in enumerate(groups, 1):
            lens = ", ".join(f"{k} bytes x{v}" for k, v in g["lengths"].items())
            lines.extend([f"### Group {i}: prefix `{g['prefix'] or '(no data)'}` on {g['channel']}", "",
                          f"- Messages: {g['count']} ({g['distinct']} distinct); length: {lens}",
                          f"- First frames: {', '.join(map(str, g['frames']))}"])
            if g["constant"]:
                lines.append("- Constant bytes: " + _constant_text(g["constant"]))
            if g["varying"]:
                lines.append(f"- Varying bytes: {_ranges(g['varying'])}")
            for c in g["counters"]:
                lines.append(f"- Candidate rolling counter: byte {c['offset']} changes by {c['step']:+d} "
                             "on most consecutive messages")
            for c in g["checksums"]:
                at = f"byte {c['offset']}" if c["width"] == 1 else \
                    f"bytes {c['offset']}-{c['offset'] + 1} ({c['endian']})"
                lines.append(f"- Candidate checksum: {at} = {c['algo']} over bytes "
                             f"{c['covers'][0]}-{c['covers'][1] - 1}")
            if g["periodic_poll_copies"]:
                lines.append(f"- {g['periodic_poll_copies']} of these are part of a repeated periodic poll")
            for ex in g["examples"]:
                lines.append(f"- Example: `{_short(ex)}`")
            lines.append("")
        if total > len(groups):
            lines.extend([f"{total - len(groups)} smaller groups not shown.", ""])

    _add_groups(d["groups"], d["groups_total"])
    if d.get("device_groups"):
        lines += ["## Device-to-host message groups", "",
                  "Replies and unsolicited status reports grouped by channel and first bytes.", ""]
        _add_groups(d["device_groups"], d.get("device_groups_total", len(d["device_groups"])))
    if d["periodic_polls"]:
        lines += ["## Repeated periodic polls", "",
                  "| Channel | Payload | Count | Every | First frames |", "|---|---|---|---|---|"]
        for p in d["periodic_polls"]:
            lines.append(f"| {p['channel']} | `{p['payload']}` | {p['count']} | {p['period']} s | "
                         f"{', '.join(map(str, p['frames']))} |")
        lines.append("")
    return "\n".join(lines) + "\n"
