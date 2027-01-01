"""Find firmware in the user's local SANE installation.

Firmware is copied as a separate file into the user's output and is never
embedded in generated source code.
"""
from __future__ import annotations

import re
import stat
from pathlib import Path

CONFIG_DIR = Path("/etc/sane.d")
SHARE_DIRS = (Path("/usr/share/sane"), Path("/usr/local/share/sane"))
MAX_FIRMWARE_SIZE = 32 * 1024 * 1024

# Interoperability data from SANE backend/gt68xx_devices.c:
# VID:PID -> (model override name, default firmware filename, uses mustek GT6801 commands).
GT68XX_DEVICES = {
    "10000:10000": [("unknown-scanner", "unknown", False)],
    "055f:0218": [("mustek-bearpaw-2400-ta", "A2fw.usb", False)],
    "055f:0219": [("mustek-bearpaw-2400-ta-plus", "A2Dfw.usb", False)],
    "055f:021c": [("mustek-bearpaw-1200-cu-plus", "PS1Dfw.usb", False)],
    "055f:021b": [("mustek-bearpaw-1200-cu-plus-2", "PS1Gfw.usb", False)],
    "055f:021d": [("mustek-bearpaw-2400-cu-plus", "PS2Dfw.usb", False)],
    "055f:021e": [("mustek-bearpaw-1200-ta", "A1fw.usb", False)],
    "055f:021f": [("mustek-scanexpress-1248-ub", "SBSfw.usb", False)],
    "05d8:4002": [("mustek-bearpaw-1200-cu", "PS1fw.usb", True), ("mustek-scanexpress-1200-ub-plus", "SBfw.usb", True), ("artec-ultima-2000", "Gt680xfw.usb", True), ("mustek-bearpaw-2400-cu", "PS2fw.usb", True), ("mustek-scanexpress-2400-usb", "P9fw.usb", True)],
    "055f:0210": [("mustek-scanexpress-a3-usb", "A32fw.usb", False)],
    "055f:021a": [("mustek-bearpaw-2448-ta-plus", "A2Nfw.usb", False)],
    "043d:002d": [("lexmark-x73", "OSLO3071b2.usb", False)],
    "07b3:0400": [("plustek-op1248u", "ccd548.fw", False)],
    "07b3:0401": [("plustek-op1248u", "ccd548.fw", False)],
    "07b3:0402": [("plustek-u16b", "ccd68861.fw", False)],
    "07b3:0403": [("plustek-u16b", "ccd68861.fw", False)],
    "07b3:040b": [("plustek-opticpro-s12", "ccd548.fw", False)],
    "07b3:040e": [("plustek-opticpro-s24", "ccd569.fw", False)],
    "07b3:0412": [("plustek-opticslim-m12", "cism216.fw", False)],
    "07b3:046e": [("plustek-opticslim-500plus", "cis3R5B1.fw", False)],
    "07b3:0413": [("plustek-opticslim-1200", "cism216.fw", False)],
    "07b3:0422": [("plustek-opticslim-2400", "cis3R5B1.fw", False)],
    "07b3:045f": [("iriscan-express-2", "cism216.fw", False)],
    "0458:2011": [("genius-colorpage-vivid3x", "ccd548.fw", False)],
    "0458:2014": [("genius-colorpage-vivid4", "ccd68861.fw", False)],
    "0458:2017": [("genius-colorpage-vivid3xe", "ccd548.fw", False)],
    "0458:201a": [("genius-colorpage-vivid4xe", "ccd548.fw", False)],
    "0458:201b": [("genius-colorpage-vivid4x", "ccd548.fw", False)],
    "0458:201d": [("genius-colorpage-vivid-1200-x", "ccd569.fw", False)],
    "0458:201f": [("genius-colorpage-vivid-1200-xe", "ccd569.fw", False)],
    "0458:2021": [("genius-SF600", "cism216.fw", False)],
    "04a7:0444": [("visioneer-onetouch-7300", "Cis3r5b1.fw", False)],
    "0458:201e": [("genius-colorpageslim-1200", "Cis3r5b1.fw", False)],
}

GT68XX_OVERRIDES = {
    "unknown-scanner": ("unknown", False),
    "mustek-bearpaw-2400-ta": ("A2fw.usb", False),
    "mustek-bearpaw-2400-ta-plus": ("A2Dfw.usb", False),
    "mustek-bearpaw-2448-ta-plus": ("A2Nfw.usb", False),
    "mustek-bearpaw-1200-ta": ("A1fw.usb", False),
    "mustek-bearpaw-1200-cu-plus": ("PS1Dfw.usb", False),
    "mustek-bearpaw-1200-cu-plus-2": ("PS1Gfw.usb", False),
    "mustek-bearpaw-2400-cu-plus": ("PS2Dfw.usb", False),
    "mustek-bearpaw-1200-cu": ("PS1fw.usb", True),
    "mustek-scanexpress-1200-ub-plus": ("SBfw.usb", True),
    "mustek-scanexpress-1248-ub": ("SBSfw.usb", False),
    "artec-ultima-2000": ("Gt680xfw.usb", True),
    "plustek-opticslim-500plus": ("cis3R5B1.fw", False),
    "mustek-bearpaw-2400-cu": ("PS2fw.usb", True),
    "mustek-scanexpress-2400-usb": ("P9fw.usb", True),
    "mustek-scanexpress-a3-usb": ("A32fw.usb", False),
    "lexmark-x73": ("OSLO3071b2.usb", False),
    "plustek-op1248u": ("ccd548.fw", False),
    "plustek-u16b": ("ccd68861.fw", False),
    "plustek-opticpro-s12": ("ccd548.fw", False),
    "plustek-opticpro-s24": ("ccd569.fw", False),
    "genius-colorpage-vivid4": ("ccd68861.fw", False),
    "genius-colorpage-vivid3x": ("ccd548.fw", False),
    "genius-colorpage-vivid4x": ("ccd548.fw", False),
    "genius-colorpage-vivid4xe": ("ccd548.fw", False),
    "genius-colorpage-vivid3xe": ("ccd548.fw", False),
    "genius-colorpage-vivid-1200-x": ("ccd569.fw", False),
    "genius-colorpage-vivid-1200-xe": ("ccd569.fw", False),
    "iriscan-express-2": ("cism216.fw", False),
    "plustek-opticslim-m12": ("cism216.fw", False),
    "genius-SF600": ("cism216.fw", False),
    "plustek-opticslim-1200": ("cism216.fw", False),
    "plustek-opticslim-2400": ("cis3R5B1.fw", False),
    "visioneer-onetouch-7300": ("Cis3r5b1.fw", False),
    "genius-colorpageslim-1200": ("Cis3r5b1.fw", False),
}


def _key(proto) -> str | None:
    vid, pid = getattr(proto, "vid", None), getattr(proto, "pid", None)
    if vid is None or pid is None:
        return None
    return f"{vid:04x}:{pid:04x}"


def uses_gt6801(proto) -> bool:
    """Detect the GT6801 command set used by SANE's mustek-gt6801 scanners.

    GT6816 scanners send commands to the same registers but download firmware
    differently, so known GT6816 models are excluded.
    """
    ds = getattr(proto, "data_stream", None)
    if not ds:
        return False
    cmd = next((c for c in proto.commands if c.name == ds.get("command")), None)
    if cmd is None:
        return False
    signature = bytes.fromhex("40011020403f4000")
    if not any(
        c.setup is not None and bytes(c.setup[:8]) == signature and c.length == 64
        for c in [cmd, *cmd.steps]
    ):
        return False
    override = getattr(proto, "_sane_override", None)
    if override in GT68XX_OVERRIDES:
        return GT68XX_OVERRIDES[override][1]
    key = _key(proto)
    if key in GT68XX_DEVICES:
        return GT68XX_DEVICES[key][0][2]
    return True


def _read(path: Path) -> bytes | None:
    try:
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= MAX_FIRMWARE_SIZE:
            return None
        data = path.read_bytes()
        return data if 0 < len(data) <= MAX_FIRMWARE_SIZE else None
    except (OSError, ValueError):
        return None


def _case_file(path: Path) -> Path | None:
    try:
        if path.is_file():
            return path
        if path.parent.is_dir():
            for p in sorted(path.parent.iterdir()):
                if p.name.lower() == path.name.lower() and p.is_file():
                    return p
    except (OSError, ValueError):
        pass
    return None


def _resolve(name: str, backend: str) -> tuple[Path, bytes] | None:
    if not name or "@" in name:
        return None
    try:
        p = Path(name).expanduser()
    except (RuntimeError, ValueError):
        return None
    candidates = [p] if p.is_absolute() else [d / backend / p for d in SHARE_DIRS]
    for c in candidates:
        f = _case_file(c)
        if f is not None:
            data = _read(f)
            if data:
                return f, data
    return None


def _tokens(line: str) -> list[str]:
    tokens = []
    for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'|([^\s]+)', line):
        if m.group(3) is not None and m.group(3).startswith("#"):
            break
        tokens.append(next(g for g in m.groups() if g is not None))
    return tokens


_HEX = r"(?:0[xX])?([0-9a-fA-F]{1,4})"


def _device_match(tokens: list[str], vid: int, pid: int) -> bool | None:
    """Whether a device declaration matches; None if the line does not declare a device."""
    if not tokens:
        return None
    first = tokens[0].lower().strip("[]")
    rest = " ".join(tokens[1:]).replace("=", " ")
    section = tokens[0].startswith("[") and tokens[0].endswith("]")
    if first in ("vendor", "vendor_id", "usb_vendor", "vendorid") and tokens[1:]:
        return None
    if first not in ("usb", "device", "scsi", "serial", "pieusb", "net") and not section:
        return None
    m = re.match(r"\s*" + _HEX + r"(?:\s*:\s*|\s+)" + _HEX + r"(?:\s|$)", rest)
    if m:
        return int(m.group(1), 16) == vid and int(m.group(2), 16) == pid
    if first == "usb" and rest.strip().lower() in ("*", "auto", ""):
        return None
    return False


def _parse_config(path: Path, vid: int, pid: int):
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [], [], None, False
    specific: list[str] = []
    global_: list[str] = []
    override = None
    state: bool | None = None
    saw_match = False
    pending_vendor = None
    pending_product = None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = re.sub(r"^(option\s+)?([\w-]+)\s*=\s*", r"\1\2 ", line)
        t = _tokens(line)
        if t and t[0].lower() == "option":
            t = t[1:]
        if not t:
            continue
        op = t[0].lower()
        if op in ("firmware", "firmware_name", "firmware_file", "firmware-file") and len(t) > 1:
            if len(t) >= 4 and all(re.fullmatch(_HEX, x) for x in t[1:3]):
                if _device_match(["usb", t[1], t[2]], vid, pid):
                    specific.insert(0, t[3])
            elif state is True:
                specific.insert(0, t[1])  # later settings override earlier ones
            elif state is None:
                global_.insert(0, t[1])
            continue
        if op == "override" and len(t) > 1:
            if state is True:
                override = t[1]
            continue
        if op in ("vendor_id", "usb_vendor", "vendorid", "product_id", "usb_product", "productid") and len(t) > 1:
            if re.fullmatch(_HEX, t[1]):
                if "vendor" in op:
                    pending_vendor = int(t[1], 16)
                else:
                    pending_product = int(t[1], 16)
                if pending_vendor is not None and pending_product is not None:
                    state = pending_vendor == vid and pending_product == pid
                    saw_match |= state
            continue
        match = _device_match(t, vid, pid)
        if match is not None:
            state = match
            saw_match |= match
            if t[0].startswith("["):
                pending_vendor = pending_product = None
    return specific, global_, override, saw_match


def find_sane_firmware(proto) -> tuple[Path, bytes] | None:
    key = _key(proto)
    if key is None:
        return None
    vid, pid = proto.vid, proto.pid
    try:
        configs = list(CONFIG_DIR.glob("*.conf"))
    except OSError:
        configs = []
    configs.sort(key=lambda p: (p.name != "gt68xx.conf", p.name))
    globals_: list[tuple[str, str, bool]] = []
    override = None
    for conf in configs:
        backend = conf.stem
        specific, global_, ov, saw = _parse_config(conf, vid, pid)
        for name in specific:
            found = _resolve(name, backend)
            if found:
                if ov:
                    proto._sane_override = ov
                return found
        if ov:
            override = ov
            proto._sane_override = ov
        for name in global_:
            globals_.append((name, backend, saw))

    for name, backend, saw in globals_:
        if saw:
            found = _resolve(name, backend)
            if found:
                return found

    names: list[str] = []
    if override in GT68XX_OVERRIDES:
        # Respect an explicit model override rather than uploading another model's firmware.
        names.append(GT68XX_OVERRIDES[override][0])
    else:
        names += [m[1] for m in GT68XX_DEVICES.get(key, [])]
    if override == "artec-ultima-2000":
        names.append("ePlus2k.usb")  # alternative filename documented in SANE's gt68xx.conf
    for name in dict.fromkeys(names):
        found = _resolve(name, "gt68xx")
        if found:
            return found

    # Backends such as snapscan use one global firmware setting for all their scanners.
    if key not in GT68XX_DEVICES:
        for name, backend, _saw in globals_:
            if backend != "gt68xx":
                found = _resolve(name, backend)
                if found:
                    return found
    return None


def display_name(path: str | Path) -> str:
    return "".join(ch for ch in Path(path).name if ch.isprintable())


def prepare_firmware(proto, firmware: str | Path | None = None) -> str | None:
    """Attach explicit or locally installed firmware and return a message for the user."""
    if firmware is None and getattr(proto, "_firmware_prepared", False):
        return getattr(proto, "_firmware_message", None)
    message = None
    if _key(proto) is None or (proto.vid, proto.pid) == (0, 0):
        if uses_gt6801(proto):
            # The capture was recorded while the scanner was already plugged in.
            # Recover its identity only if exactly one compatible scanner is connected.
            from . import devices
            connected = {
                (d["vid"], d["pid"]): d
                for d in devices.snapshot_connected()
                if GT68XX_DEVICES.get(f"{d['vid']:04x}:{d['pid']:04x}", [("", "", False)])[0][2]
            }
            if not connected:
                # Scanner unplugged: use the only GT6801 model whose firmware is
                # present in the local SANE installation.
                available = set()
                original = (proto.vid, proto.pid)
                for candidate, models in GT68XX_DEVICES.items():
                    if models[0][2]:
                        proto.vid, proto.pid = (int(x, 16) for x in candidate.split(":"))
                        if find_sane_firmware(proto):
                            available.add((proto.vid, proto.pid))
                        if hasattr(proto, "_sane_override"):
                            delattr(proto, "_sane_override")
                proto.vid, proto.pid = original
                if len(available) == 1:
                    connected[next(iter(available))] = {"name": ""}
            if len(connected) == 1:
                (proto.vid, proto.pid), d = next(iter(connected.items()))
                if not getattr(proto, "device_name", ""):
                    proto.device_name = d.get("name", "")
                key = _key(proto)
                from .gt6801 import GT6801_IMAGE_FORMATS
                fmt = GT6801_IMAGE_FORMATS.get(key)
                if fmt:
                    for timeline in proto.data_stream.get("gt6801_timelines", {}).values():
                        for i, event in enumerate(timeline):
                            if event[0] == "read":
                                timeline[i] = ("read", event[1], fmt[0], fmt[1])
    if firmware is not None:
        p = Path(firmware).expanduser()
        data = _read(p)
        if data is None:
            raise ValueError(
                f"cannot read firmware file {display_name(p)!r}: it must be a readable, non-empty file"
            )
        proto._firmware_bytes = data
        proto._firmware_source = "explicit"
        message = f"Using firmware: {display_name(p)}"
    elif not getattr(proto, "_firmware_bytes", None) and getattr(proto, "data_stream", None):
        found = find_sane_firmware(proto)
        if found:
            p, data = found
            proto._firmware_bytes = data
            proto._firmware_source = "sane"
            message = f"Using firmware from your SANE install: {display_name(p)}"
        else:
            key = _key(proto)
            names = [m[1] for m in GT68XX_DEVICES.get(key or "", [])]
            if names:
                message = (
                    "No firmware found in the capture or in your SANE install. "
                    f"Put the scanner firmware file ({', '.join(dict.fromkeys(names))}) in /usr/share/sane/gt68xx/ "
                    "and run this command again, or pass --firmware PATH. "
                    "You can also copy the firmware as firmware.bin next to the generated scan.py."
                )
            elif uses_gt6801(proto):
                message = (
                    "No firmware found in the capture or in your SANE install. "
                    "Pass --firmware PATH, or copy the firmware as firmware.bin next to the generated scan.py."
                )
    if (proto.vid is None or proto.pid is None) and uses_gt6801(proto):
        message = (message + " " if message else "") + (
            "The device ID is unknown. Connect the scanner and run this command again, "
            "or add --device VID:PID (for example --device 05d8:4002)."
        )
    if (getattr(proto, "_firmware_bytes", None) and not getattr(proto, "firmware", None)
            and not uses_gt6801(proto)):
        if firmware is not None:
            raise ValueError(
                "this capture does not contain a firmware upload and the device's upload method is unknown. "
                "Re-record while the device is plugged in to capture the upload."
            )
        proto._firmware_bytes = None
        proto._firmware_source = None
        message = (
            "Firmware was found in your SANE install, but the capture does not show how to upload it to this device. "
            "Re-record while the device is plugged in to capture the firmware upload."
        )
    proto._firmware_prepared = True
    proto._firmware_message = message
    return message
