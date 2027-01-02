"""Capture helpers: thin wrappers around dumpcap/tshark (Linux usbmon) and USBPcapCMD (Windows)."""
from __future__ import annotations
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CAPTURE_TOOLS = {"dumpcap", "tshark", "usbpcapcmd", "usbpcapcmd.exe"}
_USBP_HUB_RE = re.compile(r"\\\\\.\\USBPcap(\d+)", re.IGNORECASE)

# Captures started by this process (the MCP server keeps one alive between calls).
_running: dict[str, subprocess.Popen] = {}
_running_extra: dict[str, list[subprocess.Popen]] = {}


def _existing_absolute_file(path: Path) -> str | None:
    try:
        if path.is_absolute() and path.is_file():
            return str(path)
    except OSError:
        pass
    return None


def _windows_path_lookup(filename: str) -> str | None:
    """Find filename in absolute PATH entries only.

    Unlike shutil.which, this never searches the current directory: empty, relative and
    "." PATH entries are skipped, and only an absolute path to an existing file is returned.
    """
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry or entry == os.curdir:
            continue
        directory = Path(entry)
        if not directory.is_absolute():
            continue
        found = _existing_absolute_file(directory / filename)
        if found:
            return found
    return None


def find_usbpcap_exe() -> str | None:
    """Locate USBPcapCMD.exe in the standard Windows install directories, then in absolute PATH entries.

    The current directory is never searched, so a USBPcapCMD.exe placed next to a downloaded
    capture cannot be run by mistake.
    """
    candidates: list[Path] = []
    for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_key)
        if base and Path(base).is_absolute():
            candidates.append(Path(base) / "USBPcap" / "USBPcapCMD.exe")
    for default_base in (r"C:\Program Files", r"C:\Program Files (x86)"):
        p = Path(default_base) / "USBPcap" / "USBPcapCMD.exe"
        if p not in candidates:
            candidates.append(p)
    for path in candidates:
        found = _existing_absolute_file(path)
        if found:
            return found
    return _windows_path_lookup("USBPcapCMD.exe")


def list_usbpcap_hubs() -> list[str]:
    """Return available Windows USBPcap root hub device paths, sorted by index."""
    if not sys.platform.startswith("win"):
        return []
    hubs: set[int] = set()
    exe = find_usbpcap_exe()
    if exe:
        try:
            proc = subprocess.run(
                [exe, "--extcap-interfaces"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            text = (proc.stdout or "") + "\n" + (proc.stderr or "")
            for m in _USBP_HUB_RE.finditer(text):
                hubs.add(int(m.group(1)))
        except (OSError, subprocess.SubprocessError):
            pass
    if not hubs:
        for idx in range(1, 17):
            dev = rf"\\.\USBPcap{idx}"
            try:
                if os.path.exists(dev):
                    hubs.add(idx)
            except OSError:
                continue
    return [rf"\\.\USBPcap{idx}" for idx in sorted(hubs)]


def capture_command(out: str, bus: int = 0) -> list[str]:
    if sys.platform.startswith("win"):
        exe = find_usbpcap_exe()
        if not exe:
            raise RuntimeError(
                "USBPcapCMD.exe not found. Install USBPcap (https://desowin.org/usbpcap/ "
                "or select USBPcap in the Wireshark installer) and reboot."
            )
        return [exe, "-d", rf"\\.\USBPcap{bus or 1}", "-o", out, "-A"]
    tool = shutil.which("dumpcap") or shutil.which("tshark")
    if not tool:
        raise RuntimeError(
            "need dumpcap or tshark (Debian: apt install tshark; Arch: pacman -S wireshark-cli) "
            "and `sudo modprobe usbmon`"
        )
    return [tool, "-i", f"usbmon{bus}", "-w", out, "-q"]


def _state_dir() -> Path:
    """Per-user private directory for capture state, never the working directory."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base and os.path.isdir(base):
        d = Path(base, "usb-rea")
    else:
        uid = os.getuid() if hasattr(os, "getuid") else os.environ.get("USERNAME", "user")
        d = Path(tempfile.gettempdir(), f"usb-rea-{uid}")
    d.mkdir(mode=0o700, exist_ok=True)
    st = os.lstat(d)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise RuntimeError(f"refusing to use {d}: not a real directory")
    if hasattr(os, "getuid") and (st.st_uid != os.getuid() or st.st_mode & 0o077):
        raise RuntimeError(f"refusing to use {d}: not private to this user")
    return d


def _state_file(workdir: str) -> Path:
    key = hashlib.sha256(str(Path(workdir).resolve()).encode()).hexdigest()[:16]
    return _state_dir() / f"capture-{key}.json"


def _windows_process_info(pid: int) -> tuple[str, str] | None:
    """(image file name, creation time) of a running Windows process, or None if it cannot be read."""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            size = wintypes.DWORD(32768)
            buf = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return None
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not kernel32.GetProcessTimes(
                handle, ctypes.byref(created), ctypes.byref(exited),
                ctypes.byref(kernel), ctypes.byref(user),
            ):
                return None
            stamp = (created.dwHighDateTime << 32) | created.dwLowDateTime
            return Path(buf.value).name.lower(), str(stamp)
        finally:
            kernel32.CloseHandle(handle)
    except (ImportError, OSError, AttributeError, ValueError):
        return None


def _start_time(pid: int) -> str | None:
    """Process start time, used to tell a reused PID apart (/proc on Linux, GetProcessTimes on Windows)."""
    if sys.platform.startswith("win"):
        info = _windows_process_info(pid)
        return info[1] if info else None
    try:
        stat_line = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return stat_line.rsplit(")", 1)[1].split()[19]


def _proc_name(pid: int) -> str | None:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip().lower()
    except OSError:
        return None


def _is_windows() -> bool:
    return sys.platform.startswith("win")


LINUX_USB_FIX = (
    "Load usbmon: sudo modprobe usbmon. "
    "Then allow your user to read it: sudo setfacl -m u:$USER:r /dev/usbmon* "
    "(or add your user to the wireshark group and log in again), or run the capture with sudo."
)
WINDOWS_USB_FIX = (
    "Run the terminal or usb-rea as Administrator. If you just installed USBPcap, reboot Windows first."
)


def linux_preflight() -> None:
    """Raise a clear error when Linux live capture cannot work (usbmon missing or not readable)."""
    nodes = sorted(Path("/dev").glob("usbmon*"))
    debug_dir = Path("/sys/kernel/debug/usb/usbmon")
    try:
        has_debug = debug_dir.is_dir()
    except OSError:
        has_debug = False
    if not nodes and not has_debug:
        raise RuntimeError(
            "usbmon is not available, so USB traffic cannot be captured. "
            "Load it with: sudo modprobe usbmon"
        )
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return
    if nodes and any(os.access(n, os.R_OK) for n in nodes):
        return
    tool = shutil.which("dumpcap") or shutil.which("tshark")
    if tool and _has_capture_capability(tool):
        return
    if not nodes:
        return
    raise PermissionError(
        "No permission to read USB traffic (/dev/usbmon* is not readable by your user). " + LINUX_USB_FIX
    )


def _has_capture_capability(tool: str) -> bool:
    """True if dumpcap/tshark has file capabilities (set by the wireshark package)."""
    try:
        return bool(os.getxattr(os.path.realpath(tool), "security.capability"))
    except (OSError, AttributeError):
        return False


def windows_preflight(bus: int = 0) -> list[int]:
    """Return the USBPcap hub numbers to capture, or raise a clear error."""
    if not find_usbpcap_exe():
        raise RuntimeError(
            "USBPcapCMD.exe not found. Install USBPcap (https://desowin.org/usbpcap/ "
            "or select USBPcap in the Wireshark installer) and reboot."
        )
    hubs = []
    for h in list_usbpcap_hubs():
        m = _USBP_HUB_RE.search(h)
        if m:
            hubs.append(int(m.group(1)))
    if bus:
        return [bus]
    if not hubs:
        raise RuntimeError(
            "USBPcap is installed but no USB root hubs were found. "
            "This usually means Windows was not restarted after installing USBPcap. "
            "Reboot Windows and try again. " + WINDOWS_USB_FIX
        )
    return sorted(set(hubs))


def _hub_file(out: str, hub: int) -> str:
    return f"{out}.hub{hub}"


def _stderr_file(out: str, hub: int | None = None) -> Path:
    return Path(f"{out}.stderr" if hub is None else f"{out}.hub{hub}.stderr")


def _read_stderr(paths: list[Path]) -> str:
    parts = []
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text:
            parts.append(text)
    return "\n".join(parts)


def _explain_tool_error(text: str) -> str:
    low = text.lower()
    if _is_windows():
        if "access" in low and "denied" in low or "error 5" in low or "administrator" in low:
            return "Windows denied access to USBPcap. " + WINDOWS_USB_FIX
        if "cannot find" in low or "does not exist" in low or "error 2" in low or "error 433" in low:
            return ("USBPcap could not open the USB root hub. Reboot Windows if USBPcap was just installed. "
                    + WINDOWS_USB_FIX)
        return "USBPcapCMD stopped with an error. " + WINDOWS_USB_FIX
    if "permission" in low or "not permitted" in low or "don't have permission" in low:
        return "No permission to capture USB traffic. " + LINUX_USB_FIX
    if "no such device" in low or "usbmon" in low and ("not" in low or "no such" in low):
        return "usbmon is not available. Load it with: sudo modprobe usbmon"
    return "The capture tool stopped with an error."


def merge_captures(parts: list[str], out: str) -> None:
    """Merge per-hub capture files into one file at `out` (pcap or pcapng)."""
    from .pcap import PCAP_MAGICS, PCAPNG_MAGIC, complete_part, partial_header

    blobs = []
    for p in parts:
        try:
            data = Path(p).read_bytes()
        except OSError:
            continue
        if data:
            blobs.append(data)
    if not blobs:
        return
    usable = [b for b in blobs if not partial_header(b)]
    if not usable:
        Path(out).write_bytes(blobs[0])
        return
    first = usable[0]
    if first[:4] == PCAPNG_MAGIC:
        selected = usable
    elif first[:4] in PCAP_MAGICS:
        selected = [b for b in usable if b[:4] == first[:4]]
    else:
        Path(out).write_bytes(blobs[0])
        return

    chunks = []
    tail = b""
    for i, blob in enumerate(selected):
        try:
            complete, cut = complete_part(blob)
        except ValueError:
            # Keep damaged data so that reading the merged file reports the damage.
            complete, cut = blob, False
        if cut:
            # A single byte marks an incomplete end regardless of the last section's byte order.
            tail = blob[len(complete):] if i == len(selected) - 1 else (tail or b"\x00")
        chunks.append(complete if i == 0 or first[:4] == PCAPNG_MAGIC else complete[24:])
    if not tail and len(usable) != len(blobs):
        tail = b"\x00"  # retain a warning that one hub stopped before finishing its header
    Path(out).write_bytes(b"".join(chunks) + tail)


def _count_packets(path: str | Path, warnings: list[str] | None = None,
                   errors: list[str] | None = None) -> tuple[int, int]:
    """(all packets, packets that involve a device other than a hub) in a capture."""
    from .pcap import iter_packets, parse_usbmon, parse_usbpcap, LINUX, LINUX_MMAPPED, USBPCAP

    total = 0
    devices: dict[tuple[int, int], int] = {}
    hub_addrs: set[tuple[int, int]] = set()
    try:
        for frame, ts, lt, raw in iter_packets(path, warnings=warnings):
            total += 1
            t = None
            try:
                if lt == LINUX_MMAPPED and len(raw) >= 64:
                    t = parse_usbmon(frame, ts, raw, 64)
                elif lt == LINUX and len(raw) >= 48:
                    t = parse_usbmon(frame, ts, raw, 48)
                elif lt == USBPCAP and len(raw) >= 27:
                    t = parse_usbpcap(frame, ts, raw)
            except Exception:
                t = None
            if t is None:
                continue
            key = (t.bus, t.device)
            devices[key] = devices.get(key, 0) + 1
            # GET_DESCRIPTOR(DEVICE) reply: byte 4 of the descriptor is the device class (9 = hub)
            if t.is_in and len(t.data) >= 18 and t.data[0] == 18 and t.data[1] == 1 and t.data[4] == 9:
                hub_addrs.add(key)
    except (OSError, ValueError) as exc:
        from .pcap import CaptureFormatError
        if errors is not None and isinstance(exc, CaptureFormatError):
            errors.append(exc.detail)
        return 0, 0
    non_hub = sum(n for key, n in devices.items() if key not in hub_addrs and key[1] != 0)
    if not devices and total:
        non_hub = total
    return total, non_hub


def empty_capture_message(path: str | Path, warnings: list[str] | None = None) -> str | None:
    """Plain-English explanation when a finished capture recorded nothing useful, else None."""
    from .pcap import CUT_OFF_WARNING
    if warnings is None:
        warnings = []
    errors: list[str] = []
    total, non_hub = _count_packets(path, warnings=warnings, errors=errors)
    if errors:
        return f"Could not read the capture: {errors[0]}"
    if total and non_hub:
        return None
    if warnings and not total:
        return ("The end of the capture was cut off before any complete packet was saved. "
                "Start a new recording and stop it normally.")
    if _is_windows():
        fixes = [
            "Unplug the device and plug it in again after recording has started.",
            "Use the device while recording (print a page, press buttons, change settings in its app).",
            "Run the terminal or usb-rea as Administrator.",
            "If you just installed USBPcap, reboot Windows.",
            "If you chose a bus, try another one, or leave the bus unset to record all USB root hubs.",
        ]
    else:
        fixes = [
            "Unplug the device and plug it in again after recording has started.",
            "Use the device while recording (print a page, press buttons, change settings in its app).",
            "Check that usbmon is loaded: sudo modprobe usbmon.",
            "Check permissions: " + LINUX_USB_FIX,
            "If you chose a bus with --bus, try --bus 0 to record all USB buses.",
        ]
    head = ("Nothing was recorded: the capture file has no USB traffic." if not total else
            "Nothing was recorded from a USB device: the capture only contains USB hub traffic.")
    if warnings:
        head = CUT_OFF_WARNING + " " + head
    return head + " Things to try: " + " ".join(f"{i}. {f}" for i, f in enumerate(fixes, 1))



def _spawn(cmd: list[str], err_path: Path) -> subprocess.Popen:
    err = open(err_path, "wb")
    try:
        kwargs: dict[str, object] = {"stdout": subprocess.DEVNULL, "stderr": err}
        if _is_windows():
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        return subprocess.Popen(cmd, **kwargs)
    finally:
        err.close()


def start(out: str, bus: int = 0, workdir: str = ".") -> int:
    procs: list[tuple[subprocess.Popen, int | None, str]] = []
    if _is_windows():
        exe = find_usbpcap_exe()
        hubs = windows_preflight(bus)
        for hub in hubs:
            target = out if len(hubs) == 1 else _hub_file(out, hub)
            cmd = [exe, "-d", rf"\\.\USBPcap{hub}", "-o", target, "-A"]
            procs.append((_spawn(cmd, _stderr_file(out, hub)), hub, target))
    else:
        if sys.platform.startswith("linux"):
            linux_preflight()
        cmd = capture_command(out, bus)
        procs.append((_spawn(cmd, _stderr_file(out)), None, out))

    # Give the tool a moment to fail (permissions, missing usbmon, access denied).
    time.sleep(0.8)
    failed = [(proc, hub) for proc, hub, _ in procs if proc.poll() is not None and proc.returncode != 0]
    if failed and len(failed) == len(procs):
        errs = [_stderr_file(out, hub) for _, hub in failed]
        text = _read_stderr(errs)
        for proc, hub, _ in procs:
            _stop_process(proc)
        msg = _explain_tool_error(text)
        if text:
            msg += f" Details: {text[:400]}"
        raise RuntimeError(msg)

    f = _state_file(workdir)
    _running[str(f)] = procs[0][0]
    if len(procs) > 1:
        _running_extra[str(f)] = [p for p, _, _ in procs[1:]]
    first = procs[0][0]
    state = {
        "pid": first.pid,
        "tool": Path(cmd[0]).name.lower(),
        "start_time": _start_time(first.pid),
        "out": str(out),
        "procs": [
            {"pid": p.pid, "start_time": _start_time(p.pid), "hub": hub, "file": target}
            for p, hub, target in procs
        ],
    }
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    return first.pid


def _matches(state: dict) -> bool:
    """True only if the PID still belongs to the capture tool this module started."""
    pid = state.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if state.get("tool") not in CAPTURE_TOOLS:
        return False
    if sys.platform.startswith("win"):
        # No /proc on Windows: ask the system which program owns the PID and when it started.
        info = _windows_process_info(pid)
        if info is None:
            return False
        image, started = info
        tool = state["tool"]
        if image != tool and image != tool + ".exe":
            return False
        return state.get("start_time") is not None and started == state["start_time"]
    if os.path.isdir("/proc"):
        name = _proc_name(pid)
        if name is None or not state["tool"].startswith(name[:15]):
            return False
        if state.get("start_time") is not None and _start_time(pid) != state["start_time"]:
            return False
    return True


def _stop_process(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if sys.platform.startswith("win"):
        ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
        sent = False
        if ctrl_break is not None:
            try:
                proc.send_signal(ctrl_break)
                sent = True
            except (OSError, ValueError):
                sent = False
        if not sent:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=3)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        return
    os.kill(proc.pid, signal.SIGINT)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _signal_pid(state: dict, pid: int, start_time) -> None:
    """Signal one saved capture PID after the same identity checks as the main PID."""
    sub = dict(state, pid=pid, start_time=start_time)
    if not _matches(sub):
        return
    try:
        if sys.platform.startswith("win"):
            os.kill(pid, getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
        else:
            os.kill(pid, signal.SIGINT)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def stop(workdir: str = ".") -> bool:
    global last_stop_note, last_stop_info, last_stop_warning
    last_stop_warning = None
    last_stop_note = None
    last_stop_info = None
    f = _state_file(workdir)
    proc = _running.pop(str(f), None)
    extra = _running_extra.pop(str(f), [])
    state = None
    if f.exists() and not f.is_symlink():
        try:
            state = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = None
    if f.exists() or f.is_symlink():
        f.unlink()
    if proc is not None:
        _stop_process(proc)
        for p in extra:
            _stop_process(p)
    else:
        if not isinstance(state, dict):
            return False
        if sys.platform.startswith("win") and not _matches(state):
            pid = state.get("pid")
            info = _windows_process_info(pid) if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None
            if info is None or state.get("tool") not in CAPTURE_TOOLS:
                # Nothing to stop: the process is gone or cannot be read, or the saved state
                # does not name a capture tool. Nothing was signalled.
                _finish_files(state)
                return True
            raise ValueError(
                "refusing to stop the capture: the saved process is no longer the USBPcapCMD.exe "
                "that usb-rea started. Stop USBPcapCMD.exe from Task Manager if it is still running."
            )
        if _matches(state):
            try:
                if sys.platform.startswith("win"):
                    sig = getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM)
                    os.kill(state["pid"], sig)
                else:
                    os.kill(state["pid"], signal.SIGINT)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        for item in state.get("procs", [])[1:] if isinstance(state.get("procs"), list) else []:
            if isinstance(item, dict):
                _signal_pid(state, item.get("pid"), item.get("start_time"))
        time.sleep(0.5)
    if isinstance(state, dict):
        _finish_files(state)
    return True


def _finish_files(state: dict) -> None:
    """Merge per-hub files into the output and remember why a capture may be empty."""
    global last_stop_note, last_stop_info
    out = state.get("out")
    procs = state.get("procs") if isinstance(state.get("procs"), list) else []
    if not isinstance(out, str) or not out:
        return
    parts = [i.get("file") for i in procs if isinstance(i, dict) and isinstance(i.get("file"), str)]
    if len(parts) > 1:
        merge_captures(parts, out)
        for part in parts:
            try:
                Path(part).unlink()
            except OSError:
                pass
    errs = [_stderr_file(out, i.get("hub")) for i in procs if isinstance(i, dict)] or [_stderr_file(out)]
    text = _read_stderr(errs)
    for e in errs:
        try:
            e.unlink()
        except OSError:
            pass
    global last_stop_warning
    warnings: list[str] = []
    note = empty_capture_message(out, warnings=warnings)
    if note and text:
        note += f" The capture tool reported: {text[:400]}"
    last_stop_note = note
    last_stop_info = None if note else capture_stop_summary(out)
    last_stop_warning = warnings[0] if warnings and not note else None
    if last_stop_warning:
        last_stop_info = " ".join(x for x in (last_stop_warning, last_stop_info) if x)


def capture_stop_summary(path: str | Path) -> str | None:
    """Summarize replug and firmware status for a finished non-empty capture."""
    try:
        from .devices import select_for_analysis, addresses_of_selected, read_sidecar, list_devices
        from .pcap import read_transfers
        from .streams import find_bulk_in_data, find_firmware_uploads
        ts = read_transfers(path)
    except Exception:
        return None
    if not ts:
        return None
    try:
        kept, chosen, _ = select_for_analysis(path, ts)
    except Exception:
        kept, chosen = ts, None
    notes: list[str] = []
    # Detect replug: non-hub GET_DESCRIPTOR(DEVICE) reply or multiple USB addresses for the selected device
    replugged = any(
        t.is_in and t.xfer_type == 2 and len(t.data) >= 18
        and t.data[0] == 18 and t.data[1] == 1 and t.data[4] != 9
        for t in ts
    )
    if not replugged and chosen is not None:
        sidecar = read_sidecar(path)
        devs = list_devices(ts, sidecar)
        if len(addresses_of_selected(devs, sidecar, chosen)) > 1:
            replugged = True
    if replugged:
        notes.append("Device re-plug detected during capture.")

    bulk = find_bulk_in_data(kept)
    fw = find_firmware_uploads(kept)
    if fw:
        total = fw[0].get("bytes") or sum(u.get("bytes", 0) for u in fw)
        notes.append(f"Firmware upload recorded ({total} bytes).")
    elif bulk:
        notes.append(
            "No firmware upload was found in this capture, even though the device streamed bulk data. "
            "If this device loads firmware from the computer (many old scanners do), unplug it, "
            "start recording, plug it back in, and run one scan before stopping."
        )
    return " ".join(notes) if notes else None


last_stop_note: str | None = None
last_stop_info: str | None = None
last_stop_warning: str | None = None
