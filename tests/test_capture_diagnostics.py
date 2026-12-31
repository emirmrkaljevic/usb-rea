"""Live capture must never fail silently: preflight, early tool errors, empty captures."""
from __future__ import annotations

import struct
from pathlib import Path

import pytest

from usb_rea import capture


def _pcap(packets: list[bytes]) -> bytes:
    out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 220)
    for pkt in packets:
        out += struct.pack("<IIII", 0, 0, len(pkt), len(pkt)) + pkt
    return out


def _usbmon(dev: int, data: bytes = b"", event: bytes = b"C", ep: int = 0x81) -> bytes:
    hdr = struct.pack("<QcBBBHccqiiII8s", 1, event, 3, ep, dev, 1, b"\xff", b"\x00", 0, 0, 0, len(data), len(data), b"\0" * 8)
    return hdr + b"\0" * 16 + data


def test_empty_capture_message_for_empty_file(tmp_path, monkeypatch):
    monkeypatch.setattr(capture.sys, "platform", "linux")
    p = tmp_path / "c.pcap"
    p.write_bytes(_pcap([]))
    msg = capture.empty_capture_message(p)
    assert msg and msg.startswith("Nothing was recorded")
    assert "sudo modprobe usbmon" in msg
    assert "setfacl" in msg


def test_empty_capture_message_windows_lists_admin_and_reboot(tmp_path, monkeypatch):
    monkeypatch.setattr(capture.sys, "platform", "win32")
    p = tmp_path / "c.pcap"
    p.write_bytes(b"")
    msg = capture.empty_capture_message(p)
    assert "Administrator" in msg and "reboot" in msg.lower()


def test_capture_with_device_traffic_has_no_message(tmp_path):
    p = tmp_path / "c.pcap"
    p.write_bytes(_pcap([_usbmon(5, b"\x01\x02")]))
    assert capture.empty_capture_message(p) is None


def test_hub_only_capture_is_reported(tmp_path):
    desc = bytes([18, 1, 0, 2, 9, 0, 0, 64]) + b"\0" * 10
    p = tmp_path / "c.pcap"
    p.write_bytes(_pcap([_usbmon(1, desc)]))
    msg = capture.empty_capture_message(p)
    assert msg and "hub traffic" in msg


def test_linux_preflight_missing_usbmon(monkeypatch, tmp_path):
    monkeypatch.setattr(capture.Path, "glob", lambda self, pat: iter(()))
    monkeypatch.setattr(capture.Path, "is_dir", lambda self: False)
    with pytest.raises(RuntimeError, match="sudo modprobe usbmon"):
        capture.linux_preflight()


def test_linux_preflight_permission(monkeypatch):
    monkeypatch.setattr(capture.Path, "glob", lambda self, pat: iter([Path("/dev/usbmon0")]))
    monkeypatch.setattr(capture.os, "access", lambda p, m: False)
    monkeypatch.setattr(capture.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(capture.shutil, "which", lambda n: None)
    with pytest.raises(PermissionError, match="setfacl"):
        capture.linux_preflight()


def test_windows_preflight_no_hubs(monkeypatch):
    monkeypatch.setattr(capture, "find_usbpcap_exe", lambda: "USBPcapCMD.exe")
    monkeypatch.setattr(capture, "list_usbpcap_hubs", lambda: [])
    with pytest.raises(RuntimeError, match="Reboot Windows"):
        capture.windows_preflight(0)


def test_windows_preflight_all_hubs(monkeypatch):
    monkeypatch.setattr(capture, "find_usbpcap_exe", lambda: "USBPcapCMD.exe")
    monkeypatch.setattr(capture, "list_usbpcap_hubs", lambda: [r"\\.\USBPcap2", r"\\.\USBPcap1"])
    assert capture.windows_preflight(0) == [1, 2]
    assert capture.windows_preflight(3) == [3]


def test_merge_pcap_files(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.write_bytes(_pcap([_usbmon(2, b"a")]))
    b.write_bytes(_pcap([_usbmon(3, b"b"), _usbmon(3, b"c")]))
    out = tmp_path / "out.pcap"
    capture.merge_captures([str(a), str(b)], str(out))
    from usb_rea.pcap import iter_packets
    assert len(list(iter_packets(out))) == 3


def test_start_reports_early_tool_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(capture.sys, "platform", "linux")
    monkeypatch.setattr(capture, "linux_preflight", lambda: None)
    script = "import sys; sys.stderr.write('dumpcap: You do not have permission to capture on that device'); sys.exit(1)"
    monkeypatch.setattr(capture, "capture_command", lambda out, bus=0: [__import__("sys").executable, "-c", script])
    with pytest.raises(RuntimeError, match="permission") as ei:
        capture.start(str(tmp_path / "o.pcap"), workdir=str(tmp_path))
    assert "dumpcap" in str(ei.value)


def test_doctor_includes_live_capture_check():
    from usb_rea.doctor import run_doctor
    names = [c["name"] for c in run_doctor()["checks"]]
    assert "live capture" in names
