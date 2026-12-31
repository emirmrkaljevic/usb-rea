"""Tests for Linux/Windows driver ZIP bundles and /api/export/bundle endpoint."""
from __future__ import annotations

import ast
import io
import json
import threading
import urllib.error
import urllib.request
import zipfile

import pytest

from usb_rea.bundle import build_bundle, host_os, sanitize_slug
from usb_rea.infer import Command, Field, Protocol
from usb_rea.ui.server import create_server


def _sample_proto(vid: int | None = 0x1038, pid: int | None = 0x1824) -> Protocol:
    return Protocol(
        vid=vid,
        pid=pid,
        commands=[
            Command(
                name="speed",
                endpoint=0x01,
                xfer_type=1,
                setup=None,
                length=4,
                fields=[
                    Field(offset=0, kind="const", const=0xAA),
                    Field(offset=1, kind="command", const=0x01),
                    Field(offset=2, kind="value", scale=1.0, bias=0.0, index=0),
                    Field(offset=3, kind="const", const=0x55),
                ],
                confidence=1.0,
                frames=[1, 2],
                samples=[("speed 10", "aa 01 0a 55", 1), ("speed 50", "aa 01 32 55", 2)],
            )
        ],
    )


def test_host_os_detection():
    assert host_os("win32") == "windows"
    assert host_os("cygwin") == "linux"
    assert host_os("darwin") == "macos"
    assert host_os("linux") == "linux"


def test_sanitize_slug_strict():
    assert sanitize_slug("SteelSeries Rival 3.pcapng") == "steelseries_rival_3"
    assert sanitize_slug("../../etc/passwd") == "passwd"
    assert sanitize_slug("   ...   ") == "device"
    assert sanitize_slug("fan-01_test") == "fan-01_test"


@pytest.mark.parametrize("backend", ["pyusb", "hidapi"])
def test_build_linux_bundle(backend):
    proto = _sample_proto()
    name, data = build_bundle(proto, target_os="linux", backend=backend, slug="My Fan!?.pcapng", device_name="Demo Fan")
    assert name == "my_fan-linux.zip"
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        assert names == {"my_fan_driver.py", "70-usb-rea-1038-1824.rules", "README.txt"}
        drv = zf.read("my_fan_driver.py").decode("utf-8")
        ast.parse(drv)
        rules = zf.read("70-usb-rea-1038-1824.rules").decode("utf-8")
        assert 'idVendor}=="1038"' in rules or 'ATTR{idVendor}=="1038"' in rules
        readme = zf.read("README.txt").decode("utf-8")
        assert "udevadm" in readme
        assert ("pip install hidapi" if backend == "hidapi" else "pip install pyusb") in readme


def test_build_linux_bundle_without_vid_pid():
    proto = _sample_proto(vid=None, pid=None)
    name, data = build_bundle(proto, target_os="linux", backend="pyusb", slug="mystery")
    assert name == "mystery-linux.zip"
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert set(zf.namelist()) == {"mystery_driver.py", "udev-rules.txt", "README.txt"}


@pytest.mark.parametrize("backend", ["pyusb", "hidapi"])
def test_build_windows_bundle(backend):
    proto = _sample_proto()
    name, data = build_bundle(proto, target_os="windows", backend=backend, slug="Rival 3")
    assert name == "rival_3-windows.zip"
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        assert names == {"rival_3_driver.py", "run.bat", "README-windows.txt"}
        drv = zf.read("rival_3_driver.py").decode("utf-8")
        ast.parse(drv)
        bat = zf.read("run.bat").decode("utf-8")
        assert "@echo off" in bat
        assert 'python "%~dp0rival_3_driver.py" %*' in bat
        readme = zf.read("README-windows.txt").decode("utf-8")
        assert "1038:1824" in readme
        if backend == "pyusb":
            assert "libusb-package" in readme
            assert "Zadig" in readme
        else:
            assert "pip install hidapi" in readme
            assert "no Zadig needed" in readme


def test_build_bundle_rejects_invalid_params():
    proto = _sample_proto()
    with pytest.raises(ValueError, match="Unsupported target OS"):
        build_bundle(proto, target_os="freebsd", backend="pyusb")
    with pytest.raises(ValueError, match="Unsupported backend"):
        build_bundle(proto, target_os="windows", backend="raw")


def test_http_export_bundle_and_host_os_state():
    httpd, state = create_server(host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        # /api/state exposes host_os
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state") as r:
            snap = json.loads(r.read().decode("utf-8"))
            assert snap["host_os"] in {"linux", "windows", "macos"}

        # Attach a sample protocol directly to test HTTP bundle export
        with state._lock:
            state.protocol = _sample_proto()
            state.filename = "fan_demo.pcapng"

        for target_os in ("linux", "windows"):
            for backend in ("pyusb", "hidapi"):
                url = f"http://127.0.0.1:{port}/api/export/bundle?os={target_os}&backend={backend}"
                with urllib.request.urlopen(url) as r:
                    assert r.status == 200
                    assert r.headers.get("Content-Type") == "application/zip"
                    cd = r.headers.get("Content-Disposition") or ""
                    assert f"fan_demo-{target_os}.zip" in cd
                    raw = r.read()
                    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                        assert "fan_demo_driver.py" in zf.namelist()

        # Invalid os / backend returns 400
        for bad in ("os=plan9&backend=pyusb", "os=windows&backend=bogus"):
            with pytest.raises(urllib.error.HTTPError) as exc_info:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/export/bundle?{bad}")
            assert exc_info.value.code == 400
    finally:
        httpd.shutdown()
        httpd.server_close()
        state.cleanup()
        t.join(timeout=3)

def test_http_state_default_backend():
    hid = _sample_proto()
    bulk = _sample_proto()
    bulk.commands[0].xfer_type = 3
    hid_control = _sample_proto()
    hid_control.commands[0].xfer_type = 2
    hid_control.commands[0].endpoint = 0
    hid_control.commands[0].setup = bytes([0x21, 0x09, 0x02, 0x03, 0x00, 0x00, 0x04, 0x00])

    httpd, state = create_server(host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        for proto, expected in ((None, "pyusb"), (hid, "hidapi"), (bulk, "pyusb"),
                                (hid_control, "hidapi"), (Protocol(vid=1, pid=2, commands=[]), "pyusb")):
            with state._lock:
                state.protocol = proto
                state.filename = "device.pcapng"
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state") as r:
                snap = json.loads(r.read().decode("utf-8"))
            assert snap["default_backend"] == expected
            assert snap["suggested_backend"] == expected
    finally:
        httpd.shutdown()
        httpd.server_close()
        state.cleanup()
        t.join(timeout=3)


def test_bundle_readme_example_sanitizes_command_name():
    from usb_rea.bundle import safe_command_name
    hostile = 'mode\r\necho injected & calc | whoami %PATH% ^ "x"'
    proto = _sample_proto()
    proto.commands[0].name = hostile
    for target, readme_name, runner in (("linux", "README.txt", "python3 fan_driver.py"),
                                        ("windows", "README-windows.txt", "run.bat")):
        _, data = build_bundle(proto, target_os=target, slug="fan")
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            readme = zf.read(readme_name).decode("utf-8")
        assert "\r" not in readme
        assert f"{runner} mode echo injected calc whoami path x 50" in readme.splitlines()[-1] or \
            any(f"{runner} mode echo injected calc whoami path x 50" in ln for ln in readme.splitlines())
        example = next(ln for ln in readme.splitlines() if runner + " " in ln)
        for bad in ("&", "|", "%", "^", '"'):
            assert bad not in example
    assert safe_command_name("\r\n\x00") == "command"
    assert safe_command_name(None) == "command"
    assert safe_command_name("Fan Speed") == "fan speed"
