"""Tests for usb-rea doctor across Linux and Windows environments."""
from __future__ import annotations

import json

from usb_rea import cli, doctor


def test_doctor_linux_output_and_cli(monkeypatch, capsys):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/dumpcap" if name == "dumpcap" else None)
    monkeypatch.setattr(doctor.glob, "glob", lambda pattern: ["/dev/usbmon0", "/dev/usbmon1"])
    monkeypatch.setattr(doctor.os.path, "exists", lambda p: p == "/dev/usbmon0")
    monkeypatch.setattr(doctor.os, "access", lambda p, mode: True)

    rep = doctor.run_doctor("linux")
    assert rep["os"] == "linux"
    by_name = {c["name"]: c for c in rep["checks"]}
    assert by_name["python"]["ok"] is True
    assert by_name["capture"]["ok"] is True
    assert "dumpcap" in by_name["capture"]["detail"]
    assert by_name["permissions"]["ok"] is True

    text = doctor.format_doctor(rep)
    assert "usb-rea doctor (linux)" in text
    assert "dumpcap" in text

    rc = cli.main(["doctor", "--json"])
    assert rc == 0
    parsed = json.loads(capsys.readouterr().out)
    assert "os" in parsed and "checks" in parsed


def test_doctor_windows_with_and_without_usbpcap(monkeypatch):
    monkeypatch.setattr(doctor.capture, "find_usbpcap_exe", lambda: None)
    rep_missing = doctor.run_doctor("win32")
    assert rep_missing["os"] == "windows"
    by_name = {c["name"]: c for c in rep_missing["checks"]}
    assert by_name["capture"]["ok"] is False
    assert "USBPcap" in by_name["capture"]["hint"]
    assert "Zadig" in by_name["permissions"]["hint"]

    monkeypatch.setattr(doctor.capture, "find_usbpcap_exe", lambda: r"C:\Program Files\USBPcap\USBPcapCMD.exe")
    monkeypatch.setattr(doctor.capture, "list_usbpcap_hubs", lambda: [r"\\.\USBPcap1", r"\\.\USBPcap2"])
    rep_ok = doctor.run_doctor("win32")
    by_name_ok = {c["name"]: c for c in rep_ok["checks"]}
    assert by_name_ok["capture"]["ok"] is True
    assert "2 hub(s)" in by_name_ok["capture"]["detail"]


def test_doctor_wsl_without_usbmon_points_to_windows(monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/dumpcap" if name == "dumpcap" else None)
    monkeypatch.setattr(doctor.glob, "glob", lambda pattern: [])
    monkeypatch.setattr(doctor.os.path, "isdir", lambda p: False)
    monkeypatch.setattr(doctor, "_is_wsl", lambda: True)
    check = doctor._check_capture("linux")
    assert not check["ok"]
    assert "usbmon" in check["detail"]
    assert "WSL2" in check["hint"] and "modprobe" not in check["hint"]


def test_doctor_plain_linux_without_usbmon_keeps_modprobe_hint(monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/dumpcap" if name == "dumpcap" else None)
    monkeypatch.setattr(doctor.glob, "glob", lambda pattern: [])
    monkeypatch.setattr(doctor.os.path, "isdir", lambda p: False)
    monkeypatch.setattr(doctor, "_is_wsl", lambda: False)
    assert "modprobe usbmon" in doctor._check_capture("linux")["hint"]
