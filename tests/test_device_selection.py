"""Choosing one USB device out of a capture that contains several."""
import json
import struct
import time

import pytest

from usb_rea import devices
from usb_rea.cli import main
from usb_rea.pcap import read_transfers
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.synth import UsbmonWriter

T0 = 1_700_000_000.0
BT = chr(96)


def _descriptor(vid, pid, cls=0):
    return struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, cls, 0, 0, 64, vid, pid, 0x0100, 1, 2, 3, 1)


def _enum(w, ts, bus, dev, vid, pid, cls=0):
    w.bus, w.dev = bus, dev
    w.control_in(ts, struct.pack("<BBHHH", 0x80, 6, 0x0100, 0, 18), _descriptor(vid, pid, cls))


def multi(tmp_path, descriptors=True, name="multi.pcap"):
    """Hub + mouse + target lamp (bus 1 addr 7) + bulk scanner (bus 2 addr 4)."""
    w = UsbmonWriter()
    if descriptors:
        _enum(w, T0, 1, 1, 0x1D6B, 0x0002, cls=9)
        _enum(w, T0 + 0.1, 1, 3, 0x046D, 0xC077)
        _enum(w, T0 + 0.2, 1, 7, 0x1234, 0x5678)
        _enum(w, T0 + 0.3, 2, 4, 0x04B8, 0x0131)
    w.bus, w.dev = 1, 3
    for i in range(40):
        w.in_(T0 + 1 + i * 0.05, 0x81, bytes([0, i % 3, 0, 0]))
    w.bus, w.dev = 1, 1
    for i in range(5):
        w.in_(T0 + 1 + i * 0.3, 0x81, b"\x02")
    w.bus, w.dev = 2, 0
    for i in range(3):
        w.control_out(T0 + 0.5 + i * 0.1, struct.pack("<BBHHH", 0x00, 5, i + 1, 0, 0), b"")
    marks = []
    for i, v in enumerate((0x10, 0x40, 0x80, 0xBF)):
        ts = T0 + 3 + i * 2
        marks.append({"label": f"brightness {v}", "start": ts - 0.05})
        w.bus, w.dev = 1, 7
        body = bytes([0xAA, 0x01, v, i])
        w.out(ts, 0x01, body + bytes([sum(body) & 0xFF]))
    w.bus, w.dev = 2, 4
    for i in range(300):
        w.in_(T0 + 2 + i * 0.01, 0x82, b"\x00" * 512, xtype=3)
        if i % 10 == 0:
            w.out(T0 + 2 + i * 0.01, 0x02, b"\x00" * 1024)
    p = tmp_path / name
    w.save(p)
    m = tmp_path / (name + ".actions.json")
    m.write_text(json.dumps(marks))
    return p, m


def _snapshot(tmp_path):
    root = tmp_path / "sysfs"
    root.mkdir()
    rows = [("usb1", "1d6b", "0002", 1, 1, "09", "Linux", "xHCI Host Controller"),
            ("1-2", "046d", "c077", 1, 3, "00", "Logitech", "USB Mouse"),
            ("1-3", "1234", "5678", 1, 7, "ff", "Acme", "Lamp"),
            ("2-1", "04b8", "0131", 2, 4, "00", "EPSON", "Scanner")]
    for n, vid, pid, bus, dev, cls, man, prod in rows:
        d = root / n
        d.mkdir()
        for k, v in dict(idVendor=vid, idProduct=pid, busnum=str(bus), devnum=str(dev),
                         bDeviceClass=cls, manufacturer=man, product=prod).items():
            (d / k).write_text(v + "\n")
    (root / "1-3_iface").mkdir()  # interface dirs are skipped by name; ":" is not allowed on Windows
    return root


def test_parse_selector():
    assert devices.parse_selector("04b8:0131") == ("vidpid", (0x04B8, 0x0131))
    assert devices.parse_selector("1.4") == ("busaddr", (1, 4))
    assert devices.parse_selector("7") == ("addr", (7,))
    assert devices.parse_selector(7) == ("addr", (7,))
    with pytest.raises(ValueError):
        devices.parse_selector("scanner")


def test_sysfs_snapshot_and_resolve(tmp_path):
    root = _snapshot(tmp_path)
    snap = devices.snapshot_connected(root)
    assert sorted(d["name"] for d in snap) == sorted(["Linux xHCI Host Controller", "Logitech USB Mouse", "Acme Lamp", "EPSON Scanner"])
    assert [s["hub"] for s in snap if s["name"].startswith("Linux")] == [True] and not any(s["hub"] for s in snap if s["name"] == "Acme Lamp")
    d = devices.resolve_connected("04b8:0131", root)
    assert (d["bus"], d["devnum"]) == (2, 4)
    assert devices.resolve_connected("1.7", root)["pid"] == 0x5678
    assert devices.resolve_connected("dead:beef", root) is None


@pytest.mark.parametrize("descriptors", [True, False])
def test_auto_pick_prefers_commands_near_markers(tmp_path, descriptors):
    cap, marks = multi(tmp_path, descriptors)
    if not descriptors:
        devices.write_sidecar(cap, devices.snapshot_connected(_snapshot(tmp_path)))
    proto = analyze(cap, marks)
    assert (proto.bus, proto.address) == (1, 7)
    assert (proto.vid, proto.pid) == (0x1234, 0x5678)
    text = render(proto, str(cap))
    assert "Device: " + BT + "1234:5678" + BT in text
    assert "0000:0000" not in text


def test_unknown_ids_are_not_shown_as_zeros(tmp_path):
    cap, marks = multi(tmp_path, descriptors=False)
    proto = analyze(cap, marks)
    text = render(proto, str(cap))
    assert "0000:0000" not in text
    assert "VID:PID unknown, replug the device during capture to record it" in text


def test_explicit_device_by_vidpid_and_busaddr(tmp_path):
    cap, marks = multi(tmp_path, descriptors=False)
    devices.write_sidecar(cap, devices.snapshot_connected(_snapshot(tmp_path)))
    proto = analyze(cap, marks, "04b8:0131")
    assert (proto.bus, proto.address) == (2, 4)
    proto = analyze(cap, marks, "1.3")
    assert (proto.bus, proto.address) == (1, 3)
    with pytest.raises(ValueError, match="not found"):
        analyze(cap, marks, "beef:0001")


def test_sidecar_selected_device_is_used(tmp_path):
    cap, marks = multi(tmp_path, descriptors=False)
    snap = devices.snapshot_connected(_snapshot(tmp_path))
    devices.write_sidecar(cap, snap, next(s for s in snap if s["pid"] == 0x0131))
    proto = analyze(cap, marks)
    assert (proto.bus, proto.address) == (2, 4)
    assert (proto.vid, proto.pid) == (0x04B8, 0x0131)


def test_cli_device_option(tmp_path, capsys):
    cap, marks = multi(tmp_path)
    out = tmp_path / "r.md"
    assert main(["report", str(cap), "-m", str(marks), "-o", str(out), "--device", "1234:5678"]) == 0
    assert "Device: " + BT + "1234:5678" + BT in out.read_text()
    rc = main(["report", str(cap), "-o", str(out)])
    err = capsys.readouterr().err
    if rc != 0:
        assert "--device" in err and "Devices in this capture" in err
    assert "0000:0000" not in out.read_text()


def test_capture_start_device_records_its_bus(tmp_path, monkeypatch):
    from usb_rea import capture
    root = _snapshot(tmp_path)
    monkeypatch.setattr(devices, "SYSFS", root)
    seen = {}

    def fake_start(out, bus=0, workdir="."):
        seen["bus"] = bus
        return 4242

    monkeypatch.setattr(capture, "start", fake_start)
    monkeypatch.chdir(tmp_path)
    assert main(["capture", "start", "-o", "scan.pcapng", "--device", "04b8:0131"]) == 0
    assert seen["bus"] == 2
    side = json.loads((tmp_path / "scan.pcapng.devices.json").read_text())
    assert side["selected"]["pid"] == 0x0131
    assert len(side["devices"]) == 4
    assert main(["capture", "start", "-o", "all.pcapng"]) == 0
    assert seen["bus"] == 0
    side = json.loads((tmp_path / "all.pcapng.devices.json").read_text())
    assert side["selected"] is None and len(side["devices"]) == 4
    assert main(["capture", "start", "-o", "x.pcapng", "--device", "beef:0001"]) == 2


def test_large_bulk_capture_is_filtered_early(tmp_path):
    cap, marks = multi(tmp_path)
    start = time.monotonic()
    proto = analyze(cap, marks, "1.7")
    assert time.monotonic() - start < 10
    assert proto.address == 7
    found = devices.list_devices(read_transfers(cap))
    assert {(d.bus, d.address) for d in found} >= {(1, 1), (1, 3), (1, 7), (2, 4)}
