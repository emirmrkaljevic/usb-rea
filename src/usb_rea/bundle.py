"""Build ready-to-run Linux and Windows driver ZIP bundles from an inferred Protocol."""
from __future__ import annotations

import io
import re
import sys
import zipfile

from .infer import Protocol
from .scaffold import BACKENDS, generate as generate_driver
from .udev import generate_udev_rules, is_valid_id, udev_filename

TARGET_OSES = ("linux", "windows")
_NON_SLUG = re.compile(r"[^a-z0-9_-]+")
_MULTI_UNDERSCORE = re.compile(r"_+")


def host_os(platform: str | None = None) -> str:
    """Return 'windows', 'macos', or 'linux' for the current or given sys.platform string."""
    plat = (sys.platform if platform is None else platform).lower()
    if plat.startswith("win"):
        return "windows"
    if plat == "darwin":
        return "macos"
    return "linux"


def sanitize_slug(name: str | None, fallback: str = "device") -> str:
    """Return a strict [a-z0-9_-] filename slug safe on Linux, macOS and Windows."""
    raw = (name or "").strip()
    raw = re.split(r"[/\\]", raw)[-1].lower()
    if "." in raw:
        raw = raw.split(".", 1)[0]
    cleaned = _NON_SLUG.sub("_", raw)
    cleaned = _MULTI_UNDERSCORE.sub("_", cleaned).strip("_-")
    if not cleaned:
        return fallback
    return cleaned[:48].rstrip("_-") or fallback


_SAFE_COMMAND = re.compile(r"[^a-z0-9_ -]+")


def safe_command_name(name: object, fallback: str = "command") -> str:
    """Command name safe to paste into cmd.exe, PowerShell or sh: only letters, digits, space, _ and -.

    Marker labels come with a shared capture and may contain quotes, &, |, %, ^ or line breaks.
    """
    text = "".join(" " if (not ch.isprintable()) else ch for ch in str(name or ""))
    text = " ".join(_SAFE_COMMAND.sub(" ", text.lower()).split())
    return text[:60].strip() or fallback


def _example_usage(proto: Protocol, runner: str) -> str:
    if proto.commands:
        cmd = proto.commands[0]
        return f"{runner} {safe_command_name(cmd.name)} 50"
    return f"{runner} --help"


def _linux_readme(driver_name: str, rules_name: str | None, backend: str, proto: Protocol) -> str:
    pip_pkg = "hidapi" if backend == "hidapi" else "pyusb"
    example = _example_usage(proto, f"python3 {driver_name}")
    if rules_name:
        return (
            f"1. Install dependency: pip install {pip_pkg}\n"
            f"2. Copy udev rule:     sudo cp {rules_name} /etc/udev/rules.d/\n"
            "3. Reload udev rules:  sudo udevadm control --reload-rules && sudo udevadm trigger\n"
            "4. Unplug and replug the USB device.\n"
            f"5. Run the driver:     {example}\n"
        )
    return (
        f"1. Install dependency: pip install {pip_pkg}\n"
        "2. Find your device VID:PID with lsusb and generate udev rules: usb-rea udev VID:PID -o 70-usb-rea.rules\n"
        "3. Copy the rules to /etc/udev/rules.d/, reload udev, and replug the device.\n"
        f"4. Run the driver:     {example}\n"
    )


def _windows_readme(driver_name: str, backend: str, proto: Protocol) -> str:
    has_ids = is_valid_id(proto.vid) and is_valid_id(proto.pid)
    ids = f"{proto.vid:04x}:{proto.pid:04x}" if has_ids else "your device VID:PID"
    example = _example_usage(proto, "run.bat")
    if backend == "hidapi":
        return (
            f"Windows setup ({ids}, hidapi backend)\n"
            "\n"
            "1. Install Python 3.10+ and run: pip install hidapi\n"
            "2. Plug in the device (HID devices work out of the box on Windows, no Zadig needed).\n"
            f"3. Run: {example}\n"
            f"   (or directly: python {driver_name} ...)\n"
        )
    return (
        f"Windows setup ({ids}, pyusb backend)\n"
        "\n"
        "1. Install Python 3.10+ and run: pip install pyusb libusb-package\n"
        f"2. One-time driver setup: open Zadig (https://zadig.akeo.ie), enable Options -> List All Devices, "
        f"select device {ids}, and install WinUSB.\n"
        f"3. Run: {example}\n"
        f"   (or directly: python {driver_name} ...)\n"
    )


def _write_zip_bytes(zf: zipfile.ZipFile, filename: str, data: bytes) -> None:
    info = zipfile.ZipInfo(filename=filename, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    zf.writestr(info, data)


def _write_zip_text(zf: zipfile.ZipFile, filename: str, text: str) -> None:
    _write_zip_bytes(zf, filename, text.encode("utf-8"))


def _is_data_device(proto: Protocol) -> bool:
    return bool(getattr(proto, "bulk_data", None)) and bool(proto.commands)


def _data_setting(proto: Protocol) -> tuple[str, str]:
    ds = getattr(proto, "data_stream", None) or {}
    cmd_name = safe_command_name(ds.get("command") or (proto.commands[0].name if proto.commands else "dpi"), "dpi").replace(" ", "_")
    by_val = ds.get("bytes_by_value") or {}
    default_val = sorted(by_val)[len(by_val) // 2] if by_val else 100.0
    return cmd_name, f"{default_val:g}"


def _windows_data_readme(proto: Protocol, has_firmware: bool) -> str:
    has_ids = is_valid_id(proto.vid) and is_valid_id(proto.pid)
    ids = f"{proto.vid:04x}:{proto.pid:04x}" if has_ids else "your device VID:PID"
    cname, dval = _data_setting(proto)
    fw_note = (
        "\nNote: firmware.bin is included in this folder. "
        "scan.py uploads it automatically before scanning.\n"
        if has_firmware else
        "\nNote: no firmware file is included. If your scanner needs firmware after power-on, "
        "copy its firmware file into this folder and name it firmware.bin, "
        "or create the package again with --firmware PATH.\n"
    )
    return (
        f"Windows setup ({ids})\n\n"
        "1. Install Python 3.10+ from https://www.python.org/downloads/\n"
        "   Check the box 'Add python.exe to PATH' during installation.\n\n"
        "2. Open Command Prompt and install the USB libraries:\n"
        "   pip install pyusb libusb-package\n\n"
        "3. One-time driver setup with Zadig (https://zadig.akeo.ie):\n"
        f"   a) Plug in the device ({ids}).\n"
        "   b) Open Zadig.\n"
        "   c) Click Options -> List All Devices.\n"
        f"   d) Select your device ({ids}) in the dropdown.\n"
        "   e) Set the target driver to WinUSB and click Install Driver (or Replace Driver).\n\n"
        "4. Scan:\n"
        "   Double-click run.bat (it asks for the setting and saves scan.png in this folder),\n"
        f"   or run from Command Prompt: python scan.py --{cname} {dval} --out scan.png\n"
        + fw_note
    )


def _linux_data_readme(rules_name: str | None, proto: Protocol, has_firmware: bool) -> str:
    cname, dval = _data_setting(proto)
    fw_note = (
        "\nfirmware.bin is included in this folder and uploaded automatically by scan.py.\n"
        if has_firmware else
        "\nNote: no firmware file is included. If your scanner needs firmware, copy it into this folder "
        "as firmware.bin, or create the package again with --firmware PATH.\n"
    )
    if rules_name:
        return (
            "1. Install dependency: pip install pyusb\n"
            f"2. Copy udev rule:     sudo cp {rules_name} /etc/udev/rules.d/\n"
            "3. Reload udev rules:  sudo udevadm control --reload-rules && sudo udevadm trigger\n"
            "4. Unplug and replug the USB device.\n"
            f"5. Run a scan:         python3 scan.py --{cname} {dval} --out scan.png\n"
            + fw_note
        )
    return (
        "1. Install dependency: pip install pyusb\n"
        "2. Find your device VID:PID with lsusb and generate udev rules: usb-rea udev VID:PID -o 70-usb-rea.rules\n"
        "3. Copy the rules to /etc/udev/rules.d/, reload udev, and replug the device.\n"
        f"4. Run a scan:         python3 scan.py --{cname} {dval} --out scan.png\n"
        + fw_note
    )


def build_bundle(
    proto: Protocol,
    *,
    target_os: str,
    backend: str = "pyusb",
    slug: str | None = None,
    device_name: str | None = None,
    firmware: str | None = None,
) -> tuple[str, bytes]:
    """Build an in-memory ZIP bundle for Linux or Windows and return (zip_filename, zip_bytes)."""
    if target_os not in TARGET_OSES:
        raise ValueError(f"Unsupported target OS {target_os!r}. Use 'linux' or 'windows'.")
    if backend not in BACKENDS:
        raise ValueError(f"Unsupported backend {backend!r}. Use 'pyusb' or 'hidapi'.")

    safe_slug = sanitize_slug(slug)
    is_data = _is_data_device(proto) and backend == "pyusb"
    driver_name = "scan.py" if is_data else f"{safe_slug}_driver.py"
    if is_data or firmware is not None:
        from .sane_firmware import prepare_firmware
        prepare_firmware(proto, firmware)
    driver_src = generate_driver(proto, backend=backend)
    fw_bytes = getattr(proto, "_firmware_bytes", None)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        _write_zip_text(zf, driver_name, driver_src)
        if fw_bytes:
            _write_zip_bytes(zf, "firmware.bin", fw_bytes)
        if target_os == "linux":
            zip_name = f"{safe_slug}-linux.zip"
            if is_valid_id(proto.vid) and is_valid_id(proto.pid):
                rules_name = udev_filename(proto.vid, proto.pid)
                rules_text = generate_udev_rules(
                    proto.vid,
                    proto.pid,
                    device_name=device_name,
                    filename=rules_name,
                )
                _write_zip_text(zf, rules_name, rules_text)
            else:
                rules_name = None
                _write_zip_text(
                    zf,
                    "udev-rules.txt",
                    "No VID:PID was found in this capture.\n"
                    "Run lsusb to find VID:PID, then run: usb-rea udev VID:PID -o 70-usb-rea.rules\n",
                )
            readme = (_linux_data_readme(rules_name, proto, bool(fw_bytes))
                      if is_data else _linux_readme(driver_name, rules_name, backend, proto))
            _write_zip_text(zf, "README.txt", readme)
        else:
            zip_name = f"{safe_slug}-windows.zip"
            if is_data:
                cname, dval = _data_setting(proto)
                run_bat = (
                    "@echo off\r\n"
                    "setlocal\r\n"
                    'if not "%~1"=="" (\r\n'
                    '  python "%~dp0scan.py" %*\r\n'
                    "  exit /b %ERRORLEVEL%\r\n"
                    ")\r\n"
                    f"set VAL={dval}\r\n"
                    f'set /p VAL="Enter {cname} (default {dval}): "\r\n'
                    f'python "%~dp0scan.py" --{cname} %VAL% --out "%~dp0scan.png"\r\n'
                    "pause\r\n"
                )
                _write_zip_text(zf, "run.bat", run_bat)
                _write_zip_text(zf, "README-windows.txt", _windows_data_readme(proto, bool(fw_bytes)))
            else:
                run_bat = f'@echo off\r\npython "%~dp0{driver_name}" %*\r\n'
                _write_zip_text(zf, "run.bat", run_bat)
                _write_zip_text(zf, "README-windows.txt", _windows_readme(driver_name, backend, proto))

    return zip_name, buf.getvalue()
