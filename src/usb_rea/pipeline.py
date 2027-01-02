"""One-call analysis used by both the CLI and the MCP server."""
from __future__ import annotations
import hashlib
from pathlib import Path

from .actions import assign, drop_background, find_background, load_markers, observations, pattern
from .infer import infer, Protocol
from .model import is_observation
from .pcap import read_transfers


def default_markers(capture: str | Path) -> Path:
    return Path(str(capture) + ".actions.json")


def analyze(capture: str | Path, markers: str | Path | None = None, device: int | str | None = None,
            labels: list[str] | None = None) -> Protocol:
    capture_warnings: list[str] = []
    ts = read_transfers(capture, warnings=capture_warnings)
    t0 = min((t.ts for t in ts), default=0.0)
    from .devices import select_for_analysis
    ts, chosen, note = select_for_analysis(capture, ts, device, markers, labels)
    selection_note = note
    device = chosen.address if chosen else None
    vid, pid = (chosen.vid, chosen.pid) if chosen else (None, None)
    if vid == 0 and pid == 0:
        vid = pid = None
    original_transfers = list(ts)
    from .streams import drop_streams, find_streams
    # pictures or video sent to a screen: thousands of image chunks that would drown the commands,
    # so the stream's packets and its per-frame acks are set aside first
    streams = [
        st for st in find_streams(ts)
        if not (st.get("raw") and not st.get("header_packet") and not st.get("header_len")
                and not st.get("ack") and (st.get("fps") is None or st["fps"] < 0.05))
    ]
    ts = drop_streams(ts, streams)
    from .streams import find_bulk_in_data, find_firmware_uploads, infer_data_stream, drop_ids
    _mk = None
    if not labels:
        try:
            _p = markers or default_markers(capture)
            _mk = load_markers(_p) if _p and Path(_p).is_file() else None
        except (OSError, ValueError):
            _mk = None
    bulk_data = find_bulk_in_data(ts, _mk)
    ts = drop_ids(ts, bulk_data)
    firmware = find_firmware_uploads(ts, _mk)
    ts = drop_ids(ts, firmware)
    # status polls / keep-alives would otherwise split --labels captures at the wrong place
    # and land in random actions, so they are set aside before anything else
    marks = None if labels else load_markers(markers or default_markers(capture))
    background = find_background(ts, marks=marks)
    everything = ts
    ts = drop_background(ts, background)
    if labels:
        from .actions import segment_by_gaps
        # 'seen ...' labels carry no timestamp here, so there is nothing to pair them with
        marks = segment_by_gaps(ts, [lb for lb in labels if not is_observation(lb)])
    seen = observations(marks, t0)
    from .handshake import find_reopens, reopen_ids
    # the app may send its whole handshake again mid-capture (device woke up, app reconnected):
    # that block is session setup, so it stays out of the actions
    reopens = find_reopens(everything, background, marks)
    if reopens:
        drop = reopen_ids(reopens, everything)
        ts = [t for t in ts if id(t) not in drop]
    acts = assign(ts, marks)
    by_id = {id(t): t for t in everything}
    bg_msgs = [(f"poll {i}", by_id[x]) for i, b in enumerate(background, 1) for x in b["ids"] if x in by_id]
    proto = infer(acts, vid, pid, extra_msgs=bg_msgs)
    from .states import find_reported, find_states, find_switches
    # a mode command, the action's own packets and the mode command again in one action: the switch is
    # part of that action, not a transaction of its own
    proto.switches = find_switches(acts, proto.commands)
    # commands the app only sent after a mode command chose one value (a state precondition)
    proto.states = find_states(acts, proto.commands)
    proto.hid = hid_summary(ts, proto)
    proto.streams = [{k: v for k, v in st.items() if k != "ids"} for st in streams]
    proto.bulk_data = [{k: v for k, v in b.items() if k != "ids"} for b in bulk_data]
    proto.firmware = [{k: v for k, v in f.items() if k not in ("ids", "data")} for f in firmware]
    proto._firmware_bytes = firmware[0]["data"] if firmware and firmware[0].get("data") else None
    proto.data_stream = infer_data_stream(proto, bulk_data, acts, everything)
    if proto.data_stream:
        from .gt6801 import build_timelines
        timelines = build_timelines(proto, original_transfers, acts, background)
        if timelines:
            proto.data_stream["gt6801_timelines"] = timelines
            name = proto.data_stream["command"]
            from .scaffold import _ident
            proto.data_stream["gt6801_spec"] = _ident(name).upper()
    proto.background = [{"endpoint": b["key"][1], "xfer_type": b["key"][2],
                         "setup": b["key"][3] or None, "payload": pattern(b["data"], b["mask"]),
                         "count": b["count"], "period": b["period"], "frames": b["frames"][:5]}
                        for b in background]
    from .responses import analyze_responses
    proto.responses = analyze_responses(everything, proto.commands, background, seen)
    # commands the app only sent while a status reply showed one mode or flag value
    proto.states += find_reported(acts, proto.commands, proto.responses, everything)
    from .handshake import find_handshake
    # messages sent once before the first action; a reused session token also adds a note to the command
    proto.handshake = find_handshake(everything, background, marks, proto.commands, t0, reopens)
    proto.observations = [{k: o[k] for k in ("label", "time", "name", "value")} | {"matched": _matched(o, proto.responses)}
                          for o in seen]
    proto.capture_warning = capture_warnings[0] if capture_warnings else ""
    proto.selection_note = selection_note
    proto.bus = chosen.bus if chosen else None
    proto.address = chosen.address if chosen else None
    proto.device_name = chosen.name if chosen else ""
    return proto


def _matched(o: dict, responses) -> list[str]:
    """Where an observation was found: the fields it was compared with, else the other message it was
    shown for (headset off), else the cut past which the app showed it as a word."""
    got = [f"{r.query} {_span(f)}" for r in responses for f in r.fields
           if f.name == o["name"] and any(x[3] == o["time"] for x in f.observed)]
    got += [f"{r.query} byte {r.absent['offset']} = 0x{r.absent['value']:02x}" for r in responses
            if r.absent and r.absent["name"] == o["name"] and o["time"] in r.absent["seen"]]
    if len(got) == 0:
        got = [f"{r.query} {_span(f)}" for r in responses for f in r.fields
               if f.name == o["name"] and f.blank and f.blank[2] == o["value"]]
    return got


def _span(f) -> str:
    if f.bit_width == 1:
        return f"byte {f.offset} bit {f.bit_offset}"
    if f.bit_width:
        return f"byte {f.offset} bits {f.bit_offset}-{f.bit_offset + f.bit_width - 1}"
    if f.frac and f.frac_offset is not None and f.frac_offset != f.offset + 1:
        return f"bytes {f.offset}, {f.frac_offset}"
    return f"bytes {f.offset}-{f.offset + f.width - 1}" if f.width > 1 else f"byte {f.offset}"


def hid_summary(transfers, proto: Protocol) -> list[dict]:
    """Decode HID report descriptors seen in the capture and map each inferred command to its report."""
    from . import hid
    out = []
    for (_dev, iface), raw in sorted(hid.from_transfers(transfers).items()):
        try:
            desc = hid.parse(raw)
        except ValueError as e:
            out.append({"interface": iface, "descriptor": raw.hex(), "error": str(e)})
            continue
        cmds = {}
        for c in proto.commands:
            data = bytes.fromhex(c.samples[0][1].replace(" ", "")) if c.samples else b""
            rep = hid.match(desc, c.setup, c.endpoint, data)
            if rep is None:
                continue
            note = rep.title()
            if rep.length != c.length:
                note += f"; captured {c.length} bytes, descriptor says {rep.length}"
            cmds[c.name] = note
        out.append({"interface": iface, "descriptor": raw.hex(), **desc.to_dict(), "commands": cmds})
    return out


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
