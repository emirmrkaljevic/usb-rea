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
from pathlib import Path

CAPTURE_TOOLS = {"dumpcap", "tshark", "usbpcapcmd", "usbpcapcmd.exe"}
_USBP_HUB_RE = re.compile(r"\\\\\.\\USBPcap(\d+)", re.IGNORECASE)

# Captures started by this process (the MCP server keeps one alive between calls).
_running: dict[str, subprocess.Popen] = {}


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


def start(out: str, bus: int = 0, workdir: str = ".") -> int:
    cmd = capture_command(out, bus)
    popen_kwargs: dict[str, object] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform.startswith("win"):
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    proc = subprocess.Popen(cmd, **popen_kwargs)
    f = _state_file(workdir)
    _running[str(f)] = proc
    state = {"pid": proc.pid, "tool": Path(cmd[0]).name.lower(), "start_time": _start_time(proc.pid)}
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    return proc.pid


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


def stop(workdir: str = ".") -> bool:
    f = _state_file(workdir)
    proc = _running.pop(str(f), None)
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
        return True
    if not isinstance(state, dict):
        return False
    if sys.platform.startswith("win") and not _matches(state):
        pid = state.get("pid")
        info = _windows_process_info(pid) if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None
        if info is None or state.get("tool") not in CAPTURE_TOOLS:
            # Nothing to stop: the process is gone or cannot be read, or the saved state
            # does not name a capture tool. Nothing was signalled.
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
    return True
