"""Control panel schema inference, packet builder, and standalone control app generator."""
from __future__ import annotations

import inspect
import json
import sys
import re
import time
from typing import Any

from .. import checksums
from ..infer import Command, Protocol
from ..model import split_values
from ..scaffold import _safe_doc
from .diagrams import render_diagram

PALETTE = ["#d98a4a", "#b86f64", "#c4ae70", "#829b7c", "#7595ad"]

DEVICE_TITLES = {
    "fan": "USB Fan / Cooler",
    "lamp": "USB Lamp / RGB Light",
    "mouse": "USB Mouse",
    "headset": "USB Headset",
    "lcd": "USB LCD / Screen",
    "psu": "USB Power Supply",
    "keypad": "USB Macro Keypad",
    "generic": "USB Device",
}

_COLOR_WORDS = ("color", "colour", "rgb", "led", "light", "lighting", "glow", "backlight")
_DISCRETE_WORDS = ("mode", "polling", "rate", "profile", "preset", "effect", "stage", "channel", "zone")
_TOGGLE_WORDS = ("power", "mute", "enable", "toggle", "switch", "active", "standby")


def _clean_num(v: float) -> int | float:
    if abs(v - round(v)) < 1e-6:
        return int(round(v))
    return round(float(v), 3)


def _fmt_num(v: float) -> str:
    n = _clean_num(v)
    return str(n)


def _parse_hex_color(value: Any) -> tuple[int, int, int]:
    if isinstance(value, (list, tuple)) and len(value) == 3:
        rgb = tuple(int(round(float(x))) for x in value)
        if all(0 <= c <= 255 for c in rgb):
            return rgb  # type: ignore[return-value]
        raise ValueError("RGB values must be between 0 and 255.")
    if isinstance(value, str):
        s = value.strip().lstrip("#")
        if re.fullmatch(r"[0-9a-fA-F]{6}", s):
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    raise ValueError("Color must be a 6-digit hex code such as #d98a4a.")


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{r:02x}{g:02x}{b:02x}"


def _active_fields(cmd: Command):
    return [f for f in cmd.fields if f.kind in ("value", "bitfield", "lookup")]


def _value_indices(cmd: Command, values: list[float] | None = None) -> list[int]:
    offs: set[int] = set()
    for f in _active_fields(cmd):
        if f.kind == "value" and f.select is not None and values and f.select < len(values):
            at = f.offset + int(f.stride or 0) * int(round(values[f.select] - float(f.origin or 0)))
            for o in range(at, at + f.width):
                if 0 <= o < cmd.length:
                    offs.add(o)
        else:
            for o in range(f.offset, f.offset + f.width):
                if 0 <= o < cmd.length:
                    offs.add(o)
    return sorted(offs)


def _observed_arg_lists(cmd: Command) -> list[list[float]]:
    out: list[list[float]] = []
    for label, _, _ in cmd.samples:
        _, vals = split_values(label)
        if vals:
            out.append(vals)
    return out


def _observed_single_values(cmd: Command) -> list[int | float]:
    vals: set[float] = set()
    for row in _observed_arg_lists(cmd):
        if row:
            vals.add(float(row[0]))
    for f in _active_fields(cmd):
        if f.table:
            for k in f.table:
                try:
                    vals.add(float(k))
                except (TypeError, ValueError):
                    pass
    return [_clean_num(v) for v in sorted(vals)]


def _is_color_command(cmd: Command) -> tuple[bool, int | None]:
    low = cmd.name.lower()
    active = _active_fields(cmd)
    if cmd.arity == 3:
        if any(w in low for w in _COLOR_WORDS):
            return True, None
        obs = _observed_arg_lists(cmd)
        if active and all(f.width == 1 for f in active) and obs and all(
            len(r) == 3 and all(0 <= x <= 255 for x in r) for r in obs
        ):
            return True, None
    if cmd.arity == 4 and any(w in low for w in _COLOR_WORDS):
        obs = _observed_arg_lists(cmd)
        zone = int(round(obs[0][0])) if obs and len(obs[0]) >= 1 else 0
        return True, zone
    return False, None


def _requirement_note(cmd: Command) -> str:
    if not cmd.requires:
        return ""
    req = cmd.requires[0]
    if isinstance(req, dict) and "state" in req and "value" in req:
        return f"Active in {req['state']} {_fmt_num(float(req['value']))}"
    return ""


def _required_value_for(proto: Protocol, cmd_name: str) -> int | float | None:
    for other in proto.commands:
        for req in other.requires or []:
            if isinstance(req, dict) and req.get("state") == cmd_name and "value" in req:
                return _clean_num(float(req["value"]))
    return None


def _slider_meta(name: str, lo: float, hi: float) -> tuple[str, str, str, int | float]:
    low = name.lower()
    span = hi - lo
    if low == "fan":
        return "Fan speed", "fan", "RPM", 50 if span >= 500 else (10 if span >= 100 else 1)
    if any(w in low for w in ("fan", "rpm", "pump")):
        return name.replace("_", " ").capitalize(), low if low != name.replace("_", " ") else "", "RPM", 50 if span >= 500 else 10
    if any(w in low for w in ("dpi", "cpi", "sensitivity")):
        return "Sensitivity", "dpi", "DPI", 50 if span >= 500 else 10
    if any(w in low for w in ("brightness", "dimmer", "volume", "gain", "sidetone")):
        return name.replace("_", " ").capitalize(), "", "%" if hi <= 100 else "", 1
    if any(w in low for w in ("timeout", "sleep", "delay")):
        return name.replace("_", " ").capitalize(), "", "min", 1
    if any(w in low for w in ("polling", "rate", "freq")):
        return name.replace("_", " ").capitalize(), "", "Hz", 1
    step: int | float = 50 if span >= 1000 else (10 if span >= 200 else 1)
    return name.replace("_", " ").capitalize(), "", "", step


def _pick_presets(obs: list[int | float], lo: int | float, hi: int | float) -> list[int | float]:
    pts = sorted(set(obs) | {lo, hi})
    if len(pts) <= 5:
        return pts
    chosen = [pts[0]]
    inner = pts[1:-1]
    for i in (1, 2, 3):
        idx = int(round(i * (len(inner) - 1) / 4))
        val = inner[max(0, min(len(inner) - 1, idx))]
        if val not in chosen:
            chosen.append(val)
    if pts[-1] not in chosen:
        chosen.append(pts[-1])
    return sorted(chosen)


def _human_label(name: str, fallback_key: str = "") -> str:
    low = name.lower()
    if "polling" in low:
        return "Polling rate"
    if "light" in low:
        return "Lighting"
    if low == "color" or low == "rgb":
        return "Color"
    return (name or fallback_key or "Command").replace("_", " ").capitalize()


def build_control_schema(
    proto: Protocol,
    *,
    device_type: str = "generic",
    device_name: str | None = None,
) -> dict[str, Any]:
    """Generate a structured control panel schema from an inferred Protocol."""
    controls: list[dict[str, Any]] = []
    default_color = "#7595ad" if device_type in ("mouse", "headset", "keypad", "psu", "lcd") else "#d98a4a"

    for cmd in proto.commands:
        active = _active_fields(cmd)
        req_note = _requirement_note(cmd)
        is_color, zone_default = _is_color_command(cmd)

        if is_color:
            low = cmd.name.lower()
            hint = req_note or ("All lighting zones" if "light" in low else "RGB color")
            controls.append({
                "id": cmd.name,
                "command": cmd.name,
                "kind": "color",
                "label": _human_label(cmd.name),
                "key": "",
                "hint": hint,
                "palette": list(PALETTE),
                "default": default_color,
                "zone": zone_default,
                "value_indices": _value_indices(cmd),
            })
            continue

        if cmd.arity == 0 or not active:
            controls.append({
                "id": cmd.name,
                "command": cmd.name,
                "kind": "button",
                "label": _human_label(cmd.name),
                "key": "",
                "hint": req_note or "Trigger command",
                "button_label": "Send",
                "default": None,
                "value_indices": [],
            })
            continue

        if cmd.arity == 1:
            obs = _observed_single_values(cmd)
            f0 = active[0]
            low = cmd.name.lower()

            if set(obs) == {0, 1} and any(w in low for w in _TOGGLE_WORDS):
                controls.append({
                    "id": cmd.name,
                    "command": cmd.name,
                    "kind": "toggle",
                    "label": _human_label(cmd.name),
                    "key": "",
                    "hint": req_note or "On / Off",
                    "default": 1,
                    "value_indices": _value_indices(cmd),
                })
                continue

            is_lookup_enum = (
                f0.kind == "lookup"
                and not f0.stepwise
                and not f0.snap
                and 2 <= len(obs) <= 6
            )
            is_named_enum = (
                2 <= len(obs) <= 6
                and any(w in low for w in _DISCRETE_WORDS)
            )
            if is_lookup_enum or is_named_enum:
                is_hz = "polling" in low or "rate" in low
                options = [
                    {"value": v, "label": f"{_fmt_num(v)} Hz" if is_hz else _fmt_num(v)}
                    for v in obs
                ]
                req_val = _required_value_for(proto, cmd.name)
                default_val = req_val if req_val in obs else obs[-1]
                if is_hz:
                    hint = req_note or "Updates per second"
                elif low == "mode" and device_type == "fan":
                    hint = req_note or "Choose a fan mode"
                else:
                    hint = req_note or f"Choose {cmd.name}"
                controls.append({
                    "id": cmd.name,
                    "command": cmd.name,
                    "kind": "segmented",
                    "label": _human_label(cmd.name),
                    "key": "",
                    "hint": hint,
                    "options": options,
                    "default": default_val,
                    "unit": "Hz" if is_hz else "",
                    "value_indices": _value_indices(cmd),
                })
                continue

            # Continuous slider
            if len(obs) >= 2:
                lo, hi = obs[0], obs[-1]
            elif len(obs) == 1:
                v0 = obs[0]
                lo, hi = (0, max(100, v0 * 2)) if v0 >= 0 else (v0, 0)
            else:
                lo, hi = 0, 100
            if lo == hi:
                hi = lo + 100
            label, key, unit, step = _slider_meta(cmd.name, float(lo), float(hi))
            presets = _pick_presets(obs, lo, hi)
            if len(presets) >= 5:
                default_val = presets[1]
            elif len(presets) >= 3:
                default_val = presets[-2]
            else:
                default_val = presets[-1]
            controls.append({
                "id": cmd.name,
                "command": cmd.name,
                "kind": "slider",
                "label": label,
                "key": key,
                "hint": req_note,
                "min": lo,
                "max": hi,
                "step": step,
                "unit": unit,
                "presets": presets,
                "default": default_val,
                "value_indices": _value_indices(cmd),
            })
            continue

        # Multi-argument fallback button using first observed sample
        obs_rows = _observed_arg_lists(cmd)
        sample_vals = [_clean_num(x) for x in obs_rows[0]] if obs_rows else [0] * cmd.arity
        controls.append({
            "id": cmd.name,
            "command": cmd.name,
            "kind": "button",
            "label": _human_label(cmd.name),
            "key": "",
            "hint": req_note or f"Sample ({', '.join(_fmt_num(x) for x in sample_vals)})",
            "button_label": "Send",
            "default": sample_vals,
            "value_indices": _value_indices(cmd),
        })

    vid_pid = (
        f"{proto.vid:04x}:{proto.pid:04x}"
        if proto.vid is not None and proto.pid is not None
        else None
    )
    title = device_name or DEVICE_TITLES.get(device_type, DEVICE_TITLES["generic"])
    return {
        "device_type": device_type,
        "device_name": title,
        "vid": proto.vid,
        "pid": proto.pid,
        "vid_pid": vid_pid,
        "controls": controls,
    }


def _permission_error_message() -> str:
    if sys.platform.startswith("win"):
        return (
            "Permission denied accessing the USB device on Windows. "
            "Install the WinUSB driver with Zadig (for pyusb), use --backend hidapi (for HID devices), "
            "or enable Dry run."
        )
    return "Permission denied accessing the USB device. Check udev rules or enable Dry run."


def _find_pyusb_device(usb_core: Any, vid: int, pid: int) -> Any:
    try:
        return usb_core.find(idVendor=vid, idProduct=pid)
    except usb_core.NoBackendError as exc:
        backend = None
        try:
            import libusb_package  # type: ignore[import-not-found]
            backend = libusb_package.get_libusb1_backend()
        except ImportError:
            backend = None
        if backend is not None:
            return usb_core.find(idVendor=vid, idProduct=pid, backend=backend)
        if sys.platform.startswith("win"):
            raise RuntimeError(
                "No libusb backend available on Windows. Run: pip install libusb-package "
                "(and install WinUSB via Zadig if needed), or enable Dry run."
            ) from exc
        raise


def _check_device_connected(proto: Protocol) -> bool:
    if proto.vid is None or proto.pid is None:
        return False
    try:
        import usb.core  # type: ignore[import-not-found]
        return _find_pyusb_device(usb.core, proto.vid, proto.pid) is not None
    except Exception:
        return False


def _send_live_usb(proto: Protocol, pairs: list[tuple[Command, bytes]]) -> None:
    if proto.vid is None or proto.pid is None:
        raise RuntimeError(
            "Device VID/PID is unknown in this capture. Use Dry run or export the control app and set VID/PID."
        )
    try:
        import usb.core  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("pyusb is not installed. Install pyusb or enable Dry run.") from exc

    try:
        dev = _find_pyusb_device(usb.core, proto.vid, proto.pid)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"USB backend unavailable ({exc}). Enable Dry run to test packets offline.") from exc

    if dev is None:
        raise RuntimeError(
            f"Device {proto.vid:04x}:{proto.pid:04x} is not connected. Plug it in or enable Dry run."
        )

    try:
        for cfg in dev:
            for intf in cfg:
                try:
                    if dev.is_kernel_driver_active(intf.bInterfaceNumber):
                        dev.detach_kernel_driver(intf.bInterfaceNumber)
                except (NotImplementedError, Exception):
                    pass
    except Exception:
        pass

    try:
        for cmd, pkt in pairs:
            if cmd.xfer_type == 2 and cmd.setup and len(cmd.setup) >= 6:
                s = cmd.setup
                bm_req, b_req = s[0], s[1]
                w_val = s[2] | (s[3] << 8)
                w_idx = s[4] | (s[5] << 8)
                dev.ctrl_transfer(bm_req, b_req, w_val, w_idx, pkt)
            else:
                dev.write(cmd.endpoint, pkt)
            if cmd.wait:
                time.sleep(cmd.wait)
    except PermissionError as exc:
        raise RuntimeError(_permission_error_message()) from exc
    except Exception as exc:
        msg = str(exc)
        if "access denied" in msg.lower() or "permission" in msg.lower():
            raise RuntimeError(_permission_error_message()) from exc
        raise RuntimeError(f"USB transfer failed: {msg}") from exc


class ControlSession:
    """Stateful control panel session for an analyzed Protocol."""

    def __init__(
        self,
        proto: Protocol,
        *,
        device_type: str = "generic",
        device_name: str | None = None,
    ) -> None:
        self.proto = proto
        self.schema = build_control_schema(proto, device_type=device_type, device_name=device_name)
        self._cmd_map: dict[str, Command] = {c.name: c for c in proto.commands}
        self._ctl_map: dict[str, dict[str, Any]] = {c["id"]: c for c in self.schema["controls"]}
        self.values: dict[str, Any] = {c["id"]: c["default"] for c in self.schema["controls"]}
        self.connected = _check_device_connected(proto)
        self.dry_run = not self.connected
        self._seq = 0
        self.last_packet: dict[str, Any] | None = None
        self._init_preview_packet()

    def _init_preview_packet(self) -> None:
        # Build an initial preview packet (purely offline) for the primary numeric control
        # so the footer shows a real packet structure immediately.
        target = next((c for c in self.schema["controls"] if c["kind"] == "slider"), None)
        if target is None and self.schema["controls"]:
            target = self.schema["controls"][0]
        if target is None:
            return
        try:
            pkt, val_idx = self._encode_control(target, self.values[target["id"]], advance_seq=False)
            self.last_packet = {
                "command": target["id"],
                "hex_bytes": [f"{b:02x}" for b in pkt],
                "value_indices": val_idx,
                "packet_hex": pkt.hex(" "),
                "dry_run": self.dry_run,
            }
        except Exception:
            self.last_packet = None

    def _coerce_args(self, ctl: dict[str, Any], value: Any) -> tuple[Any, list[float]]:
        kind = ctl["kind"]
        if kind == "color":
            r, g, b = _parse_hex_color(value)
            norm = _rgb_to_hex(r, g, b)
            args = [float(r), float(g), float(b)]
            if ctl.get("zone") is not None:
                args = [float(ctl["zone"])] + args
            return norm, args
        if kind == "slider":
            v = float(value)
            lo, hi = float(ctl["min"]), float(ctl["max"])
            v = max(lo, min(hi, v))
            n = _clean_num(v)
            return n, [float(n)]
        if kind == "segmented":
            v = float(value)
            allowed = [o["value"] for o in ctl["options"]]
            match = next((a for a in allowed if abs(float(a) - v) < 1e-6), None)
            if match is None:
                raise ValueError(f"Unsupported value {value!r} for {ctl['id']}.")
            return match, [float(match)]
        if kind == "toggle":
            v_int = 1 if bool(value) and str(value).lower() not in ("0", "false", "off") else 0
            return v_int, [float(v_int)]
        if kind == "button":
            if isinstance(value, list):
                return value, [float(x) for x in value]
            if isinstance(ctl.get("default"), list):
                return ctl["default"], [float(x) for x in ctl["default"]]
            return None, []
        raise ValueError(f"Unsupported control kind: {kind}")

    def _encode_control(
        self, ctl: dict[str, Any], value: Any, *, advance_seq: bool = True
    ) -> tuple[bytes, list[int]]:
        cmd = self._cmd_map[ctl["command"]]
        _, args = self._coerce_args(ctl, value)
        pkts = cmd.encode_all(*args, seq=self._seq)
        if advance_seq:
            self._seq += max(1, len(pkts))
        pkt = pkts[-1] if pkts else b""
        return pkt, _value_indices(cmd, args)

    def set_dry_run(self, dry_run: bool) -> dict[str, Any]:
        self.dry_run = bool(dry_run)
        if not self.dry_run:
            self.connected = _check_device_connected(self.proto)
        return self.snapshot()

    def status_text(self) -> str:
        prefix = "Dry run" if self.dry_run else ("Connected" if self.connected else "Live USB")
        parts = [prefix]
        ordered = sorted(self.schema["controls"], key=lambda c: 0 if c["kind"] == "slider" else (1 if c["kind"] == "segmented" else 2))
        for ctl in ordered:
            if len(parts) >= 3:
                break
            val = self.values.get(ctl["id"])
            if val is None:
                continue
            if ctl["kind"] == "slider":
                unit = f" {ctl['unit']}" if ctl.get("unit") else ""
                parts.append(f"{_fmt_num(float(val))}{unit}")
            elif ctl["kind"] == "segmented":
                opt = next((o for o in ctl["options"] if o["value"] == val), None)
                label = opt["label"] if opt else _fmt_num(float(val))
                if ctl.get("unit"):
                    parts.append(label)
                else:
                    parts.append(f"{ctl['label']} {label}")
        return " · ".join(parts)

    def send(self, command_name: str, value: Any, *, dry_run: bool | None = None) -> dict[str, Any]:
        if command_name not in self._ctl_map:
            raise ValueError(f"Unknown control command: {command_name!r}")
        ctl = self._ctl_map[command_name]
        cmd = self._cmd_map[ctl["command"]]
        norm_val, args = self._coerce_args(ctl, value)
        effective_dry = self.dry_run if dry_run is None else bool(dry_run)
        self.dry_run = effective_dry

        to_send: list[tuple[Command, bytes]] = []
        # Honor inferred state prerequisites (e.g. color requires mode 3)
        for req in cmd.requires or []:
            if isinstance(req, dict) and req.get("state") in self._ctl_map and "value" in req:
                st_name = req["state"]
                req_val = _clean_num(float(req["value"]))
                if self.values.get(st_name) != req_val:
                    st_cmd = self._cmd_map[st_name]
                    st_pkts = st_cmd.encode_all(float(req_val), seq=self._seq)
                    self._seq += max(1, len(st_pkts))
                    for step_cmd, p in zip([st_cmd, *st_cmd.steps], st_pkts):
                        to_send.append((step_cmd, p))
                    self.values[st_name] = req_val

        pkts = cmd.encode_all(*args, seq=self._seq)
        self._seq += max(1, len(pkts))
        for step_cmd, p in zip([cmd, *cmd.steps], pkts):
            to_send.append((step_cmd, p))

        main_pkt = pkts[-1] if pkts else b""
        val_idx = _value_indices(cmd, args)
        hex_bytes = [f"{b:02x}" for b in main_pkt]
        packet_hex = main_pkt.hex(" ")

        self.values[command_name] = norm_val
        self.last_packet = {
            "command": command_name,
            "hex_bytes": hex_bytes,
            "value_indices": val_idx,
            "packet_hex": packet_hex,
            "dry_run": effective_dry,
        }

        if not effective_dry:
            try:
                _send_live_usb(self.proto, to_send)
                self.connected = True
            except RuntimeError as exc:
                self.connected = False
                return {
                    "ok": False,
                    "dry_run": False,
                    "connected": False,
                    "error": str(exc),
                    "hex_bytes": hex_bytes,
                    "value_indices": val_idx,
                    "packet_hex": packet_hex,
                    "status_text": self.status_text(),
                    "values": dict(self.values),
                    "last_packet": dict(self.last_packet),
                }

        return {
            "ok": True,
            "dry_run": effective_dry,
            "connected": self.connected,
            "hex_bytes": hex_bytes,
            "value_indices": val_idx,
            "packet_hex": packet_hex,
            "status_text": self.status_text(),
            "values": dict(self.values),
            "last_packet": dict(self.last_packet),
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            **self.schema,
            "values": dict(self.values),
            "dry_run": self.dry_run,
            "connected": self.connected,
            "last_packet": dict(self.last_packet) if self.last_packet else None,
            "status_text": self.status_text(),
        }


def _command_spec(cmd: Command) -> dict[str, Any]:
    setup = None
    if cmd.setup and len(cmd.setup) >= 6:
        s = cmd.setup
        setup = [s[0], s[1], s[2] | (s[3] << 8), s[4] | (s[5] << 8)]
    fields = []
    for f in cmd.fields:
        if f.kind not in ("value", "bitfield", "lookup", "counter", "checksum"):
            continue
        fd: dict[str, Any] = {
            "kind": f.kind,
            "offset": f.offset,
            "width": f.width,
            "endian": f.endian,
            "index": f.index,
            "scale": f.scale,
            "bias": f.bias,
            "table": {str(k): v for k, v in f.table.items()} if f.table else None,
            "step": f.step,
            "algo": f.algo,
            "covers": list(f.covers) if f.covers else None,
            "bit_offset": f.bit_offset,
            "bit_width": f.bit_width,
            "source": f.source,
        }
        if f.pow2:
            fd["pow2"] = True
        if f.other is not None:
            fd["other"] = f.other
        if f.stepwise:
            fd["stepwise"] = True
        if f.snap:
            fd["snap"] = f.snap
        if f.cap is not None:
            fd["cap"] = f.cap
        if f.wrap:
            fd["wrap"] = list(f.wrap)
        if f.select is not None:
            fd["select"] = f.select
            fd["stride"] = f.stride
            fd["origin"] = f.origin
        fields.append(fd)
    return {
        "template": cmd.template().hex(),
        "endpoint": cmd.endpoint,
        "xfer_type": cmd.xfer_type,
        "setup": setup,
        "length": cmd.length,
        "fields": fields,
        "skip_zero": bool(cmd.skip_zero),
        "wait": cmd.wait,
        "requires": [
            {"state": r["state"], "value": _clean_num(float(r["value"]))}
            for r in (cmd.requires or [])
            if isinstance(r, dict) and "state" in r and "value" in r
        ],
        "steps": [_command_spec(st) for st in cmd.steps],
    }


def _safe_json_for_python(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")


_STANDALONE_HTML = r"""<!doctype html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="usb-rea-token" content="__TOKEN__">
<title>__TITLE__</title>
<style>
:root {
  --bg: #F6F1E7; --ink: #231F1B; --muted: #6E655B; --subtle: #8C8276;
  --hair: #B8AE9E; --faint: #D9CEBC; --border: #E5DCCB; --border-strong: #C9BDAA;
  --input-bg: #FBF8F1; --input-border: #D9CEBC;
  --byte: #6E655B; --byte-hi-bg: #E6D8BE; --byte-hi-ink: #231F1B;
  --track: #D8CBB4; --selected: #231F1B; --selected-ink: #F6F1E7; --preset: #564D43;
  --accent: #6F8058;
  --sans: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  --mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
[data-theme="dark"] {
  --bg: #181613; --ink: #F5F0E6; --muted: #BEB5A8; --subtle: #9E9588;
  --hair: #6E6559; --faint: #3A342C; --border: #2D2821; --border-strong: #4A4236;
  --input-bg: #201D18; --input-border: #3B342A;
  --byte: #C2B9AC; --byte-hi-bg: #6A5335; --byte-hi-ink: #FFFDF8;
  --track: #5A4F40; --selected: #F5F0E6; --selected-ink: #181613; --preset: #D8CFC0;
  --accent: #B4C69A;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { height: 100%; background: var(--bg); color: var(--ink); font-family: var(--sans); -webkit-font-smoothing: antialiased; }
.shell { display: flex; flex-direction: column; height: 100vh; }
.top {
  height: 60px; flex: 0 0 60px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 28px; border-bottom: 1px solid var(--border);
}
.brand { font-size: 16px; font-weight: 600; letter-spacing: -0.02em; }
.theme-btn {
  width: 34px; height: 34px; border: 0; background: transparent; color: var(--muted);
  cursor: pointer; display: inline-flex; align-items: center; justify-content: center;
}
.theme-btn:hover { color: var(--ink); }
.theme-btn svg { width: 17px; height: 17px; }
.workspace { flex: 1; display: flex; min-height: 0; }
.drafting {
  flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
  padding: 24px; border-right: 1px solid var(--border); min-width: 0;
}
.diagram-wrap { width: min(460px, 78%); }
.diagram-wrap svg { width: 100%; height: auto; display: block; }
.diagram-caption { text-align: center; margin-top: 8px; }
.diagram-caption .device { font-size: 18px; font-weight: 500; letter-spacing: -0.015em; }
.diagram-caption .capture { font-size: 14px; color: var(--muted); margin-top: 7px; }
.status-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--accent); margin-right: 8px; vertical-align: 1px; }
.status-dot.dry { background: var(--subtle); }
.pane { flex: 0 0 544px; width: 544px; display: flex; flex-direction: column; min-height: 0; }
.pane-scroll { flex: 1; overflow-y: auto; padding: 38px 44px 12px 48px; }
.results-head { padding-bottom: 20px; border-bottom: 1px solid var(--border); }
.results-head h1 { font-size: 28px; font-weight: 500; letter-spacing: -0.025em; }
.results-head p { font-size: 13.5px; color: var(--muted); margin-top: 6px; }
.ctl { padding: 26px 0 28px; border-bottom: 1px solid var(--border); }
.ctl:last-child { border-bottom: none; }
.ctl-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 16px; }
.ctl-name { font-size: 18px; font-weight: 450; letter-spacing: -0.018em; }
.ctl-key { margin-left: 10px; font-family: var(--mono); font-size: 12px; color: var(--subtle); }
.readout { font-family: var(--mono); font-size: 17px; font-weight: 500; font-variant-numeric: tabular-nums; }
.quiet { font-size: 12.5px; color: var(--muted); }
.segments { display: flex; width: 100%; border: 1px solid var(--input-border); background: var(--input-bg); padding: 3px; gap: 3px; height: 42px; }
.segments button { flex: 1; border: 0; background: transparent; color: var(--muted); font: 450 13.5px var(--mono); cursor: pointer; }
.segments button.active { background: var(--selected); color: var(--selected-ink); font-weight: 500; }
.slider { position: relative; height: 22px; margin: 0 2px; cursor: pointer; touch-action: none; }
.slider-track { position: absolute; left: 0; right: 0; top: 10px; height: 3px; background: var(--track); border-radius: 2px; }
.slider-fill { position: absolute; left: 0; top: 0; bottom: 0; background: var(--ink); border-radius: 2px; }
.slider-tick { position: absolute; top: 7px; width: 1px; height: 9px; background: var(--hair); transform: translateX(-.5px); }
.slider-thumb { position: absolute; top: 2px; width: 19px; height: 19px; border-radius: 50%; background: var(--input-bg); border: 2px solid var(--ink); transform: translateX(-50%); z-index: 2; }
.presets { position: relative; height: 25px; margin: 5px 2px 0; }
.preset { position: absolute; top: 0; transform: translateX(-50%); border: none; background: transparent; padding: 5px 0 0; font: 12px/16px var(--mono); color: var(--preset); cursor: pointer; }
.preset.active { color: var(--ink); font-weight: 600; }
.preset.first { transform: none; }
.preset.last { transform: translateX(-100%); }
.colors { display: flex; align-items: center; justify-content: space-between; min-height: 36px; }
.swatches { display: flex; align-items: center; gap: 13px; padding-left: 4px; }
.swatch { width: 27px; height: 27px; border-radius: 50%; border: 1px solid rgba(128,128,128,.25); cursor: pointer; padding: 0; }
.swatch.active { outline: 1.5px solid var(--ink); outline-offset: 3px; }
.hex-input { width: 92px; height: 34px; padding: 0 11px; border: 1px solid var(--input-border); background: var(--input-bg); color: var(--ink); font: 13px var(--mono); text-align: center; }
.action-btn { height: 38px; padding: 0 16px; border: 1px solid var(--input-border); background: var(--input-bg); color: var(--ink); font: 450 13.5px var(--sans); cursor: pointer; }
.panel-footer { margin: 0 44px 0 48px; padding: 18px 0 30px; border-top: 1px solid var(--border); }
.packet { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; font-size: 12px; color: var(--muted); margin-bottom: 18px; }
.packet-bytes { display: inline-flex; align-items: center; font: 12px var(--mono); color: var(--byte); }
.packet-bytes span { display: inline-block; padding: 3px 3.3px; line-height: 15px; }
.packet-bytes span.v { color: var(--byte-hi-ink); background: var(--byte-hi-bg); font-weight: 600; }
.err { font-size: 12.5px; color: #c76e5c; margin-bottom: 12px; }
.footer-actions { display: flex; align-items: center; justify-content: space-between; }
.dry { display: inline-flex; align-items: center; gap: 10px; border: 0; background: none; color: var(--muted); font: 13.5px var(--sans); cursor: pointer; }
.toggle { position: relative; width: 32px; height: 18px; border: 1px solid var(--border-strong); border-radius: 20px; display: inline-block; }
.toggle::after { content: ""; position: absolute; top: 3px; left: 3px; width: 10px; height: 10px; border-radius: 50%; background: var(--muted); transition: left .12s; }
.toggle.on { background: var(--ink); border-color: var(--ink); }
.toggle.on::after { left: 17px; background: var(--bg); }
@media (max-width: 960px) {
  .workspace { flex-direction: column; }
  .drafting { border-right: none; border-bottom: 1px solid var(--border); }
  .pane { width: 100%; flex: 1; }
}
</style>
</head>
<body>
<div class="shell">
  <header class="top">
    <div class="brand" id="brand"></div>
    <button type="button" class="theme-btn" id="theme-btn" title="Switch theme"></button>
  </header>
  <main class="workspace">
    <section class="drafting">
      <div class="diagram-wrap" id="diagram"></div>
      <div class="diagram-caption">
        <div class="device" id="dev-name"></div>
        <div class="capture"><span class="status-dot" id="status-dot"></span><span id="status-text"></span></div>
      </div>
    </section>
    <section class="pane">
      <div class="pane-scroll">
        <div class="results-head">
          <h1>Control panel</h1>
          <p id="subtitle"></p>
        </div>
        <div id="controls"></div>
      </div>
      <footer class="panel-footer">
        <div class="err" id="err" style="display:none"></div>
        <div class="packet"><span>Last packet sent:</span><span class="packet-bytes" id="packet-bytes"></span></div>
        <div class="footer-actions">
          <span class="quiet" id="vid-pid"></span>
          <button type="button" class="dry" id="dry-btn" role="switch" aria-checked="true"><span class="toggle on" id="dry-toggle"></span>Dry run</button>
        </div>
      </footer>
    </section>
  </main>
</div>
<script>
(function () {
  "use strict";
  const TOKEN = (document.querySelector('meta[name="usb-rea-token"]') || {}).content || "";
  const MOON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>';
  const SUN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.42 1.42M17.66 17.66l1.42 1.42M2 12h2M20 12h2M4.93 19.07l1.42-1.42M17.66 6.34l1.42-1.42"/></svg>';
  let state = null;
  let errText = "";

  function setTheme(t) {
    document.documentElement.dataset.theme = t;
    document.getElementById("theme-btn").innerHTML = t === "dark" ? SUN : MOON;
  }
  document.getElementById("theme-btn").addEventListener("click", function () {
    setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  });
  setTheme("dark");

  async function api(path, body) {
    const res = await fetch(path, body ? {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-USB-REA-Token": TOKEN },
      body: JSON.stringify(body)
    } : {});
    return await res.json();
  }

  function applyColorTint(hex) {
    if (!hex) return;
    const svg = document.querySelector("#diagram svg");
    if (!svg) return;
    svg.querySelectorAll('[r="135.8"]').forEach(el => { el.setAttribute("stroke", hex); el.setAttribute("stroke-width", "1.5"); });
    svg.querySelectorAll('circle[cx="334.0"][cy="534.0"]').forEach(el => el.setAttribute("fill", hex));
    svg.querySelectorAll('rect[x="295.0"][y="283.0"]').forEach(el => el.setAttribute("fill", hex));
  }

  function renderPacket(pkt) {
    const el = document.getElementById("packet-bytes");
    el.textContent = "";
    if (!pkt || !pkt.hex_bytes) return;
    const hi = new Set(pkt.value_indices || []);
    pkt.hex_bytes.forEach((b, i) => {
      const s = document.createElement("span");
      s.textContent = b;
      if (hi.has(i)) s.className = "v";
      el.appendChild(s);
    });
  }

  async function sendValue(cmd, val) {
    errText = "";
    const data = await api("/api/send", { command: cmd, value: val, dry_run: state.dry_run });
    if (!data.ok && data.error) errText = data.error;
    state.values = data.values || state.values;
    state.last_packet = data.last_packet || state.last_packet;
    state.status_text = data.status_text || state.status_text;
    state.connected = !!data.connected;
    render();
  }

  function render() {
    document.getElementById("brand").textContent = state.device_name || "Control panel";
    document.getElementById("dev-name").textContent = state.device_name || "USB Device";
    document.getElementById("status-text").textContent = state.status_text || "";
    document.getElementById("status-dot").className = "status-dot" + (state.dry_run ? " dry" : "");
    document.getElementById("subtitle").textContent = "Generated from inferred commands · " + (state.dry_run ? "Dry run" : "Live USB");
    document.getElementById("vid-pid").textContent = state.vid_pid ? ("VID:PID " + state.vid_pid) : "";
    const dryBtn = document.getElementById("dry-btn");
    dryBtn.setAttribute("aria-checked", String(!!state.dry_run));
    document.getElementById("dry-toggle").className = "toggle" + (state.dry_run ? " on" : "");
    const errEl = document.getElementById("err");
    errEl.style.display = errText ? "block" : "none";
    errEl.textContent = errText;
    renderPacket(state.last_packet);

    const wrap = document.getElementById("controls");
    wrap.textContent = "";
    let activeHex = "";
    (state.controls || []).forEach(ctl => {
      const sec = document.createElement("section");
      sec.className = "ctl";
      const head = document.createElement("div");
      head.className = "ctl-head";
      const left = document.createElement("div");
      const name = document.createElement("span");
      name.className = "ctl-name";
      name.textContent = ctl.label;
      left.appendChild(name);
      if (ctl.key) {
        const k = document.createElement("span");
        k.className = "ctl-key";
        k.textContent = ctl.key;
        left.appendChild(k);
      }
      head.appendChild(left);
      const val = state.values[ctl.id];
      if (ctl.kind === "slider") {
        const r = document.createElement("span");
        r.className = "readout";
        r.textContent = val + (ctl.unit ? " " + ctl.unit : "");
        head.appendChild(r);
      } else if (ctl.hint) {
        const q = document.createElement("span");
        q.className = "quiet";
        q.textContent = ctl.hint;
        head.appendChild(q);
      }
      sec.appendChild(head);

      if (ctl.kind === "segmented") {
        const seg = document.createElement("div");
        seg.className = "segments";
        ctl.options.forEach(opt => {
          const b = document.createElement("button");
          b.type = "button";
          b.textContent = opt.label;
          if (opt.value === val) b.className = "active";
          b.addEventListener("click", () => sendValue(ctl.id, opt.value));
          seg.appendChild(b);
        });
        sec.appendChild(seg);
      } else if (ctl.kind === "slider") {
        const lo = Number(ctl.min), hi = Number(ctl.max), step = Number(ctl.step || 1);
        const pct = v => ((v - lo) / (hi - lo)) * 100;
        const sl = document.createElement("div");
        sl.className = "slider";
        sl.tabIndex = 0;
        const tr = document.createElement("div");
        tr.className = "slider-track";
        const fl = document.createElement("div");
        fl.className = "slider-fill";
        fl.style.width = pct(val) + "%";
        tr.appendChild(fl);
        sl.appendChild(tr);
        (ctl.presets || []).forEach(t => {
          const tk = document.createElement("span");
          tk.className = "slider-tick";
          tk.style.left = pct(t) + "%";
          sl.appendChild(tk);
        });
        const th = document.createElement("div");
        th.className = "slider-thumb";
        th.style.left = pct(val) + "%";
        sl.appendChild(th);
        const pickAt = clientX => {
          const rect = sl.getBoundingClientRect();
          const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
          const raw = lo + ratio * (hi - lo);
          return Math.max(lo, Math.min(hi, Math.round(raw / step) * step));
        };
        sl.addEventListener("pointerdown", e => {
          const v = pickAt(e.clientX);
          sendValue(ctl.id, v);
        });
        sec.appendChild(sl);
        const pre = document.createElement("div");
        pre.className = "presets";
        (ctl.presets || []).forEach((t, idx, arr) => {
          const pb = document.createElement("button");
          pb.type = "button";
          pb.className = "preset" + (idx === 0 ? " first" : "") + (idx === arr.length - 1 ? " last" : "") + (t === val ? " active" : "");
          pb.style.left = pct(t) + "%";
          pb.textContent = String(t);
          pb.addEventListener("click", () => sendValue(ctl.id, t));
          pre.appendChild(pb);
        });
        sec.appendChild(pre);
      } else if (ctl.kind === "color") {
        activeHex = String(val || "#d98a4a");
        const row = document.createElement("div");
        row.className = "colors";
        const sw = document.createElement("div");
        sw.className = "swatches";
        (ctl.palette || []).forEach(c => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "swatch" + (c.toLowerCase() === activeHex.toLowerCase() ? " active" : "");
          b.style.background = c;
          b.addEventListener("click", () => sendValue(ctl.id, c));
          sw.appendChild(b);
        });
        const inp = document.createElement("input");
        inp.type = "text";
        inp.className = "hex-input";
        inp.value = activeHex;
        inp.addEventListener("change", () => sendValue(ctl.id, inp.value));
        row.appendChild(sw);
        row.appendChild(inp);
        sec.appendChild(row);
      } else if (ctl.kind === "toggle") {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "dry";
        const tg = document.createElement("span");
        tg.className = "toggle" + (val ? " on" : "");
        btn.appendChild(tg);
        btn.appendChild(document.createTextNode(val ? "On" : "Off"));
        btn.addEventListener("click", () => sendValue(ctl.id, val ? 0 : 1));
        sec.appendChild(btn);
      } else {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "action-btn";
        btn.textContent = ctl.button_label || "Send";
        btn.addEventListener("click", () => sendValue(ctl.id, val));
        sec.appendChild(btn);
      }
      wrap.appendChild(sec);
    });
    if (activeHex) applyColorTint(activeHex);
  }

  document.getElementById("dry-btn").addEventListener("click", async function () {
    errText = "";
    state = await api("/api/dry-run", { dry_run: !state.dry_run });
    render();
  });

  api("/api/state").then(data => {
    state = data;
    document.getElementById("diagram").innerHTML = state.device_svg || "";
    render();
  });
})();
</script>
</body>
</html>
"""


_STANDALONE_TEMPLATE = '''"""Standalone local control panel for {title_doc} ({ids}).

Generated by usb-rea from captured traffic.
Review before use: sending commands to hardware is at your own risk.
"""
from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
import webbrowser

VID = {vid}
PID = {pid}
BACKEND = {backend!r}

# ---- checksums (copied from usb_rea.checksums) ----
{checksums}
# ---- packet encoder ----
def _put(b, off, width, endian, v):
    v &= (1 << (8 * width)) - 1
    b[off:off + width] = v.to_bytes(width, "little" if endian == "le" else "big")


def _counter_val(seq, step, bias, wrap):
    v = int(round((bias or 0) + seq * (step or 1)))
    if wrap:
        lo, hi = wrap
        return lo + ((v - lo) % (hi - lo + 1))
    return v


def _nearest(table, v):
    k = min(table, key=lambda x: (abs(float(x) - v), float(x)))
    return table[k]


def _snap(v, known, way):
    if way == "up":
        return next((b for b in known if b >= v), known[-1])
    return next((b for b in reversed(known) if b <= v), known[0])


def encode(spec, values, seq=0, prev=()):
    b = bytearray.fromhex(spec["template"])
    for f in spec["fields"]:
        kind, off, w, end = f["kind"], f["offset"], f["width"], f["endian"]
        if kind == "value" and f.get("pow2"):
            _put(b, off, w, end, 1 << int(round(values[f["index"]] * f["scale"] + f["bias"] + 1e-9)))
        elif kind == "value" and f.get("select") is not None:
            at = off + f["stride"] * int(round(values[f["select"]] - f["origin"]))
            _put(b, at, w, end, int(round(values[f["index"]] * f["scale"] + f["bias"] + 1e-9)))
        elif kind == "value" and f.get("table") and str(float(values[f["index"]])) in f["table"]:
            _put(b, off, w, end, f["table"][str(float(values[f["index"]]))])
        elif kind == "value":
            raw = int(round(values[f["index"]] * f["scale"] + f["bias"] + 1e-9))
            _put(b, off, w, end, raw if f.get("cap") is None else min(raw, f["cap"]))
        elif kind == "bitfield":
            bo, bw = f["bit_offset"], f["bit_width"]
            v = int(round(values[f["index"]] * f["scale"] + f["bias"] + 1e-9)) & ((1 << bw) - 1)
            order = "little" if end == "le" else "big"
            span = int.from_bytes(b[off:off + w], order)
            mask = ((1 << bw) - 1) << bo
            span = (span & ~mask) | (v << bo)
            b[off:off + w] = span.to_bytes(w, order)
        elif kind == "lookup":
            tbl = {{float(k): v for k, v in (f.get("table") or {{}}).items()}}
            val = float(values[f["index"]])
            if f.get("stepwise"):
                _put(b, off, w, end, _nearest(tbl, val))
            elif f.get("snap"):
                _put(b, off, w, end, _snap(val, sorted(set(tbl.values())), f["snap"]))
            elif f.get("other") is not None:
                _put(b, off, w, end, tbl.get(val, f["other"]))
            else:
                _put(b, off, w, end, tbl[val])
        elif kind == "counter":
            _put(b, off, w, end, _counter_val(seq, f.get("step"), f.get("bias"), f.get("wrap")))
    for f in spec["fields"]:
        if f["kind"] == "checksum":
            src = b if f.get("source") is None else prev[f["source"]]
            cov = tuple(f["covers"])
            data = src[cov[0]:cov[1]] if f.get("source") is not None else covered(src, cov, f["offset"], f["width"])
            _put(b, f["offset"], f["width"], f["endian"], compute(f["algo"], data))
    return bytes(b)


def encode_all(spec, values, seq=0):
    out = []
    for i, s in enumerate([spec, *spec.get("steps", [])]):
        if s.get("skip_zero") and values and values[0] == 0:
            continue
        out.append((s, encode(s, values, seq=seq + i, prev=out)))
    return out


SCHEMA = json.loads({schema_json})
SPECS = json.loads({specs_json})
DEVICE_SVG = json.loads({svg_json})
HTML_TEMPLATE = json.loads({html_json})


def _parse_hex_color(value):
    if isinstance(value, (list, tuple)) and len(value) == 3:
        rgb = tuple(int(round(float(x))) for x in value)
        if all(0 <= c <= 255 for c in rgb):
            return rgb
        raise ValueError("RGB values must be between 0 and 255.")
    if isinstance(value, str):
        s = value.strip().lstrip("#")
        if re.fullmatch(r"[0-9a-fA-F]{{6}}", s):
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    raise ValueError("Color must be a 6-digit hex code such as #d98a4a.")


class PanelState:
    def __init__(self):
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.seq = 0
        self.dry_run = True
        self.connected = False
        self.values = {{c["id"]: c["default"] for c in SCHEMA["controls"]}}
        self.ctl_map = {{c["id"]: c for c in SCHEMA["controls"]}}
        self.last_packet = None
        if SCHEMA["controls"]:
            first = next((c for c in SCHEMA["controls"] if c["kind"] == "slider"), SCHEMA["controls"][0])
            try:
                _, args = self._coerce(first, self.values[first["id"]])
                pairs = encode_all(SPECS[first["command"]], args, seq=0)
                pkt = pairs[-1][1] if pairs else b""
                self.last_packet = {{
                    "command": first["id"],
                    "hex_bytes": [f"{{x:02x}}" for x in pkt],
                    "value_indices": first.get("value_indices", []),
                    "packet_hex": pkt.hex(" "),
                    "dry_run": True,
                }}
            except Exception:
                pass

    def _coerce(self, ctl, value):
        kind = ctl["kind"]
        if kind == "color":
            r, g, b = _parse_hex_color(value)
            args = [float(r), float(g), float(b)]
            if ctl.get("zone") is not None:
                args = [float(ctl["zone"])] + args
            return f"#{{r:02x}}{{g:02x}}{{b:02x}}", args
        if kind == "slider":
            v = max(float(ctl["min"]), min(float(ctl["max"]), float(value)))
            n = int(round(v)) if abs(v - round(v)) < 1e-6 else round(v, 3)
            return n, [float(n)]
        if kind == "segmented":
            v = float(value)
            for opt in ctl["options"]:
                if abs(float(opt["value"]) - v) < 1e-6:
                    return opt["value"], [float(opt["value"])]
            raise ValueError("Unsupported option value.")
        if kind == "toggle":
            v = 1 if bool(value) and str(value).lower() not in ("0", "false", "off") else 0
            return v, [float(v)]
        if isinstance(value, list):
            return value, [float(x) for x in value]
        return None, []

    def status_text(self):
        prefix = "Dry run" if self.dry_run else ("Connected" if self.connected else "Live USB")
        parts = [prefix]
        ordered = sorted(SCHEMA["controls"], key=lambda x: 0 if x["kind"] == "slider" else (1 if x["kind"] == "segmented" else 2))
        for c in ordered:
            if len(parts) >= 3:
                break
            v = self.values.get(c["id"])
            if v is None:
                continue
            if c["kind"] == "slider":
                u = (" " + c["unit"]) if c.get("unit") else ""
                parts.append(f"{{v}}{{u}}")
            elif c["kind"] == "segmented":
                opt = next((o for o in c["options"] if o["value"] == v), None)
                lbl = opt["label"] if opt else str(v)
                parts.append(lbl if c.get("unit") else f"{{c['label']}} {{lbl}}")
        return " \u00b7 ".join(parts)

    def _send_usb(self, pairs):
        if VID is None or PID is None:
            raise RuntimeError("Set VID and PID at the top of this script to send live USB packets.")
        if BACKEND == "hidapi":
            try:
                import hid
            except ImportError as exc:
                raise RuntimeError("hidapi is not installed. Run: pip install hidapi") from exc
            dev = hid.device()
            try:
                dev.open(VID, PID)
            except OSError as exc:
                raise RuntimeError(f"HID device {{VID:04x}}:{{PID:04x}} not found. Plug it in or enable Dry run.") from exc
            try:
                for spec, pkt in pairs:
                    raw = bytes(pkt)
                    if spec.get("xfer_type") == 2 and spec.get("setup"):
                        bm, req, wv, wi = spec["setup"]
                        if (bm & 0x7F) == 0x21 and req == 0x09:
                            rtype, rid = (wv >> 8) & 0xFF, wv & 0xFF
                            payload = raw if (raw and raw[0] == rid) else bytes([rid]) + raw
                            if rtype == 3:
                                dev.send_feature_report(payload)
                            else:
                                dev.write(payload)
                        else:
                            raise RuntimeError("Non-HID control transfer is not supported by hidapi; use --backend pyusb.")
                    else:
                        payload = raw if (raw and raw[0] == 0) else bytes([0]) + raw
                        dev.write(payload)
                    if spec.get("wait"):
                        time.sleep(spec["wait"])
            finally:
                dev.close()
            return
        try:
            import usb.core
        except ImportError as exc:
            raise RuntimeError("pyusb is not installed. Run: pip install pyusb") from exc
        try:
            dev = usb.core.find(idVendor=VID, idProduct=PID)
        except usb.core.NoBackendError as exc:
            backend = None
            try:
                import libusb_package
                backend = libusb_package.get_libusb1_backend()
            except ImportError:
                backend = None
            if backend is not None:
                dev = usb.core.find(idVendor=VID, idProduct=PID, backend=backend)
            elif sys.platform.startswith("win"):
                raise RuntimeError(
                    "No libusb backend available on Windows. Run: pip install libusb-package "
                    "(and install WinUSB via Zadig if needed), or enable Dry run."
                ) from exc
            else:
                raise
        if dev is None:
            raise RuntimeError(f"Device {{VID:04x}}:{{PID:04x}} not found. Plug it in or enable Dry run.")
        for spec, pkt in pairs:
            if spec.get("xfer_type") == 2 and spec.get("setup"):
                s = spec["setup"]
                dev.ctrl_transfer(s[0], s[1], s[2], s[3], pkt)
            else:
                dev.write(spec["endpoint"], pkt)
            if spec.get("wait"):
                time.sleep(spec["wait"])

    def send(self, command, value, dry_run=None):
        with self.lock:
            if command not in self.ctl_map:
                raise ValueError("Unknown command.")
            ctl = self.ctl_map[command]
            spec = SPECS[ctl["command"]]
            norm, args = self._coerce(ctl, value)
            eff_dry = self.dry_run if dry_run is None else bool(dry_run)
            self.dry_run = eff_dry
            pairs = []
            for req in spec.get("requires", []):
                st = req["state"]
                if st in self.ctl_map and self.values.get(st) != req["value"]:
                    st_pairs = encode_all(SPECS[st], [float(req["value"])], seq=self.seq)
                    self.seq += max(1, len(st_pairs))
                    pairs.extend(st_pairs)
                    self.values[st] = req["value"]
            cmd_pairs = encode_all(spec, args, seq=self.seq)
            self.seq += max(1, len(cmd_pairs))
            pairs.extend(cmd_pairs)
            pkt = cmd_pairs[-1][1] if cmd_pairs else b""
            self.values[command] = norm
            self.last_packet = {{
                "command": command,
                "hex_bytes": [f"{{x:02x}}" for x in pkt],
                "value_indices": ctl.get("value_indices", []),
                "packet_hex": pkt.hex(" "),
                "dry_run": eff_dry,
            }}
            if not eff_dry:
                try:
                    self._send_usb(pairs)
                    self.connected = True
                except Exception as exc:
                    self.connected = False
                    return {{
                        "ok": False, "error": str(exc), "dry_run": False, "connected": False,
                        "values": dict(self.values), "last_packet": dict(self.last_packet),
                        "status_text": self.status_text(),
                    }}
            return {{
                "ok": True, "dry_run": eff_dry, "connected": self.connected,
                "values": dict(self.values), "last_packet": dict(self.last_packet),
                "status_text": self.status_text(),
            }}

    def snapshot(self):
        with self.lock:
            return {{
                **SCHEMA,
                "device_svg": DEVICE_SVG,
                "values": dict(self.values),
                "dry_run": self.dry_run,
                "connected": self.connected,
                "last_packet": dict(self.last_packet) if self.last_packet else None,
                "status_text": self.status_text(),
            }}


def serve(port=8766, open_browser=True):
    state = PanelState()
    allowed_hosts = {{"127.0.0.1", "localhost", "[::1]"}}

    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, fmt, *args):
            return

        def _check_host(self):
            raw_host = (self.headers.get("Host") or "").strip().lower()
            if raw_host.startswith("["):
                host = raw_host.split("]", 1)[0] + "]"
            else:
                host = raw_host.split(":", 1)[0]
            if not raw_host or host not in allowed_hosts:
                self._send_json(HTTPStatus.FORBIDDEN, {{"error": "Forbidden host."}})
                return False
            return True

        def _check_csrf(self):
            sent = self.headers.get("X-USB-REA-Token") or ""
            try:
                ok = bool(sent) and secrets.compare_digest(
                    sent.encode("utf-8", "surrogateescape"), state.token.encode("utf-8")
                )
            except Exception:
                ok = False
            if not ok:
                self._send_json(HTTPStatus.FORBIDDEN, {{"error": "Missing or invalid token."}})
                return False
            return True

        def _security_headers(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
            )

        def _send_json(self, code, data):
            raw = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self._security_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if not self._check_host():
                return
            path = urllib.parse.urlsplit(self.path).path
            if path in ("/", "/index.html"):
                html = HTML_TEMPLATE.replace("__TOKEN__", state.token).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self._security_headers()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
            elif path == "/api/state":
                self._send_json(HTTPStatus.OK, state.snapshot())
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {{"error": "Not found."}})

        def do_POST(self):
            if not self._check_host() or not self._check_csrf():
                return
            if self.headers.get("Transfer-Encoding") is not None:
                self.close_connection = True
                self._send_json(HTTPStatus.BAD_REQUEST, {{"error": "Transfer-Encoding is not supported."}})
                return
            raw_length = (self.headers.get("Content-Length") or "0").strip()
            if not raw_length.isdigit():
                self.close_connection = True
                self._send_json(HTTPStatus.BAD_REQUEST, {{"error": "Invalid Content-Length."}})
                return
            length = int(raw_length)
            if length > 65536:
                self.close_connection = True
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {{"error": "Request body too large."}})
                return
            raw = self.rfile.read(length) if length > 0 else b"{{}}"
            try:
                body = json.loads(raw.decode("utf-8"))
                path = urllib.parse.urlsplit(self.path).path
                if path == "/api/send":
                    res = state.send(body["command"], body.get("value"), dry_run=body.get("dry_run"))
                    self._send_json(HTTPStatus.OK, res)
                elif path == "/api/dry-run":
                    with state.lock:
                        state.dry_run = bool(body.get("dry_run", True))
                    self._send_json(HTTPStatus.OK, state.snapshot())
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {{"error": "Not found."}})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {{"error": str(exc)}})

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    actual_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{{actual_port}}/"
    print(f"Control panel listening on {{url}} (Ctrl+C to stop)")
    if open_browser and (os.name == "nt" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def main():
    p = argparse.ArgumentParser(description="Standalone USB device control panel")
    p.add_argument("--port", type=int, default=8766)
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args()
    serve(port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
'''


def generate_control_app(
    proto: Protocol,
    *,
    device_type: str = "generic",
    device_name: str | None = None,
    backend: str = "pyusb",
) -> str:
    if backend not in ("pyusb", "hidapi"):
        raise ValueError(f"unsupported backend {backend!r}; expected 'pyusb' or 'hidapi'")
    """Generate a standalone, offline Python control panel script for an inferred Protocol."""
    schema = build_control_schema(proto, device_type=device_type, device_name=device_name)
    specs = {c.name: _command_spec(c) for c in proto.commands}
    svg = render_diagram(device_type)
    vid = f"0x{proto.vid:04x}" if proto.vid is not None else "None"
    pid = f"0x{proto.pid:04x}" if proto.pid is not None else "None"
    ids = f"{proto.vid:04x}:{proto.pid:04x}" if proto.vid is not None and proto.pid is not None else "unknown id"
    title_doc = _safe_doc(schema["device_name"]).replace("<", " ").replace(">", " ")
    safe_html_title = (
        schema["device_name"]
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
    html = _STANDALONE_HTML.replace("__TITLE__", f"{safe_html_title} · Control panel")
    chk_src = inspect.getsource(checksums).split('"""', 2)[2]
    return _STANDALONE_TEMPLATE.format(
        title_doc=title_doc,
        ids=ids,
        vid=vid,
        pid=pid,
        backend=backend,
        checksums=chk_src,
        schema_json=_safe_json_for_python(json.dumps(schema, ensure_ascii=True)),
        specs_json=_safe_json_for_python(json.dumps(specs, ensure_ascii=True)),
        svg_json=_safe_json_for_python(json.dumps(svg, ensure_ascii=True)),
        html_json=_safe_json_for_python(json.dumps(html, ensure_ascii=True)),
    )
