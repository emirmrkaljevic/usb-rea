"""Markdown evidence report."""
from __future__ import annotations
from .infer import Protocol, formula
from .model import XFER_NAMES


def _requires(r: dict) -> str:
    from .states import fmt
    if r.get("source") == "reply":
        st = r["setter"]
        how = (f"switches it with `{_md_code(st['command'])} {fmt(st['value'])}` (the reply showed `{fmt(r['value'])}` after it "
               f"each time, frames {', '.join(map(str, st['frames'][:8]))}) and reads it again" if st else
               "raises `StateError` when it reports another value (no command in the capture changed it)")
        return (f"- Only sent while the device reported `{_md_code(r['state'])} {fmt(r['value'])}` ({_md(r['reply'])} {r['where']}): "
                f"{r['count']}x, the last reply before it in frame(s) {', '.join(map(str, r['reply_frames']))}; other "
                f"commands were used while it reported {', '.join(f'`{fmt(v)}`' for v in r['other_values'])}. The "
                f"driver reads it first and {how}")
    return (f"- Only sent while `{_md_code(r['state'])} {r['value']:g}`: {r['count']}x, each after the `{_md_code(r['state'])}` "
            f"command in frame(s) {', '.join(map(str, r['setter_frames']))}; other commands were used with "
            f"`{_md_code(r['state'])}` {', '.join(f'{v:g}' for v in r['other_values'])}. The driver sets "
            f"`{_md_code(r['state'])} {r['value']:g}` first (or raises `StateError` with `auto_state=False`)")


def _switch(sw: dict) -> str:
    from .states import fmt
    back = (f", then back to the value from before ({', '.join(fmt(v) for v in sw['restore_values'])}; frames "
            f"{', '.join(map(str, sw['restore_frames'][:8]))})" if sw["restore"] == "previous" else
            f", then to `{_md_code(sw['state'])} {fmt(sw['restore'])}` (frames {', '.join(map(str, sw['restore_frames'][:8]))})"
            if sw["restore"] is not None else ", and left it there")
    return (f"- Switches `{_md_code(sw['state'])}` inside the action: {sw['count']}x the app sent `{_md_code(sw['state'])} "
            f"{fmt(sw['enter'])}` first (frames {', '.join(map(str, sw['enter_frames'][:8]))}){back}. The rows below "
            f"are the action's own packets; the driver sends the `{_md_code(sw['state'])}` command around them")



def _md(text) -> str:
    """Untrusted text (labels, file names) placed in Markdown: one line, no raw HTML, links or code spans."""
    s = "".join(" " if not ch.isprintable() else ch for ch in str(text))
    for ch in "\\`<>[]|!*_":
        s = s.replace(ch, "\\" + ch)
    return s


def _md_code(text) -> str:
    """Untrusted text placed inside a Markdown code span."""
    return "".join(" " if (ch == "`" or not ch.isprintable()) else ch for ch in str(text))

def _plain_list(items, limit: int = 5) -> str:
    unique = list(dict.fromkeys(str(x) for x in items))
    shown = ", ".join(_md(x) for x in unique[:limit])
    if len(unique) > limit:
        shown += f", and {len(unique) - limit} more"
    return shown


def _plain_summary(proto: Protocol) -> list[str]:
    """A short explanation for people who do not need the byte-by-byte details."""
    out = ["## Summary", ""]
    for c in proto.commands[:6]:
        steps = [c, *c.steps]
        fields = [f for st in steps for f in st.fields]
        labels = list(dict.fromkeys(label for st in steps for label, _, _ in st.samples))
        changing = [f for f in fields if f.kind in ("value", "bitfield", "lookup")]
        title = _md(c.name.replace("_", " "))
        if not changing:
            detail = "The driver repeats the recorded action."
        elif any(f.kind == "lookup" and f.table and f.other is None and not f.snap and not f.stepwise
                 for f in changing):
            detail = "Use the recorded values; other values were not recorded and may not work."
        else:
            detail = "The driver can change this setting. Start with a recorded value and check the device's response."
        line = f"- **{title}**: "
        if labels:
            line += f"recorded {_plain_list(labels)}. "
        line += detail
        unknown = any(f.kind == "unknown" for st in steps if st.role != "calibration" for f in st.fields)
        few = any("fewer than 3 samples" in n for st in steps for n in st.notes)
        ignored = any("ignored" in n.lower() for st in steps for n in st.notes)
        if few:
            line += " Record at least three different values of this setting to make it more reliable."
        if unknown:
            line += " Some of the recorded changes could not be explained; recording more values may help."
        if ignored:
            line += " Some recorded data was left out; see the details below."
        out.append(line)
    if len(proto.commands) > 6:
        out.append(f"- {len(proto.commands) - 6} more actions are described below.")
    if not proto.commands:
        out.append("- No actions to control the device were found. Give each action a label and perform it while recording.")
    if proto.unmatched:
        out.append(f"- Nothing sent to the device was recorded for: {_plain_list(proto.unmatched)}. "
                   "If you need it in the driver, record again and perform the action right after marking it.")
    if getattr(proto, "firmware", None):
        out.append("- The computer sent startup data, such as firmware, to the device. "
                   "This was saved in the recording and can be included when exporting the driver.")
    if getattr(proto, "bulk_data", None):
        out.append("- The device sent back data, such as a scanned image.")
    if proto.streams:
        out.append("- The recording includes images or video sent to the device.")
    if proto.vid is None or proto.pid is None:
        out.append("- The device's identity was not recorded. When using the driver, you may need to specify which device it is for.")
    out.append("")
    b = chr(96)
    if proto.commands:
        out += [f"Next step: run {b}usb-rea ui{b}, open this recording and choose Export driver to download a driver "
                "for Linux or Windows. Try it with your device before relying on it. "
                "The sections below contain the technical details.", ""]
    else:
        out += ["The sections below contain the technical details.", ""]
    return out


def render(proto: Protocol, capture: str = "", sha256: str = "") -> str:
    L = ["# usb-rea protocol report", ""]
    if capture:
        L.append(f"Capture: `{_md_code(capture)}`" + (f" (sha256 `{sha256[:16]}…`)" if sha256 else ""))
    from .devices import device_text
    ids = device_text(proto.vid, proto.pid, getattr(proto, "bus", None), getattr(proto, "address", None))
    L += [f"Device: `{ids}`", ""]
    if getattr(proto, "capture_warning", ""):
        L += [f"Warning: {proto.capture_warning}", ""]
    if getattr(proto, "selection_note", ""):
        L += [proto.selection_note, ""]
    L += _plain_summary(proto)
    L += [
          "Frame numbers match Wireshark's `frame.number`; open the capture and jump to them to verify each claim.", ""]
    if proto.handshake:
        L += _handshake(proto)
    if proto.streams:
        L += _streams(proto)
    fw = getattr(proto, "firmware", None) or []
    if fw:
        L += ["## Firmware or data upload", ""]
        total = sum(u["bytes"] for u in fw)
        chan = "bulk OUT" if fw[0]["xfer_type"] == 3 else "vendor control OUT"
        L.append(f"- Firmware or data upload ({total} bytes): {len(fw)} burst(s) of large {chan} writes on EP 0x{fw[0]['endpoint']:02x}. "
                 "These writes are not commands, so they are left out of the command analysis.")
        if fw[0].get("every_action"):
            L.append("- The upload repeats before every action.")
        elif len(fw) == 1:
            L.append("- The upload happens once in this capture.")
        else:
            L.append("- The upload does not repeat before every action.")
        L += ["- The device needs this upload before it works. The generated driver has a placeholder to load the firmware file.", ""]
    bulk = getattr(proto, "bulk_data", None) or []
    if bulk:
        L += ["## Data transfers", ""]
        for b in bulk:
            zeros = f", {b['zero_share']:.0%} of the bytes are 0x00" if b["zero_share"] >= 0.5 else ""
            L.append(f"- Data transfer ({b['bytes']} bytes, likely image/print data) on bulk IN EP 0x{b['endpoint']:02x}: "
                     f"{b['packets']} packets{zeros}. These are the data itself, not commands, so their bytes are not decoded.")
        L.append("")
    def _op2(c) -> str:
        if c.samples and len(c.samples[0][1].split()) >= 2:
            b0, b1 = c.samples[0][1].split()[:2]
            return f"{b0} {b1}"
        return ""

    def _op1(c) -> str:
        if c.samples and c.samples[0][1]:
            return f"0x{c.samples[0][1].split()[0]}"
        return ""

    def _byte_span(f) -> str:
        return f"bytes {f.offset}-{f.offset + f.width - 1}" if f.width > 1 else f"byte {f.offset}"

    def _is_const_step(c) -> bool:
        return bool(c.fields) and all(f.kind in ("const", "command") for f in c.fields)

    # Top "Where the setting is" summary for multi-packet transactions (so real findings are not buried)
    where_lines: list[str] = []
    for c0 in proto.commands:
        all_steps = [c0, *c0.steps]
        if len(all_steps) < 4:
            continue
        setting_steps = [(idx + 1, st) for idx, st in enumerate(all_steps)
                         if any(f.kind in ("value", "bitfield") for f in st.fields)]
        if not setting_steps:
            continue
        cal_steps = [st for st in all_steps if st.role == "calibration"]
        fixed_steps = [st for st in all_steps if st.role != "calibration" and _is_const_step(st)]
        pkt_nums = ", ".join(str(i) for i, _ in setting_steps)
        ops = sorted({_op2(st) for _, st in setting_steps if _op2(st)})
        op_txt = f", opcode `{' / '.join(ops)}`" if ops else ""
        where_lines.append(f"- `{_md_code(c0.name)}`: setting is in packet(s) {pkt_nums} of {len(all_steps)}{op_txt}:")
        for idx, st in setting_steps:
            vfields = [f for f in st.fields if f.kind in ("value", "bitfield")]
            desc = ", ".join(f"{_byte_span(f)} (`{f.describe()}`)" for f in vfields)
            where_lines.append(f"  - packet {idx} (opcode `{_op2(st)}`): {desc}")
        if cal_steps:
            cal_ops = sorted({_op1(st) for st in cal_steps if _op1(st)})
            where_lines.append(f"  - Calibration: {len(cal_steps)} packets per action (opcode {' / '.join(cal_ops)}), "
                               "values differ per scan, replayed as captured or left to the device.")
        if fixed_steps:
            fix_ops = sorted({_op1(st) for st in fixed_steps if _op1(st)})
            where_lines.append(f"  - Fixed setup sequence: {len(fixed_steps)} constant packets per action "
                               f"(opcode {' / '.join(fix_ops)}).")
    if where_lines:
        L += ["## Where the setting is", "", *where_lines, ""]

    hid_by_cmd = {k: v for h in proto.hid for k, v in h.get("commands", {}).items()}

    def _render_cmd(c):
        chan = f"{XFER_NAMES.get(c.xfer_type)} EP 0x{c.endpoint:02x}"
        if c.setup:
            chan += f", setup `{c.setup.hex(' ')}`"
        L.extend([f"## `{_md_code(c.name)}`", "", f"- Channel: {chan}", f"- Length: {c.length} bytes",
                  f"- Confidence: {c.confidence:.0%}"] + [_requires(r) for r in c.requires or []] + (
                  [_switch(c.switch)] if c.switch else []) + ([f"- HID: {hid_by_cmd[c.name]}"] if c.name in hid_by_cmd else []) + ["", "| Byte | Role | Encoding |", "|---|---|---|"])
        fields = list(c.fields)
        while fields:
            f = fields.pop(0)
            run = [f]
            if f.kind == "value" and f.width == 1:
                while fields and fields[0].offset == run[-1].offset + 1 \
                        and fields[0].kind == "value" and fields[0].describe() == f.describe():
                    run.append(fields.pop(0))
            elif f.kind == "const" and f.width == 1:
                while fields and fields[0].offset == run[-1].offset + 1 \
                        and fields[0].kind == "const" and fields[0].const == f.const:
                    run.append(fields.pop(0))
            if f.kind == "value" and len(run) >= 3:
                L.append(f"| {f.offset}-{run[-1].offset} | value | `{f.describe()}` (each byte) |")
            elif f.kind == "const" and len(run) >= 4:
                L.append(f"| {f.offset}-{run[-1].offset} | const | `{f.describe()}` ({len(run)} bytes) |")
            else:
                for x in run:
                    span = f"{x.offset}-{x.offset + x.width - 1}" if x.width > 1 else f"{x.offset}"
                    L.append(f"| {span} | {x.kind} | `{x.describe()}` |")
        L.extend(["", "Evidence:", "", "| Action | Payload | Frame |", "|---|---|---|"])
        for label, hx, fr in c.samples:
            L.append(f"| {_md(label)} | `{hx}` | {fr} |")
        for n in c.notes:
            L.append(f"\n> Note: {n}")
        L.append("")

    for c0 in proto.commands:
        all_steps = [c0, *c0.steps]
        setting_steps = [st for st in all_steps if any(f.kind in ("value", "bitfield") for f in st.fields)]
        cal_steps = [st for st in all_steps if st.role == "calibration"]
        if len(all_steps) < 8 or (not setting_steps and not cal_steps):
            for c in all_steps:
                _render_cmd(c)
            continue
        fixed_steps = [st for st in all_steps if st.role != "calibration" and _is_const_step(st)]
        other_steps = [st for st in all_steps if st not in setting_steps and st not in cal_steps and st not in fixed_steps]
        for st in setting_steps:
            _render_cmd(st)
        for st in other_steps:
            _render_cmd(st)
        if cal_steps or fixed_steps:
            L += [f"## `{_md_code(c0.name)}` setup and calibration summary", ""]
            if fixed_steps:
                fix_ops = sorted({_op1(st) for st in fixed_steps if _op1(st)})
                L.append(f"- Fixed setup sequence ({len(fixed_steps)} packets): constant packets per action "
                         f"(opcode {' / '.join(fix_ops)}), replayed as captured.")
            if cal_steps:
                cal_ops = sorted({_op1(st) for st in cal_steps if _op1(st)})
                L.append(f"- Calibration: {len(cal_steps)} packets per action (opcode {' / '.join(cal_ops)}), "
                         "values differ per scan, replayed as captured or left to the device.")
            L.append("")
    for h in proto.hid:
        L += [f"## HID report descriptor, interface {h['interface']}", ""]
        if "error" in h:
            L += [f"Could not parse ({h['error']}): `{h['descriptor']}`", ""]
            continue
        L += [f"Top level: {', '.join(h['top_level']) or '?'}; {h['length']} bytes; "
              f"report IDs {'used' if h['uses_report_ids'] else 'not used'}.", ""]
        for r in h["reports"]:
            rid = f"0x{r['id']:02X}" if r["id"] else "none"
            L += [f"- {r['type']} report, id {rid}, {r['length']} bytes" + (" (vendor-defined)" if r["vendor"] else "")]
            L += [f"  - {f}" for f in r["fields"]]
        L.append("")
    if proto.background:
        L += ["## Background traffic (ignored)", "",
              "Host→device messages repeated on a steady rhythm, independent of your clicks "
              "(status polls, keep-alives; `??` marks a sequence or checksum byte that changes "
              "every time). They were left out of the analysis.", "",
              "| Channel | Payload | Count | Every | First frames |", "|---|---|---|---|---|"]
        for b in proto.background:
            chan = f"{XFER_NAMES.get(b['xfer_type'])} EP 0x{b['endpoint']:02x}"
            if b["setup"]:
                chan += f", setup `{b['setup']}`"
            L.append(f"| {chan} | `{b['payload']}` | {b['count']} | {b['period']:g} s | "
                     f"{', '.join(map(str, b['frames']))} |")
        L.append("")
    if proto.responses:
        L += _responses(proto)
    if proto.observations:
        L += _observations(proto)
    if proto.unmatched:
        L += ["## Actions with no host→device data", ""] + [f"- {_md(u)}" for u in proto.unmatched] + [""]
    return "\n".join(_collapse_notes(L))


def _collapse_notes(L: list[str]) -> list[str]:
    """Show each repeated note once, with how many times it appeared, and explain low confidence at the top."""
    counts: dict[str, int] = {}
    for line in L:
        if line.startswith("> Note: "):
            counts[line] = counts.get(line, 0) + 1
    out: list[str] = []
    seen: set[str] = set()
    for line in L:
        if line.startswith("> Note: ") and counts[line] > 1:
            if line in seen:
                if out and out[-1] == "":
                    out.pop()
                continue
            seen.add(line)
            line = f"{line} (repeated {counts[line]} times)"
        out.append(line)
    few = sum(n for line, n in counts.items() if "fewer than 3 samples" in line)
    if few:
        explain = ("Why confidence is low: some commands were seen with fewer than 3 different values. "
                   "usb-rea needs at least 3 values of the same setting, labelled with the same words and only the number changed "
                   "(for example '50 DPI scan', '75 DPI scan', '100 DPI scan'), to tell which bytes carry the value. "
                   f"The note about this appeared {few} time(s) and is shown once below.")
        at = next((i for i, line in enumerate(out) if line.startswith("Frame numbers")), 2)
        out[at:at] = [explain, ""]
    return out


def _streams(proto: Protocol) -> list[str]:
    L = []
    for s in proto.streams:
        eps = s.get("endpoints") or [s["endpoint"]]
        chan = f"{XFER_NAMES.get(s['xfer_type'])} EP " + " + ".join(f"0x{e:02x}" for e in eps)
        if s.get("raw"):
            intro = (f"Raw {s['format'].upper()} pixels sent continuously (a picture or video for a screen, no "
                     "image file format): runs of large packets with no pause between them whose payload is "
                     "exactly a common screen size" + (
                         " plus the command at their start, which names the screen region" if s.get("header_inline")
                         else " or the screen region the command packet before them names" if s.get("region")
                         else "") + ". ")
        else:
            intro = (f"{s['format'].upper()} images sent continuously (a picture or video for a screen): each "
                     "frame starts with a packet that holds the image's start marker and runs until its end "
                     "marker. ")
        L += [f"## Image stream on {chan} (kept out of the commands)", "",
              intro + "These packets (and the device's per-frame ack) were left out of the action diff, so the "
              "commands below come from the remaining traffic. The generated driver has `send_image()`.", "",
              f"- Frames: {s['frames']} ({s['packets_per_frame'][0]} to {s['packets_per_frame'][1]} packets each, "
              f"{s['packets']} packets in all" + (f", {s['partial']} of them from a frame cut off by the capture"
                                                  if s.get("partial") else "") + ")",
              f"- First frames start at: {', '.join(map(str, s['first_frames']))}"]
        if len(eps) > 1:
            how = {"alternate": "the packets alternate between them in this order",
                   "blocks": "the first part of each frame goes to the first one, the rest to the next",
                   "mixed": "in no fixed order; send_image() writes them all to the first one, check on the device"}
            L.append(f"- Endpoints: each frame is spread over EP {', '.join(f'0x{e:02x}' for e in eps)}; "
                     + how[s["endpoint_layout"]])
        if s.get("header_endpoint") is not None:
            L.append(f"- The command before each frame goes to EP 0x{s['header_endpoint']:02x}, the pixels to "
                     + ", ".join(f"EP 0x{e:02x}" for e in eps))
        if s["size"] and s.get("raw"):
            bpp = {"rgb565": 2, "rgb888": 3}[s["format"]]
            L.append(f"- Screen: {s['size'][0]}x{s['size'][1]} {s['format'].upper()}, {s['frame_bytes']} bytes "
                     f"({bpp} per pixel) per full frame" + (
                         f" (the same byte count fits {', '.join(s['size_alternatives'])}; check on the device)"
                         if s.get("size_alternatives") else ""))
            if s["format"] == "rgb565":
                why = ("the test card frames only read right that way" if s.get("channel_order")
                       and (s.get("channel_evidence") or {}).get("byteorder") else "neighbouring pixels are smooth that way")
                L.append("- Pixel byte order: " + (f"{s['byteorder']}-endian ({why})"
                                                   if s.get("byteorder") else "not clear from the pixels; try little-endian first"))
            if s.get("scan"):
                from .streams import scan_text
                usual = not any(s["scan"].values())
                L.append(f"- Scan order: {scan_text(s['scan'])} (the test card frames only read upright that way, "
                         f"at {s['size'][0]}x{s['size'][1]}, {s['scan_share']:.0%} of the sampled pixels)" + (
                             "" if usual else "; send_image() reorders a picture to it"))
            ev = s.get("channel_evidence")
            if s.get("channel_order"):
                L.append(f"- Channel order: {s['channel_order'].upper()} (the usb-rea test card shows in "
                         f"{ev['frames_matched']} of {ev['frames_checked']} full frames checked, read as {s['channel_order'].upper()}"
                         + (f" {ev['byteorder']}-endian" if ev.get("byteorder") else "")
                         + f" in {ev['agree']} of them, confidence {ev['confidence']:.0%}, first frames "
                         f"{', '.join(map(str, ev['frames']))}); send_image() converts to it")
            else:
                L.append("- Channel order: unknown" + (
                    f" (test card frames disagree: {ev['agree']} of {ev['frames_matched']} one way, confidence "
                    f"{ev['confidence']:.0%})" if ev else " (pixels alone do not tell RGB from BGR)")
                    + "; send_image() assumes RGB. To settle it, show the picture from `usb-rea testcard` "
                    "on the screen for a few seconds while capturing")
            if s.get("region"):
                rg = s["region"]
                what = {"xywh": "x, y, width, height as 16-bit", "box": "x0, y0, x1, y1 (inclusive) as 16-bit",
                        "wh": "width, height as 16-bit", "box10": "x0, y0, x1, y1 as four 10-bit fields packed into 5 bytes"}
                where = (f" fields from byte {rg['offset']}" if rg["layout"] != "box10"
                         else f" from byte {rg['offset']} (big-endian bit order)")
                L.append(f"- Region: the command gives {what[rg['layout']]}" + (
                    f" {rg['endian']}-endian" if rg["layout"] != "box10" else "") + f"{where}; "
                    f"{s['regions']} of {s['frames']} frames redraw only part of the screen")
        elif s["size"]:
            L.append(f"- Image size: {s['size'][0]}x{s['size'][1]}" + (
                f", {s['image_bytes'][0]} to {s['image_bytes'][1]} bytes" if s["image_bytes"] else ""))
        if s["fps"]:
            L.append(f"- Rate: about {s['fps']:g} frames per second")
        L.append(f"- Chunk: {s['chunk']} bytes per packet" + (", the last one padded" if s["padded"] else ""))
        if s["header_len"]:
            L.append(f"- Header ({s['header_len']} bytes): first packet `{s['first_header']}`" + (
                f", then `{s['next_header']}`" if s["next_header"] else "") + " (`nn` = packets in the frame, "
                "`ii` = packet index in the frame, doubled for a 16-bit field, `??` = varies without a pattern)")
            wide = [f"packet {r} {s.get(r + '_endian')}-endian" for r in ("count", "index") if s.get(r + "_width") == 2]
            if wide:
                L.append(f"- 16-bit header fields: {', '.join(wide)}")
        else:
            L.append("- No per-packet header: the image bytes are sent as they are")
        if s.get("header_packet"):
            lf = s.get("length_field")
            where = (f"- Command at the start of each frame's first packet ({len(s['header_packet'].split())} bytes, "
                     "the pixels follow in the same packet)") if s.get("header_inline") else "- Command packet before each frame"
            L.append(f"{where}: `{s['header_packet']}` (`xx`/`yy` = position, `ww`/`hh` = "
                     "size, `ex`/`ey` = end position, `rr` = packed region, `ll` = byte count" + (
                         f" as {8 * lf['width']}-bit {lf['endian']}-endian" if lf else "") + ", `??` = varies)")
        if s["ack"]:
            a = s["ack"]
            L.append(f"- Ack: `{a['payload']}` on EP 0x{a['endpoint']:02x}, {a['count']}x "
                     f"(frames {', '.join(map(str, a['frames']))})")
        L.append("")
    return L


def _handshake(proto: Protocol) -> list[str]:
    L = ["## Handshake (sent once, before the first action)", "",
         "Host→device messages captured before your first action marker that are not background polls "
         "and are never sent again later: what the vendor app sends when it opens the device. The "
         "generated driver replays them in this order in `open()` and checks each reply against "
         "*Expected* (`??` bytes are a session token or a checksum and are not compared; a checksum is "
         "verified instead). Each message was seen once, so a byte that changes from session to session "
         "but is never reused looks constant here: pass `check=False` if a replay is refused.", "",
         "| Step | Channel | Request | Frame | Reply | Frame | Expected |", "|---|---|---|---|---|---|---|"]
    for s in proto.handshake:
        chan = _chan(s["endpoint"], s["xfer_type"], bytes.fromhex(s["setup"]) if s["setup"] else None)
        req = "(control read)" if s["read"] else f"`{s['request']}`"
        rep = (f"`{s['reply']}`", s["reply_frame"], f"`{s['expect']}`") if s["reply"] else ("none", "-", "-")
        L.append(f"| {s['step']} | {chan} | {req} | {s['frame']} | {rep[0]} | {rep[1]} | {rep[2]} |")
    L.append("")
    for s in proto.handshake:
        if s.get("retries"):
            got = ", ".join(f"frame {r['frame']} ({'reply `' + r['reply'] + '`' if r['reply'] else 'no reply'})"
                            for r in s["retries"])
            L.append(f"- Step {s['step']} was sent {len(s['retries']) + 1} times in a row: {got}, then answered "
                     f"in frame {s['reply_frame'] if s['reply'] else '-'}. The driver resends it up to "
                     f"{len(s['retries']) + 1} times when the reply times out or differs from *Expected*.")
        if s["step"] == 1 and s.get("reopens"):
            at = ", ".join(f"frame {r['frame']} ({r['time']} s)" for r in s["reopens"])
            L.append(f"- The app sent the whole handshake again later, starting at {at}: it reopened the "
                     "session (the device woke up or reconnected). Those messages are left out of the actions; "
                     "call `open()` again when the device stops answering after sleep or a replug.")
        if s.get("branches"):
            L += _branch_lines(s)
        for u in s["uses"]:
            L.append(f"- Step {s['step']} request bytes {u['offset']}-{u['offset'] + u['width'] - 1} repeat "
                     f"bytes {u['reply_offset']}-{u['reply_offset'] + u['width'] - 1} of the reply to step "
                     f"{u['step']}: a session token or device id; the driver copies them from the live reply.")
        for t in s["tokens"]:
            for u in (u for u in t["used_by"] if "command" in u):
                pk = f" (packet {u['packet'] + 1})" if u["packet"] else ""
                L.append(f"- Command `{_md_code(u['command'])}`{pk} bytes {u['offset']}-{u['offset'] + t['width'] - 1} "
                         f"repeat bytes {t['reply_offset']}-{t['reply_offset'] + t['width'] - 1} of the reply "
                         f"to step {s['step']}; the driver fills them in from the live reply.")
        for e in s["echoes"]:
            L.append(f"- Step {s['step']} reply bytes {e['offset']}-{e['offset'] + e['width'] - 1} echo request "
                     f"bytes {e['query_offset']}-{e['query_offset'] + e['width'] - 1}.")
    cks = {(k, c["algo"], tuple(c["covers"])) for s in proto.handshake
           for k, c in (("request", s["request_checksum"]), ("reply", s["reply_checksum"])) if c}
    for kind in ("request", "reply"):
        algos = sorted({a for k, a, _ in cks if k == kind})
        for a in algos:
            L.append(f"- Every handshake {kind} ends in `{a}` of the bytes before it"
                     + (" (from byte 1)" if any(k == kind and x == a and c[0] for k, x, c in cks) else "")
                     + ("; the driver recomputes it." if kind == "request" else "; the driver checks it."))
    return L + [""]


def _branch_lines(s: dict) -> list[str]:
    br = s["branches"]
    off, default = br["offset"], br["default"]
    L = [f"- Step {s['step']} branches on reply byte {off}: what the app sent next depended on it."]
    for v, c in br["cases"].items():
        seen = f"seen {c['count']}x (reply frame{'s' if len(c['frames']) > 1 else ''} " \
               + ", ".join(map(str, c["frames"])) + ")"
        if c["main"]:
            then = "the steps after it in the table"
        else:
            then = ", then ".join(f"`{x['request']}` (frame {x['frame']}, reply `{x['expect'] or 'none'}`)"
                                  for x in c["steps"])
        L.append(f"  - `{v}`, {seen}: {then}")
    L.append(f"  The driver reads byte {off} of the live reply and takes the matching branch; a value the "
             f"capture never showed falls back to the most common one (`{default}`). The byte is `??` in "
             "*Expected*, since it is the answer the app checks, not a fixed byte.")
    return L


def _observations(proto: Protocol) -> list[str]:
    obs = proto.observations
    hit = sum(bool(o["matched"]) for o in obs)
    L = ["## Observations (what the vendor app showed)", "",
         f"`seen` markers note a value the vendor app displayed; times are seconds after the first captured "
         f"packet (Wireshark's `frame.time_relative`). {hit} of {len(obs)} matched a reply byte. A reading is "
         "only named when every observation of that name near one of its replies fits the same formula; "
         "an unmatched one had no reply within 1 s, or fits no reading (or several).", "",
         "| Marker | At | Name | Value | Matched |", "|---|---|---|---|---|"]
    for o in obs:
        L.append(f"| {_md(o['label'])} | {o['time']:g} s | {_md(o['name'])} | {_md(_shown(o['value']))} | "
                 f"{', '.join(o['matched']) or 'no'} |")
    return L + [""]


def _evidence(f) -> list:
    """Up to 8 observations; for a mode, the first of every label is always among them."""
    if f.table is None:
        return f.observed[:8]
    first = {}
    for x in f.observed:
        first.setdefault(x[0], x)
    keep = list(first.values()) + [x for x in f.observed if x not in first.values()]
    return sorted(keep[:max(8, len(first))], key=lambda x: x[3])


def _shown(v) -> str:
    return v if isinstance(v, str) else f"{v:g}"


def _chan(endpoint: int, xfer_type: int, setup: bytes | None = None) -> str:
    c = f"{XFER_NAMES.get(xfer_type)} EP 0x{endpoint:02x}"
    return c + (f", setup `{setup.hex(' ')}`" if setup else "")


def _reply_head(r) -> list[str]:
    what = {"command": "command", "background": "background poll", "control read": "control read"}[r.source]
    L = [f"### Reply to `{_md_code(r.query)}` ({what})", ""]
    if r.query_payload:
        L.append(f"- Query: {_chan(r.query_endpoint, r.query_xfer_type, r.query_setup)}, `{r.query_payload}`"
                 + (f" (packet {r.packet + 1} of the transaction)" if r.packet else ""))
    else:
        L.append(f"- Query: {_chan(r.query_endpoint, r.query_xfer_type, r.query_setup)}")
    L += [f"- Reply: {_chan(r.endpoint, r.xfer_type, r.reply_setup)}, {r.length} bytes, typically {r.latency_ms:g} ms after the query",
          f"- Answered: {r.answered} of {r.queries} queries",
          f"- Explained: {r.explained} of {r.length} bytes"
          + ("" if r.explained == r.length else " (the rest are readings)")]
    if r.absent:
        a = r.absent
        prefix = f"{a['length']}-byte reply, byte" if a.get("length") else "Byte"
        L.append(f"- {prefix} {a['offset']} = `0x{a['value']:02x}`: another message ({a['count']} replies, frames "
                 f"{', '.join(map(str, a['frames']))}), sent while the app showed `{a['name']} {a['shown']}`. "
                 "The table below is read from the other replies; for this one the driver returns None for "
                 "every named reading")
    return L + ["", "| Byte | Role | Encoding |", "|---|---|---|"]


def _responses(proto: Protocol) -> list[str]:
    L = ["## Device responses", "",
         "Device→host data that answers a host query (the reply to a command, to a background poll, or "
         "to a control read such as GET_REPORT), and status reports the device sends on its own. Each reply "
         "is the IN transfer that follows its query (after the typical delay for that query); a status "
         "report is a same-shape IN transfer that comes at a steady rhythm with no query before it. "
         "`= query byte N` means the reply repeats that byte of the query, and a *reading* varies on its "
         "own: only its observed range is claimed.", ""]
    for r in proto.responses:
        if r.source == "report":
            L += [f"### Status report {_md(r.query.rsplit(' ', 1)[-1])} (sent by the device on its own)", "",
                  f"- Channel: {_chan(r.endpoint, r.xfer_type)}, {r.length} bytes, about every {r.period_ms:g} ms, "
                  "with no query before it",
                  f"- Reports: {r.answered}",
                  f"- Explained: {r.explained} of {r.length} bytes"
                  + ("" if r.explained == r.length else " (the rest are readings)"),
                  "", "| Byte | Role | Encoding |", "|---|---|---|"]
        else:
            L += _reply_head(r)
        fields = list(r.fields)
        while fields:
            f = fields.pop(0)
            run = [f]
            # a named reading keeps its own row, so the table shows where the battery is
            while f.kind == "reading" and f.width == 1 and not f.name and fields and fields[0].kind == "reading" \
                    and fields[0].width == 1 and not fields[0].name and fields[0].offset == run[-1].offset + 1:
                run.append(fields.pop(0))
            if f.kind == "const" and f.width == 1:
                while fields and fields[0].kind == "const" and fields[0].width == 1 \
                        and fields[0].const == f.const and fields[0].offset == run[-1].offset + 1:
                    run.append(fields.pop(0))
                if len(run) >= 4:
                    L.append(f"| {f.offset}-{run[-1].offset} | const | `{f.describe()}` ({len(run)} bytes) |")
                    continue
            if len(run) >= 4:  # a block of unnamed byte readings: one row
                lo, hi = min(x.limits[0] for x in run), max(x.limits[1] for x in run)
                L.append(f"| {f.offset}-{run[-1].offset} | reading | `u8 readings, seen {lo}..{hi}` |")
                continue
            for f in run:
                if f.frac and f.frac_offset is not None and f.frac_offset != f.offset + 1:
                    span = f"{f.offset}, {f.frac_offset}"
                else:
                    span = f"{f.offset}-{f.offset + f.width - 1}" if f.width > 1 else f"{f.offset}"
                L.append(f"| {span} | {f.kind} | `{f.describe()}` |")
        for f in (f for f in r.fields if f.name):
            if f.frac and f.frac_offset is not None and f.frac_offset != f.offset + 1:
                span = f"bytes {f.offset}, {f.frac_offset}"
            else:
                span = f"bytes {f.offset}-{f.offset + f.width - 1}" if f.width > 1 else f"byte {f.offset}"
            kind = f"{'iu'[not f.signed]}{8 * f.width}" + (f.endian if f.width > 1 else "")
            if f.table is not None:
                bits = f", bits {f.bit_offset}-{f.bit_offset + f.bit_width - 1}" if f.bit_width else ""
                what = (f"(byte {f.offset}{bits}) is a mode, one raw value per label the app showed: `"
                        + ", ".join(f"0x{k:02x} = {_md_code(v)}" for k, v in f.table.items()) + "`")
            elif f.bit_width == 1:
                what = f"(byte {f.offset}, bit {f.bit_offset}) is on when the bit is 1"
            elif f.bit_width:
                what = f"(byte {f.offset}, bits {f.bit_offset}-{f.bit_offset + f.bit_width - 1}) is the number itself"
            elif f.linear11:
                what = f"({span}, PMBus LINEAR11) = signed 11-bit mantissa * 2^(signed 5-bit exponent)"
            elif f.frac:
                fo = f.frac_offset if f.frac_offset is not None else f.offset + 1
                what = (f"({span}) = byte {f.offset} + byte {fo} / {f.frac}: the whole number, then the "
                        + ("tenths" if f.frac == 10 else "hundredths") + " in their own byte")
            elif f.curve:
                what = (f"({span}, {kind}) follows the points `" + ", ".join(f"{x} → {y}" for x, y in f.curve)
                        + "`: straight between two of them, the fraction dropped, and the end value outside them")
            else:
                what = f"({span}, {kind}) = `{formula(f.scale, f.bias, f.ratio)}`"
                if f.ratio:
                    what += " (whole numbers, the fraction dropped)"
                if f.clamp:
                    lo, hi = f.clamp
                    what += (f", and the app holds it within {lo:g}..{hi:g}" if lo is not None and hi is not None else
                             f", and the app never shows less than {lo:g}" if lo is not None else
                             f", and the app never shows more than {hi:g}")
                    what += " (it showed that value for raw values past it)"
            if f.blank and not f.bit_width:
                lo, hi, word = f.blank
                what += (f"; the app showed `{word}` instead below {lo:g}, the lowest raw it showed a number for, and "
                         "the driver returns None there" if lo is not None else
                         f"; the app showed `{word}` instead above {hi:g}, the highest raw it showed a number for, "
                         "and the driver returns None there")
            L += ["", f"`{_md_code(f.name)}` {what}, "
                  f"from {len(f.observed)} observation(s) of the vendor app's display:", "",
                  "| App showed | Marker at | Raw | Reply frame |", "|---|---|---|---|"]
            L += [f"| {_md(f.name)} {('off', 'on')[int(v)] if f.bit_width == 1 else _md(_shown(v))} | {t:g} s | "
                  f"{f'0x{raw:02x}' if f.table is not None else raw} | {fr} |"
                  for v, raw, fr, t in _evidence(f)]
        shown = r.samples[:8]
        L += ["", "Evidence" + (f" (first {len(shown)} of {r.answered}):" if r.answered > len(shown) else ":"), "",
              "| Action | Query frame | Reply | Reply frame |", "|---|---|---|---|"]
        if r.source == "report":
            L[-2:] = ["| Reply | Frame |", "|---|---|"]
        for label, qf, hx, rf in shown:
            L.append(f"| `{hx}` | {rf} |" if r.source == "report" else f"| {_md(label) if label else '-'} | {qf} | `{hx}` | {rf} |")
        for n in r.notes:
            L.append(f"\n> Note: {n}")
        L.append("")
    return L
