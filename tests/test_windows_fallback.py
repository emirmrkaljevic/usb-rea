"""Tests for cross-platform pyusb libusb_package fallback and OS-aware messages."""
from __future__ import annotations

import ast
import sys
import types

import pytest

from usb_rea.infer import Command, Field, Protocol
from usb_rea.scaffold import generate
from usb_rea.ui import control as ui_control


def _sample_proto() -> Protocol:
    return Protocol(
        vid=0x1038,
        pid=0x1824,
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


def test_generated_pyusb_driver_has_libusb_fallback_and_parses():
    proto = _sample_proto()
    src = generate(proto, backend="pyusb")
    ast.parse(src)
    assert "libusb_package" in src
    assert "get_libusb1_backend" in src
    assert "NoBackendError" in src
    assert "NotImplementedError" in src


def test_generated_pyusb_driver_uses_libusb_package_when_no_backend(monkeypatch):
    proto = _sample_proto()
    src = generate(proto, backend="pyusb")

    class FakeNoBackendError(Exception):
        pass

    class FakeUSBError(Exception):
        pass

    sentinel_backend = object()
    sentinel_dev = object()
    calls = []

    def fake_find(**kwargs):
        calls.append(kwargs)
        if "backend" not in kwargs:
            raise FakeNoBackendError("No backend available")
        assert kwargs["backend"] is sentinel_backend
        return sentinel_dev

    fake_usb = types.ModuleType("usb")
    fake_usb_core = types.ModuleType("usb.core")
    fake_usb_core.find = fake_find
    fake_usb_core.NoBackendError = FakeNoBackendError
    fake_usb_core.USBError = FakeUSBError
    fake_usb.core = fake_usb_core

    fake_lp = types.ModuleType("libusb_package")
    fake_lp.get_libusb1_backend = lambda: sentinel_backend

    monkeypatch.setitem(sys.modules, "usb", fake_usb)
    monkeypatch.setitem(sys.modules, "usb.core", fake_usb_core)
    monkeypatch.setitem(sys.modules, "libusb_package", fake_lp)

    ns: dict = {}
    exec(compile(src, "driver.py", "exec"), ns)
    got = ns["_find_device"](proto.vid, proto.pid)
    assert got is sentinel_dev
    assert len(calls) == 2
    assert "backend" not in calls[0]
    assert calls[1]["backend"] is sentinel_backend


def test_generated_pyusb_driver_windows_no_backend_message(monkeypatch):
    proto = _sample_proto()
    src = generate(proto, backend="pyusb")

    class FakeNoBackendError(Exception):
        pass

    class FakeUSBError(Exception):
        pass

    fake_usb = types.ModuleType("usb")
    fake_usb_core = types.ModuleType("usb.core")
    fake_usb_core.find = lambda **kw: (_ for _ in ()).throw(FakeNoBackendError("No backend"))
    fake_usb_core.NoBackendError = FakeNoBackendError
    fake_usb_core.USBError = FakeUSBError
    fake_usb.core = fake_usb_core

    monkeypatch.setitem(sys.modules, "usb", fake_usb)
    monkeypatch.setitem(sys.modules, "usb.core", fake_usb_core)
    monkeypatch.setitem(sys.modules, "libusb_package", None)
    monkeypatch.setattr(sys, "platform", "win32")

    ns: dict = {}
    exec(compile(src, "driver.py", "exec"), ns)
    with pytest.raises(RuntimeError, match="pip install libusb-package"):
        ns["_find_device"](proto.vid, proto.pid)


def test_control_permission_message_is_os_aware(monkeypatch):
    monkeypatch.setattr(ui_control.sys, "platform", "linux")
    assert "udev" in ui_control._permission_error_message().lower()
    monkeypatch.setattr(ui_control.sys, "platform", "win32")
    msg = ui_control._permission_error_message()
    assert "Zadig" in msg
    assert "hidapi" in msg


def test_control_find_pyusb_device_uses_libusb_package(monkeypatch):
    class FakeNoBackendError(Exception):
        pass

    sentinel_backend = object()
    sentinel_dev = object()

    class FakeCore:
        NoBackendError = FakeNoBackendError

        @staticmethod
        def find(**kwargs):
            if "backend" not in kwargs:
                raise FakeNoBackendError("No backend")
            return sentinel_dev if kwargs["backend"] is sentinel_backend else None

    fake_lp = types.ModuleType("libusb_package")
    fake_lp.get_libusb1_backend = lambda: sentinel_backend
    monkeypatch.setitem(sys.modules, "libusb_package", fake_lp)

    assert ui_control._find_pyusb_device(FakeCore, 0x1234, 0x5678) is sentinel_dev
