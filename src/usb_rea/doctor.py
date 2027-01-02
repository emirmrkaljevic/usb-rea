"""System environment check for usb-rea (Linux, Windows and macOS)."""
from __future__ import annotations

import glob
import importlib
import os
import shutil
import sys
from typing import Any

from . import capture
from .bundle import host_os


def _check_python() -> dict[str, Any]:
    v = sys.version_info
    ver = f"{v.major}.{v.minor}.{v.micro}"
    ok = (v.major, v.minor) >= (3, 10)
    return {
        "name": "python",
        "ok": ok,
        "detail": ver,
        "hint": "" if ok else "Install Python 3.10 or newer.",
    }


def _is_wsl() -> bool:
    """True inside Windows Subsystem for Linux, where the stock kernel has no usbmon."""
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        with open("/proc/sys/kernel/osrelease", encoding="utf-8") as fh:
            return "microsoft" in fh.read().lower()
    except OSError:
        return False


WSL_HINT = (
    "WSL2's stock kernel has no usbmon, so live capture can't work here. "
    "Run usb-rea capture on Windows itself (USBPcap), then analyse the .pcapng here."
)


def _check_capture(os_name: str) -> dict[str, Any]:
    if os_name == "windows":
        exe = capture.find_usbpcap_exe()
        hubs = capture.list_usbpcap_hubs() if exe else []
        if exe:
            hub_note = f"{len(hubs)} hub(s): " + ", ".join(hubs) if hubs else "no root hubs detected"
            return {
                "name": "capture",
                "ok": True,
                "detail": f"USBPcapCMD.exe ({hub_note})",
                "hint": "" if hubs else "Reboot after installing USBPcap or check Device Manager.",
            }
        return {
            "name": "capture",
            "ok": False,
            "detail": "USBPcapCMD.exe not found",
            "hint": "Install USBPcap (https://desowin.org/usbpcap/ or via the Wireshark installer) and reboot.",
        }
    if os_name == "linux":
        tool = shutil.which("dumpcap") or shutil.which("tshark")
        usbmon_nodes = sorted(glob.glob("/dev/usbmon*"))
        debug_usbmon = os.path.isdir("/sys/kernel/debug/usb/usbmon")
        has_usbmon = bool(usbmon_nodes) or debug_usbmon
        if tool and has_usbmon:
            return {
                "name": "capture",
                "ok": True,
                "detail": f"{os.path.basename(tool)} + usbmon ({len(usbmon_nodes)} /dev/usbmon* nodes)",
                "hint": "",
            }
        missing = []
        if not tool:
            missing.append("dumpcap/tshark")
        if not has_usbmon:
            missing.append("usbmon")
        return {
            "name": "capture",
            "ok": False,
            "detail": "missing " + ", ".join(missing),
            "hint": WSL_HINT if not has_usbmon and _is_wsl()
            else "Install wireshark-cli/tshark and run: sudo modprobe usbmon",
        }
    tool = shutil.which("dumpcap") or shutil.which("tshark")
    return {
        "name": "capture",
        "ok": bool(tool),
        "detail": os.path.basename(tool) if tool else "no capture tool found",
        "hint": "" if tool else "Install Wireshark/tshark or open an existing .pcapng capture.",
    }


def _check_pyusb(os_name: str) -> dict[str, Any]:
    try:
        importlib.import_module("usb.core")
    except ImportError:
        return {
            "name": "pyusb",
            "ok": False,
            "detail": "not installed",
            "hint": "Run: pip install pyusb",
        }
    backend_label = None
    try:
        libusb1 = importlib.import_module("usb.backend.libusb1")
        if libusb1.get_backend() is not None:
            backend_label = "system libusb1"
    except Exception:
        backend_label = None
    if backend_label is None:
        try:
            lp = importlib.import_module("libusb_package")
            if lp.get_libusb1_backend() is not None:
                backend_label = "libusb-package"
        except Exception:
            backend_label = None
    if backend_label:
        return {
            "name": "pyusb",
            "ok": True,
            "detail": f"installed ({backend_label})",
            "hint": "",
        }
    hint = (
        "Run: pip install libusb-package"
        if os_name == "windows"
        else "Install libusb-1.0 (e.g. apt install libusb-1.0-0) or pip install libusb-package"
    )
    return {
        "name": "pyusb",
        "ok": False,
        "detail": "installed, but no libusb backend found",
        "hint": hint,
    }


def _check_hidapi() -> dict[str, Any]:
    try:
        importlib.import_module("hid")
        return {
            "name": "hidapi",
            "ok": True,
            "detail": "installed",
            "hint": "",
        }
    except ImportError:
        return {
            "name": "hidapi",
            "ok": False,
            "detail": "not installed (optional, recommended for HID devices)",
            "hint": "Run: pip install hidapi",
        }


def _check_permissions(os_name: str) -> dict[str, Any]:
    if os_name == "linux":
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        can_read_usbmon = os.access("/dev/usbmon0", os.R_OK) if os.path.exists("/dev/usbmon0") else False
        if is_root or can_read_usbmon:
            return {
                "name": "permissions",
                "ok": True,
                "detail": "usbmon readable" if can_read_usbmon else "running as root",
                "hint": "For non-root device access, generate rules with: usb-rea udev VID:PID",
            }
        return {
            "name": "permissions",
            "ok": False,
            "detail": "/dev/usbmon0 not readable as current user",
            "hint": "Use sudo for live capture or add your user to wireshark/usbmon; use `usb-rea udev VID:PID` for drivers.",
        }
    if os_name == "windows":
        return {
            "name": "permissions",
            "ok": True,
            "detail": "HID devices work out of the box with --backend hidapi",
            "hint": "For non-HID pyusb devices, install WinUSB once with Zadig (https://zadig.akeo.ie).",
        }
    return {
        "name": "permissions",
        "ok": True,
        "detail": "standard user",
        "hint": "",
    }


def run_doctor(platform: str | None = None) -> dict[str, Any]:
    os_name = host_os(platform)
    checks = [
        _check_python(),
        _check_capture(os_name),
        _check_pyusb(os_name),
        _check_hidapi(),
        _check_permissions(os_name),
        _check_live_capture(os_name),
    ]
    return {
        "os": os_name,
        "checks": checks,
        "ok": all(c["ok"] for c in checks if c["name"] in ("python", "pyusb")),
    }


def format_doctor(report: dict[str, Any]) -> str:
    lines = [f"usb-rea doctor ({report['os']})"]
    for c in report["checks"]:
        tag = "ok  " if c["ok"] else "warn"
        lines.append(f"  [{tag}] {c['name']:11s}  {c['detail']}")
        if c.get("hint"):
            lines.append(f"         hint: {c['hint']}")
    return "\n".join(lines)


def _check_live_capture(os_name: str) -> dict[str, Any]:
    """Preflight the same conditions that make live capture record nothing."""
    from . import capture
    try:
        if os_name == "windows":
            hubs = capture.windows_preflight(0)
            return {
                "name": "live capture",
                "ok": True,
                "detail": f"ready, {len(hubs)} USB root hub(s) will be recorded",
                "hint": "If a capture is empty, run usb-rea as Administrator.",
            }
        if os_name == "linux":
            capture.linux_preflight()
            return {
                "name": "live capture",
                "ok": True,
                "detail": "usbmon is available and readable",
                "hint": "",
            }
    except (RuntimeError, PermissionError, OSError) as exc:
        hint = WSL_HINT if os_name == "linux" and _is_wsl() else ""
        return {"name": "live capture", "ok": False, "detail": str(exc), "hint": hint}
    return {"name": "live capture", "ok": True, "detail": "not checked on this system", "hint": ""}
