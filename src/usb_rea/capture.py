"""Capture helpers: thin wrappers around dumpcap/tshark (Linux usbmon) and USBPcapCMD (Windows)."""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

CAPTURE_TOOLS = {"dumpcap", "tshark", "usbpcapcmd", "usbpcapcmd.exe"}

# Captures started by this process (the MCP server keeps one alive between calls).
_running: dict[str, subprocess.Popen] = {}


def capture_command(out: str, bus: int = 0) -> list[str]:
    if sys.platform.startswith("win"):
        exe = shutil.which("USBPcapCMD.exe") or r"C:\Program Files\USBPcap\USBPcapCMD.exe"
        return [exe, "-d", rf"\\.\USBPcap{bus or 1}", "-o", out, "-A"]
    tool = shutil.which("dumpcap") or shutil.which("tshark")
    if not tool:
        raise RuntimeError("need dumpcap or tshark (Debian: apt install tshark; Arch: pacman -S wireshark-cli) and `sudo modprobe usbmon`")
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


def _start_time(pid: int) -> str | None:
    """Process start time from /proc (Linux), used to tell a reused PID apart."""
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
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    f = _state_file(workdir)
    _running[str(f)] = proc
    state = {"pid": proc.pid, "tool": Path(cmd[0]).name.lower(), "start_time": _start_time(proc.pid)}
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(state, fh)
    return proc.pid


def _matches(state: dict) -> bool:
    """True only if the PID still belongs to the capture tool this module started."""
    pid = state.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if state.get("tool") not in CAPTURE_TOOLS:
        return False
    if os.path.isdir("/proc"):
        name = _proc_name(pid)
        if name is None or not state["tool"].startswith(name[:15]):
            return False
        if state.get("start_time") is not None and _start_time(pid) != state["start_time"]:
            return False
    return True


def stop(workdir: str = ".") -> bool:
    f = _state_file(workdir)
    proc = _running.pop(str(f), None)
    state = None
    if f.exists() and not f.is_symlink():
        try:
            state = json.loads(f.read_text())
        except (OSError, ValueError):
            state = None
    if f.exists() or f.is_symlink():
        f.unlink()
    if proc is not None:
        if proc.poll() is None:
            os.kill(proc.pid, signal.SIGINT)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        return True
    if not isinstance(state, dict):
        return False
    if _matches(state):
        try:
            os.kill(state["pid"], signal.SIGINT)
        except ProcessLookupError:
            pass
    return True
