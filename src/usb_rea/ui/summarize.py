"""Plain-language protocol summaries for the local browser UI."""
from __future__ import annotations

from typing import Any

from ..infer import Command, Field, Protocol
from .diagrams import detect_device_type

MAX_SAMPLES = 8
MAX_BYTES = 16


def _fmt_num(v: float) -> str:
    if isinstance(v, (int, float)) and float(v).is_integer():
        return str(int(v))
    return f"{v:g}"


def _join_words(items: list[str], conj: str = "and") -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} {conj} {items[1]}"
    return ", ".join(items[:-1]) + f" {conj} {items[-1]}"


def _byte_span(f: Field) -> str:
    if f.width <= 1:
        return f"byte {f.offset}"
    if f.width == 2:
        return f"bytes {f.offset} and {f.offset + 1}"
    return f"bytes {f.offset} to {f.offset + f.width - 1}"


def _value_offsets(cmd: Command) -> list[int]:
    offs: set[int] = set()
    for f in cmd.fields:
        if f.kind in ("value", "bitfield", "lookup"):
            for i in range(f.offset, min(f.offset + f.width, cmd.length)):
                offs.add(i)
    return sorted(offs)


def _describe_requires(requires: list | None) -> str:
    if not requires:
        return ""
    parts: list[str] = []
    for item in requires:
        if isinstance(item, dict):
            setter = item.get("command") or item.get("state") or item.get("name")
            val = item.get("value")
            if setter is not None and val is not None:
                v_str = _fmt_num(val) if isinstance(val, (int, float)) else str(val)
                parts.append(f"{setter} is {v_str}")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            setter, val = item[0], item[1]
            v_str = _fmt_num(val) if isinstance(val, (int, float)) else str(val)
            parts.append(f"{setter} is {v_str}")
    if not parts:
        return ""
    return "Only sent while " + _join_words(parts, "and") + "."


def _describe_command(cmd: Command) -> list[str]:
    """Return 1-2 short plain-language lines for a command."""
    vfields = [f for f in cmd.fields if f.kind in ("value", "bitfield", "lookup")]
    name_clean = cmd.name.replace("_", " ").strip()
    title = name_clean[:1].upper() + name_clean[1:] if name_clean else "Command"
    lines: list[str] = []

    if not vfields:
        lines.append(f"{title}. Fixed {cmd.length}-byte message.")
    elif len(vfields) == 1:
        f = vfields[0]
        if f.kind == "lookup" and f.table:
            keys = [_fmt_num(k) for k in sorted(f.table.keys())]
            if f.other is not None:
                lines.append(f"{title} on or off.")
            elif f.stepwise:
                lines.append(f"{title} in {len(set(f.table.values()))} steps.")
            elif len(keys) <= 6:
                word_n = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}.get(len(keys), str(len(keys)))
                noun = "modes" if "mode" in name_clean.lower() else "values"
                lines.append(f"One of {word_n} {noun}: {_join_words(keys, 'or')}.")
            else:
                lines.append(f"{title}. Value goes in {_byte_span(f)}.")
        elif f.kind == "bitfield":
            lines.append(f"{title}.")
            lines.append(f"Packed into {_byte_span(f)}.")
        else:
            lines.append(f"{title}.")
            lines.append(f"The value goes in {_byte_span(f)}.")
    else:
        low = name_clean.lower()
        if (
            len(vfields) == 3
            and all(f.kind == "value" and f.width == 1 for f in vfields)
            and any(k in low for k in ("color", "colour", "rgb", "led", "light"))
        ):
            lines.append("Red, green and blue, one byte each.")
        else:
            spans = [_byte_span(f) for f in vfields[:3]]
            if len(vfields) > 3:
                lines.append(f"{title}. {len(vfields)} parameter fields.")
            else:
                lines.append(f"{title}.")
                lines.append(f"Values go in {_join_words(spans, 'and')}.")

    req = _describe_requires(cmd.requires)
    if req:
        lines.append(req)
    return lines


def _command_note(cmd: Command) -> str:
    """Short technical footnote shown only when a command is expanded."""
    parts: list[str] = []
    vfields = [f for f in cmd.fields if f.kind in ("value", "bitfield", "lookup")]
    multi = [f for f in vfields if f.width > 1]
    if multi:
        f = multi[0]
        bits = f.width * 8
        order = "big-endian" if f.endian == "be" else "little-endian"
        parts.append(f"{bits}-bit, {order}.")
    elif vfields and vfields[0].kind == "value" and vfields[0].scale not in (None, 1.0):
        parts.append(f"Scaled by {vfields[0].scale:g}.")

    consts = [f for f in cmd.fields if f.kind in ("const", "command")]
    header = next((f for f in consts if f.offset == 0 and f.const is not None), None)
    ck = next((f for f in cmd.fields if f.kind == "checksum"), None)
    if header is not None and ck is not None:
        algo = (ck.algo or "checksum").replace("_", " ").upper()
        parts.append(f"Every message starts with {header.const:02x} and ends with a {algo} checksum.")
    elif header is not None:
        parts.append(f"Every message starts with {header.const:02x}.")
    elif ck is not None:
        algo = (ck.algo or "checksum").replace("_", " ").upper()
        parts.append(f"Includes a {algo} checksum at {_byte_span(ck)}.")

    ctr = next((f for f in cmd.fields if f.kind == "counter"), None)
    if ctr is not None:
        parts.append(f"Byte {ctr.offset} counts up per message.")

    if cmd.steps:
        parts.append(f"Sent as {1 + len(cmd.steps)} packets per action.")
    return " ".join(parts)


def _format_samples(cmd: Command) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    shown_len = 0
    for item in cmd.samples[:MAX_SAMPLES]:
        label, hex_str = item[0], item[1]
        raw = bytes.fromhex(hex_str.replace(" ", ""))
        truncated = len(raw) > MAX_BYTES
        shown = raw[:MAX_BYTES]
        shown_len = max(shown_len, len(shown))
        rows.append({
            "label": str(label),
            "bytes": [f"{b:02x}" for b in shown],
            "truncated": truncated,
            "total_bytes": len(raw),
        })
    return rows, shown_len


def _lookup_name(vid: int | None, pid: int | None) -> tuple[str | None, str]:
    if vid is None or pid is None:
        return None, ""
    vid_pid = f"{vid:04x}:{pid:04x}"
    try:
        from ..lookup import lookup
        info = lookup(vid, pid, online=False)
        names = [info.get("vendor") or "", info.get("product") or ""]
        label = " ".join(n for n in names if n).strip()
        return vid_pid, label
    except Exception:
        return vid_pid, ""


def summarize_protocol(proto: Protocol, filename: str = "") -> dict[str, Any]:
    """Convert an inferred Protocol into a calm, UI-ready dictionary."""
    vid_pid, device_name = _lookup_name(proto.vid, proto.pid)
    device_name = device_name or getattr(proto, "device_name", "")
    commands: list[dict[str, Any]] = []
    for cmd in proto.commands:
        samples, shown_len = _format_samples(cmd)
        val_offs = [o for o in _value_offsets(cmd) if o < shown_len or shown_len == 0]
        commands.append({
            "name": cmd.name,
            "lines": _describe_command(cmd),
            "note": _command_note(cmd),
            "value_offsets": val_offs,
            "byte_count": shown_len,
            "samples": samples,
            "length": cmd.length,
        })

    device_type = detect_device_type(
        filename=filename,
        command_names=[c.name for c in proto.commands],
        device_name=device_name,
        has_streams=bool(proto.streams),
    )
    return {
        "kind": "protocol",
        **({"capture_warning": proto.capture_warning} if getattr(proto, "capture_warning", "") else {}),
        "filename": filename,
        "vid_pid": vid_pid,
        "device_name": device_name,
        "device_type": device_type,
        "commands": commands,
        "unmatched": list(proto.unmatched),
        "streams_count": len(proto.streams),
        "is_data_device": bool(getattr(proto, "bulk_data", None)) and bool(proto.commands),
        "has_firmware": bool(getattr(proto, "firmware", None)),
        "background_count": len(proto.background),
    }


def summarize_blind(data: dict[str, Any], filename: str = "") -> dict[str, Any]:
    """Convert a blind structural overview (no labels) into the same UI shape."""
    vid_pid, device_name = _lookup_name(data.get("vid"), data.get("pid"))
    groups = data.get("groups") or data.get("device_groups") or []
    commands: list[dict[str, Any]] = []
    for idx, g in enumerate(groups[:8], 1):
        prefix = g.get("prefix") or ""
        varying = list(g.get("varying") or [])
        examples = g.get("examples") or []
        samples: list[dict[str, Any]] = []
        shown_len = 0
        for ex_i, ex_hex in enumerate(examples[:MAX_SAMPLES], 1):
            raw = bytes.fromhex(ex_hex.replace(" ", ""))
            truncated = len(raw) > MAX_BYTES
            shown = raw[:MAX_BYTES]
            shown_len = max(shown_len, len(shown))
            samples.append({
                "label": f"sample {ex_i}",
                "bytes": [f"{b:02x}" for b in shown],
                "truncated": truncated,
                "total_bytes": len(raw),
            })
        val_offs = [o for o in varying if o < shown_len]
        count = g.get("count", 0)
        distinct = g.get("distinct", 0)
        if varying:
            lines = [f"{count} messages ({distinct} distinct).", f"Bytes that vary: {', '.join(str(o) for o in varying[:6])}{'...' if len(varying) > 6 else ''}."]
        else:
            lines = [f"{count} identical messages."]
        note_parts = [g.get("channel", "")]
        if g.get("checksums"):
            algos = ", ".join(c.get("algo", "checksum") for c in g["checksums"])
            note_parts.append(f"Possible checksum: {algos}.")
        if g.get("counters"):
            note_parts.append("Possible rolling counter detected.")
        commands.append({
            "name": f"group {idx}" + (f" ({prefix})" if prefix else ""),
            "lines": lines,
            "note": " ".join(p for p in note_parts if p),
            "value_offsets": val_offs,
            "byte_count": shown_len,
            "samples": samples,
            "length": shown_len,
        })

    device_type = detect_device_type(
        filename=filename,
        command_names=[],
        device_name=device_name,
        has_streams=False,
    )
    return {
        "kind": "blind",
        **({"capture_warning": data["capture_warning"]} if data.get("capture_warning") else {}),
        "filename": filename,
        "vid_pid": vid_pid,
        "device_name": device_name,
        "device_type": device_type,
        "commands": commands,
        "unmatched": [],
        "streams_count": 0,
        "background_count": len(data.get("periodic_polls") or []),
        "hint": "Opened without action labels. Add labels or record live to infer named commands and export a driver.",
    }
