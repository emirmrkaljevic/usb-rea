"""Device selection for captures that contain more than one USB device.

A capture of usbmon0 contains every device on the machine. This module lists the devices in a
capture, maps VID:PID or bus.addr to a bus and address, and picks the target device sensibly.
The connected devices can be saved next to the capture (sidecar) when recording starts, so a
device that was plugged in before the capture (no descriptors recorded) can still be named.
"""
from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

SYSFS = Path("/sys/bus/usb/devices")


@dataclass
class SeenDevice:
    bus: int
    address: int
    vid: int | None = None
    pid: int | None = None
    name: str = ""
    packets: int = 0
    bytes: int = 0
    out_cmds: int = 0
    marker_hits: int = 0
    is_hub: bool = False
    sources: set = field(default_factory=set)

    @property
    def bus_addr(self) -> str:
        return f"{self.bus}.{self.address}"

    @property
    def vid_pid(self) -> str | None:
        if self.vid is not None and self.pid is not None and (self.vid, self.pid) != (0, 0):
            return f"{self.vid:04x}:{self.pid:04x}"
        return None

    def label(self) -> str:
        ids = self.vid_pid or "VID:PID unknown"
        text = f"{self.bus_addr} ({ids})"
        if self.name:
            text += f" {self.name}"
        if self.is_hub:
            text += " [hub]"
        return text



def _int(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return v
    try:
        text = str(v).strip()
        return int(text, 16) if text.lower().startswith("0x") else int(text)
    except ValueError:
        return None


def _norm(d: dict) -> dict | None:
    out = dict(d)
    for k in ("bus", "devnum", "vid", "pid"):
        if k in out:
            out[k] = _int(out[k])
    if out.get("bus") is None or out.get("devnum") is None:
        return None
    return out


def selected_of(sidecar: dict) -> dict | None:
    s = sidecar.get("selected") if isinstance(sidecar, dict) else None
    return _norm(s) if isinstance(s, dict) else None

def sidecar_path(capture: str | Path) -> Path:
    return Path(str(capture) + ".devices.json")


def snapshot_connected(root: Path | None = None) -> list[dict]:
    """Connected USB devices from sysfs (Linux). Empty list elsewhere or when sysfs is missing."""
    base = root or SYSFS
    out: list[dict] = []
    try:
        entries = sorted(base.iterdir())
    except OSError:
        return out
    for d in entries:
        if ":" in d.name:
            continue
        try:
            vid = int((d / "idVendor").read_text().strip(), 16)
            pid = int((d / "idProduct").read_text().strip(), 16)
            bus = int((d / "busnum").read_text().strip())
            dev = int((d / "devnum").read_text().strip())
        except (OSError, ValueError):
            continue

        def rd(name: str) -> str:
            try:
                return (d / name).read_text(errors="replace").strip()
            except OSError:
                return ""

        cls = rd("bDeviceClass")
        product, manuf = rd("product"), rd("manufacturer")
        name = " ".join(x for x in (manuf, product) if x)
        out.append({
            "vid": vid, "pid": pid, "bus": bus, "devnum": dev,
            "product": product, "manufacturer": manuf, "name": name,
            "hub": cls == "09" or d.name.startswith("usb"),
        })
    return out


def write_sidecar(capture: str | Path, devices: list[dict], selected: dict | None = None) -> None:
    data = {"devices": devices, "selected": selected}
    sidecar_path(capture).write_text(json.dumps(data, indent=1), encoding="utf-8")


def read_sidecar(capture: str | Path) -> dict:
    p = sidecar_path(capture)
    try:
        if p.is_file() and p.stat().st_size < 4 * 1024 * 1024:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


_VIDPID = re.compile(r"(?:0x)?([0-9a-fA-F]{1,4}):(?:0x)?([0-9a-fA-F]{1,4})")
_BUSADDR = re.compile(r"(\d+)\.(\d+)")


def parse_selector(value) -> tuple[str, tuple[int, ...]] | None:
    """Return ('vidpid', (vid, pid)), ('busaddr', (bus, addr)), ('addr', (addr,)) or None."""
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return ("addr", (value,))
    text = str(value).strip()
    if not text:
        return None
    m = _VIDPID.fullmatch(text)
    if m:
        return ("vidpid", (int(m[1], 16), int(m[2], 16)))
    m = _BUSADDR.fullmatch(text)
    if m:
        return ("busaddr", (int(m[1]), int(m[2])))
    if text.isdigit():
        return ("addr", (int(text),))
    raise ValueError(
        f"cannot read device {value!r}: use VID:PID (for example 04b8:0131), bus.addr (for example 1.4) "
        "or a device address"
    )


def resolve_connected(selector, root: Path | None = None) -> dict | None:
    """Find a connected device for VID:PID or bus.addr in the sysfs snapshot."""
    sel = parse_selector(selector)
    if sel is None:
        return None
    kind, val = sel
    for d in snapshot_connected(root):
        if kind == "vidpid" and (d["vid"], d["pid"]) == val:
            return d
        if kind == "busaddr" and (d["bus"], d["devnum"]) == val:
            return d
    return None


def _descriptor_classes(transfers) -> dict[tuple[int, int], int]:
    classes: dict[tuple[int, int], int] = {}
    pending: dict[tuple[int, int], bool] = {}
    for t in transfers:
        if t.xfer_type != 2:
            continue
        key = (t.bus, t.device)
        if t.setup and t.setup[1] == 6 and t.setup[3] == 1:
            pending[key] = True
        elif pending.get(key) and len(t.data) >= 18 and t.data[1] == 1:
            classes[key] = t.data[4]
            pending[key] = False
    return classes


def _descriptor_ids(transfers) -> dict[tuple[int, int], tuple[int, int]]:
    ids: dict[tuple[int, int], tuple[int, int]] = {}
    pending: dict[tuple[int, int], bool] = {}
    import struct
    for t in transfers:
        if t.xfer_type != 2:
            continue
        key = (t.bus, t.device)
        if t.setup and t.setup[1] == 6 and t.setup[3] == 1:
            pending[key] = True
        elif pending.get(key) and len(t.data) >= 12 and t.data[1] == 1:
            ids[key] = struct.unpack("<HH", t.data[8:12])
            pending[key] = False
    return ids


def list_devices(transfers, sidecar: dict | None = None, markers: list[dict] | None = None) -> list[SeenDevice]:
    """Devices seen in the capture, with ids from descriptors or from the sidecar snapshot."""
    sidecar = sidecar or {}
    snap = [_norm(d) for d in sidecar.get("devices", []) if isinstance(d, dict)]
    snap = [d for d in snap if d is not None]
    ids = _descriptor_ids(transfers)
    classes = _descriptor_classes(transfers)
    seen: dict[tuple[int, int], SeenDevice] = {}
    windows = []
    for m in markers or []:
        try:
            windows.append((float(m["start"]), float(m.get("end") or m["start"]) + 2.0))
        except (KeyError, TypeError, ValueError):
            continue
    for t in transfers:
        key = (t.bus, t.device)
        d = seen.get(key)
        if d is None:
            d = seen[key] = SeenDevice(t.bus, t.device)
        d.packets += 1
        d.bytes += len(t.data)
        if t.is_out and t.data and len(t.data) <= 64 and t.xfer_type in (1, 2, 3):
            d.out_cmds += 1
            if any(a <= t.ts <= b for a, b in windows):
                d.marker_hits += 1
    for key, d in seen.items():
        if key in ids:
            d.vid, d.pid = ids[key]
            d.sources.add("descriptor")
        if classes.get(key) == 9:
            d.is_hub = True
        for s in snap:
            if s.get("bus") == d.bus and s.get("devnum") == d.address:
                if d.vid_pid is None and s.get("vid") is not None:
                    d.vid, d.pid = s.get("vid"), s.get("pid")
                    d.sources.add("snapshot")
                d.name = d.name or s.get("name", "")
                if s.get("hub"):
                    d.is_hub = True
    return sorted(seen.values(), key=lambda d: (d.bus, d.address))


def format_device_list(devices: list[SeenDevice]) -> str:
    lines = ["Devices in this capture:"]
    for d in devices:
        lines.append(
            f"  {d.label()}: {d.packets} packets, {d.bytes} bytes, {d.out_cmds} host-to-device messages"
        )
    lines.append("Pick one with --device VID:PID or --device bus.addr")
    return "\n".join(lines)


class AmbiguousDevice(ValueError):
    pass


def choose_device(devices: list[SeenDevice], selector=None, sidecar: dict | None = None) -> tuple[SeenDevice | None, str]:
    """Return (device, explanation). Raises AmbiguousDevice when the user must choose."""
    sidecar = sidecar or {}
    sel = parse_selector(selector)
    selected = selected_of(sidecar)
    if sel is None and selected is not None:
        sel = ("busaddr", (selected["bus"], selected["devnum"]))
        auto_note = "selected when the capture was started"
        if not any((d.bus, d.address) == sel[1] for d in devices):
            # the device re-connected (for example after a firmware upload) and got a new address:
            # use the addresses on its bus that were not another known device at capture start
            moved = _moved_addresses(devices, sidecar, selected)
            if moved:
                chosen = moved[0]
                _apply_selected(chosen, selected)
                return chosen, auto_note
    else:
        auto_note = ""
    if sel is not None:
        kind, val = sel
        matches = []
        for d in devices:
            if kind == "addr" and d.address == val[0]:
                matches.append(d)
            elif kind == "busaddr" and (d.bus, d.address) == val:
                matches.append(d)
            elif kind == "vidpid" and (d.vid, d.pid) == val:
                matches.append(d)
        if not matches and kind == "vidpid":
            # Older captures may not contain the device descriptor. Let the user
            # supply the VID:PID when the recorded device is unambiguous.
            unknown = [d for d in devices if d.address != 0 and not d.is_hub and d.vid_pid is None]
            chosen_unknown = None
            if selected is not None:
                chosen_unknown = next(
                    (d for d in unknown if (d.bus, d.address) == (selected["bus"], selected["devnum"])),
                    None,
                )
            elif len([d for d in devices if d.address != 0 and not d.is_hub]) == 1 and unknown:
                chosen_unknown = unknown[0]
            if chosen_unknown is not None and not any(
                s.get("vid") == val[0] and s.get("pid") == val[1]
                for s in (_norm(x) for x in (sidecar.get("devices") or []) if isinstance(x, dict))
                if s is not None
            ):
                chosen_unknown.vid, chosen_unknown.pid = val
                return chosen_unknown, "VID:PID supplied with --device"
            # the device may be in the snapshot but have no traffic; still report clearly
            raise ValueError(
                f"device {val[0]:04x}:{val[1]:04x} was not found in this capture.\n" + format_device_list(devices)
            )
        if not matches:
            raise ValueError("device was not found in this capture.\n" + format_device_list(devices))
        if len(matches) > 1 and kind != "busaddr":
            raise AmbiguousDevice(
                "more than one device matches. Use bus.addr:\n" + format_device_list(matches)
            )
        why = auto_note or "chosen with --device"
        if selected is not None and (matches[0].bus, matches[0].address) == (selected["bus"], selected["devnum"]):
            _apply_selected(matches[0], selected)
        elif sel[0] == "vidpid" and matches[0].vid_pid is None:
            matches[0].vid, matches[0].pid = sel[1]
        return matches[0], why

    candidates = [d for d in devices if d.address != 0 and not d.is_hub]
    if not candidates:
        return None, "no device found"
    if len(candidates) == 1:
        return candidates[0], "the only non-hub device in the capture"

    def score(d: SeenDevice) -> tuple:
        return (d.marker_hits, d.out_cmds, -d.bytes)

    ranked = sorted(candidates, key=score, reverse=True)
    best, second = ranked[0], ranked[1]
    if best.marker_hits and best.marker_hits > second.marker_hits:
        return best, "its commands line up with your action markers"
    if best.out_cmds >= 3 and best.out_cmds >= 2 * max(1, second.out_cmds) and best.marker_hits >= second.marker_hits:
        return best, "it has the most host-to-device commands"
    raise AmbiguousDevice(
        "more than one USB device is in this capture, and it is not clear which one is yours.\n"
        + format_device_list(devices)
    )


def select_for_analysis(capture, transfers, device=None, markers=None, labels=None):
    """Pick the device and return (transfers of that device only, device or None, note)."""
    from .actions import load_markers
    from .pipeline import default_markers

    marks = None
    if not labels:
        path = markers or default_markers(capture)
        try:
            if path and Path(path).is_file():
                marks = load_markers(path)
        except (OSError, ValueError):
            marks = None
    sidecar = read_sidecar(capture)
    devices = list_devices(transfers, sidecar, marks)
    if not devices:
        return transfers, None, ""
    reconnects = []
    if selected_of(sidecar) is None:
        reconnects = _descriptor_reconnects(devices, transfers, sidecar)
    groups = {}
    candidates = devices
    if reconnects:
        from dataclasses import replace
        hidden = set()
        merged = {}
        for group in reconnects:
            first = group[0]
            key = (first.bus, first.address)
            groups[key] = {(d.bus, d.address) for d in group}
            hidden.update(groups[key] - {key})
            merged[key] = replace(
                first,
                packets=sum(d.packets for d in group),
                bytes=sum(d.bytes for d in group),
                out_cmds=sum(d.out_cmds for d in group),
                marker_hits=sum(d.marker_hits for d in group),
                name=next((d.name for d in group if d.name), ""),
            )
        candidates = [merged.get((d.bus, d.address), d) for d in devices
                      if (d.bus, d.address) not in hidden]
        sel = parse_selector(device)
        if sel is not None and sel[0] in ("addr", "busaddr"):
            # The browser lists individual addresses. Picking any connection selects
            # the same device's other connections, while preserving address ambiguity.
            chosen, why = choose_device(devices, device, sidecar)
            if chosen is not None:
                key = (chosen.bus, chosen.address)
                for group_key, members in groups.items():
                    if key in members:
                        chosen = merged[group_key]
                        break
        else:
            chosen, why = choose_device(candidates, device, sidecar)
    else:
        chosen, why = choose_device(devices, device, sidecar)
    if chosen is None:
        return transfers, None, ""
    keys = addresses_of_selected(devices, sidecar, chosen)
    reconnected = groups.get((chosen.bus, chosen.address), set())
    if reconnected:
        keys |= reconnected
    if len(keys) > 1:
        from dataclasses import replace
        kept = [replace(t, device=chosen.address) if t.device != chosen.address else t
                for t in transfers if (t.bus, t.device) in keys]
    else:
        kept = [t for t in transfers if (t.bus, t.device) in keys]
    if chosen.vid_pid is None:
        for d in devices:
            if (d.bus, d.address) in keys and d.vid_pid:
                chosen.vid, chosen.pid = d.vid, d.pid
                break
    others = len(devices) - max(1, len(reconnected))
    note = f"Using device {chosen.label()} ({why})."
    if reconnected:
        note += f" Combined {len(reconnected)} connections of this device."
    if others > 0 and device is None and not sidecar.get("selected"):
        note += f" {others} other device(s) in this capture. To use another one, add --device VID:PID or --device bus.addr."
    return kept, chosen, note


def device_text(vid, pid, bus=None, address=None) -> str:
    if vid is not None and pid is not None and (vid, pid) != (0, 0):
        return f"{vid:04x}:{pid:04x}"
    where = f"{bus}.{address}" if bus is not None and address is not None else "this device"
    return f"{where} (VID:PID unknown; optional: replug the device during a capture to record it, analysis works without it)"


def _apply_selected(d: SeenDevice, selected: dict) -> None:
    if selected.get("vid") is not None and selected.get("pid") is not None:
        d.vid, d.pid = selected["vid"], selected["pid"]
    d.name = d.name or selected.get("name", "")


def _known_others(sidecar: dict, selected: dict) -> set:
    out = set()
    for s in sidecar.get("devices", []) or []:
        n = _norm(s) if isinstance(s, dict) else None
        if n and (n["bus"], n["devnum"]) != (selected["bus"], selected["devnum"]):
            out.add((n["bus"], n["devnum"]))
    return out


def _moved_addresses(devices: list[SeenDevice], sidecar: dict, selected: dict) -> list[SeenDevice]:
    others = _known_others(sidecar, selected)
    found = [d for d in devices if d.bus == selected["bus"] and d.address != 0 and not d.is_hub
             and (d.bus, d.address) not in others
             and (d.vid is None or d.vid == selected["vid"])]
    return sorted(found, key=lambda d: (-d.out_cmds, -d.packets))


def _descriptor_reconnects(devices: list[SeenDevice], transfers, sidecar: dict) -> list[list[SeenDevice]]:
    """Sequential connections identified by the same recorded VID:PID, on the same bus.

    Captures imported without a sidecar still identify a device when its descriptor was recorded.
    Overlapping traffic means separate devices (two units of the same model), so leave those apart.
    """
    by_id: dict[tuple, list[SeenDevice]] = {}
    for d in devices:
        if d.address != 0 and not d.is_hub and d.vid_pid:
            by_id.setdefault((d.bus, d.vid_pid), []).append(d)
    # A single recorded replug leaves only the later connection with a descriptor.
    # Keep singleton candidates so the earlier, unidentified connection can join it.
    has_unknown = any(d.address != 0 and not d.is_hub and d.vid_pid is None for d in devices)
    by_id = {k: v for k, v in by_id.items() if len(v) > 1 or has_unknown}
    if not by_id:
        return []

    spans: dict[tuple[int, int], tuple[float, float]] = {}
    identities: dict[tuple[int, int], set] = {}
    pending: set = set()
    for t in transfers:
        key = (t.bus, t.device)
        if key in spans:
            lo, hi = spans[key]
            spans[key] = (min(lo, t.ts), max(hi, t.ts))
        else:
            spans[key] = (t.ts, t.ts)
        if t.xfer_type == 2:
            if t.setup and t.setup[1] == 6 and t.setup[3] == 1:
                pending.add(key)
            elif key in pending and len(t.data) >= 12 and t.data[1] == 1:
                identities.setdefault(key, set()).add(struct.unpack("<HH", t.data[8:12]))
                pending.discard(key)

    snapshot = [_norm(d) for d in sidecar.get("devices", []) if isinstance(d, dict)]
    result = []
    for (bus, vid_pid), group in by_id.items():
        simultaneous = [d for d in snapshot if d and d.get("bus") == bus
                        and d.get("vid") is not None and d.get("pid") is not None
                        and f"{d['vid']:04x}:{d['pid']:04x}" == vid_pid]
        if len(simultaneous) > 1:
            continue
        group = sorted(group, key=lambda d: spans[(d.bus, d.address)][0])
        if any(len(identities.get((d.bus, d.address), set())) > 1 for d in group):
            continue
        if all(spans[(a.bus, a.address)][1] < spans[(b.bus, b.address)][0]
               for a, b in zip(group, group[1:])):
            result.append(group)
    if not result:
        return result

    # A device already connected when recording began has no recorded descriptor.
    # Include that first connection only when its commands identify one matching predecessor.
    outgoing: dict[tuple[int, int], list] = {}
    for t in transfers:
        if not (t.is_out and t.data):
            continue
        if t.xfer_type == 2 and t.setup and ((t.setup[0] >> 5) & 3) == 0:
            continue  # standard USB enumeration requests do not identify a protocol
        outgoing.setdefault((t.bus, t.device), []).append(t)

    def channel(t):
        setup = t.setup[:4] if t.setup else b""
        return (t.endpoint, t.xfer_type, setup)

    def shape(t):
        return (channel(t), len(t.data), t.data[0])

    def vendor_memory(t):
        return (t.xfer_type == 2 and t.setup is not None
                and ((t.setup[0] >> 5) & 3) == 2)

    def memory_channel(packets):
        from collections import Counter
        channels = Counter(channel(t) for t in packets if vendor_memory(t))
        return channels.most_common(1)[0][0] if channels else None

    proposals: dict[tuple[int, int], list[int]] = {}
    for i, group in enumerate(result):
        first = group[0]
        start = spans[(first.bus, first.address)][0]
        later = [t for d in group for t in outgoing.get((d.bus, d.address), [])]
        later_shapes = {shape(t) for t in later}
        later_channels = {channel(t) for t in later}
        for d in devices:
            key = (d.bus, d.address)
            if d.bus != first.bus or d.address == 0 or d.is_hub or d.vid_pid is not None:
                continue
            if spans[key][1] >= start:
                continue
            before = outgoing.get(key, [])
            if not before:
                continue
            matching = sum(shape(t) in later_shapes for t in before)
            # Check whether this first connection uploaded firmware before restarting.
            main_channel = memory_channel(before)
            memory = [t for t in before if vendor_memory(t) and channel(t) == main_channel]
            firmware = False
            if len(memory) >= 16 and sum(len(t.data) for t in memory) >= 4096:
                offsets = [struct.unpack("<H", t.setup[4:6])[0] for t in memory]
                firmware = (all(x < y for x, y in zip(offsets, offsets[1:]))
                            and any(vendor_memory(t) for t in later))
            if firmware or (matching >= 0.8 * len(before)
                            and all(channel(t) in later_channels for t in before)):
                proposals.setdefault(key, []).append(i)

    for i in range(len(result)):
        keys = [key for key, targets in proposals.items() if targets == [i]]
        if len(keys) == 1:
            predecessor = next(d for d in devices if (d.bus, d.address) == keys[0])
            from dataclasses import replace
            first = result[i][0]
            result[i].insert(0, replace(predecessor, vid=first.vid, pid=first.pid,
                                        name=predecessor.name or first.name))
    return [group for group in result if len(group) > 1]


def addresses_of_selected(devices: list[SeenDevice], sidecar: dict, chosen: SeenDevice) -> set:
    """All (bus, address) pairs that belong to the chosen device, including addresses it got after reconnecting."""
    keys = {(chosen.bus, chosen.address)}
    selected = selected_of(sidecar)
    if selected is None or chosen.bus != selected["bus"]:
        return keys
    if (chosen.bus, chosen.address) != (selected["bus"], selected["devnum"]) and chosen not in _moved_addresses(devices, sidecar, selected):
        return keys
    keys.add((selected["bus"], selected["devnum"]))
    for d in _moved_addresses(devices, sidecar, selected):
        keys.add((d.bus, d.address))
    return keys
