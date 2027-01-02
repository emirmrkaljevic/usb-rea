"""End-to-end regression test for a firmware-less GT6801 USB scanner (05d8:4002).

Protocol ground truth from SANE sane-backends (https://gitlab.com/sane-project/backends):
- backend/gt68xx_devices.c: 0x05d8:0x4002 (Mustek BearPaw 1200 CU / Artec Ultima 2000),
  mustek_gt6801_command_set (bmRequestType=0x40, bRequest=0x01, memory_write=0x2009,
  memory_read=0x200a, send_cmd=0x2010/wIndex=0x3f40, recv_res=0x2011/wIndex=0x3f00).
- backend/gt68xx_gt6801.c: gt6801_download_firmware sends 64-byte vendor control OUT blocks
  (wValue=0x2009, wIndex=addr) with 64-byte memory_read checks (wValue=0x200a), then boot_req
  (69 01 c0 1c).
- backend/gt68xx_generic.c: gt68xx_generic_setup_scan builds a 64-byte command packet (20 01 ...)
  with xdpi (u16le) at bytes 12-13, scan_bpl at 16-17, scan_ys at 18-19, ydpi (u16le) at 22-23,
  and 0x00 padding in bytes 24-63.
- backend/gt68xx_low.c: gt68xx_device_read_raw reads scanned image data over bulk IN.
"""
import json
import os
import stat
import struct
import sys
import time
from pathlib import Path

import pytest

from usb_rea import capture, devices
from usb_rea.cli import main
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter
from usb_rea.ui.server import UIState

BT = chr(96)


def make_gt6801_capture(
    out_pcap: Path,
    mark_times: list[tuple[str, float]],
    *,
    reenumerate: bool = False,
    upload_every_scan: bool = True,
) -> None:
    """Build a usbmon pcap of a GT6801 (05d8:4002) scan session with unrelated bus-1 devices."""
    w = UsbmonWriter(bus=1, dev=7)

    def dev_req(ts, bus, dev, payload64, reply_cmd=None):
        w.bus, w.dev = bus, dev
        setup_out = struct.pack("<BBHHH", 0x40, 0x01, 0x2010, 0x3F40, 64)
        w.control_out(ts, setup_out, payload64)
        setup_in = struct.pack("<BBHHH", 0xC0, 0x01, 0x2011, 0x3F00, 64)
        rep = bytearray(64)
        rep[0] = 0x00
        rep[1] = payload64[0] if reply_cmd is None else reply_cmd
        w.control_in(ts + 0.002, setup_in, bytes(rep))

    def cmd_pkt(b0, b1=0x01, extra=b""):
        buf = bytearray(64)
        buf[0] = b0
        buf[1] = b1
        buf[2:2 + len(extra)] = extra
        return bytes(buf)

    def setup_scan_pkt(dpi: int) -> bytes:
        buf = bytearray(64)
        buf[0x00] = 0x20
        buf[0x01] = 0x01
        struct.pack_into("<HHHH", buf, 0x02, 307, 7062, 0, 5125)
        buf[0x0A] = 0x08
        buf[0x0B] = 0x20
        struct.pack_into("<H", buf, 0x0C, dpi)
        buf[0x0E] = 0x12
        buf[0x0F] = 0x00
        scan_bpl = ((dpi * 8 + 63) // 64) * 64
        scan_ys = dpi * 11
        struct.pack_into("<HH", buf, 0x10, scan_bpl, scan_ys)
        buf[0x14] = 0x07
        buf[0x15] = 0x04
        struct.pack_into("<H", buf, 0x16, dpi)
        return bytes(buf)

    cur_dev = 7
    for i, (label, start_ts) in enumerate(mark_times):
        dpi = int(label.split()[-1])
        ts = start_ts + 0.02

        # Unrelated bus-1 devices: root hub (1.1), keyboard (1.2), mouse (1.3)
        w.bus, w.dev = 1, 1
        w.in_(ts + 0.005, 0x81, b"\x02")
        w.bus, w.dev = 1, 2
        w.in_(ts + 0.01, 0x81, bytes([0, 0, 0x28, 0, 0, 0, 0, 0]))
        w.bus, w.dev = 1, 3
        for m in range(10):
            w.in_(ts + 0.01 + m * 0.02, 0x81, bytes([0, (m % 3) & 0xFF, 0, 0]))

        # Firmware check + 64-byte vendor control OUT download
        need_fw = upload_every_scan or i == 0
        dev_req(ts + 0.02, 1, cur_dev, cmd_pkt(0x50, 0x01, b"\x80"), reply_cmd=0x00 if need_fw else 0x50)
        if need_fw:
            w.bus, w.dev = 1, cur_dev
            for blk in range(128):
                addr = blk * 64
                ft = ts + 0.04 + blk * 0.002
                w.control_out(ft, struct.pack("<BBHHH", 0x40, 0x01, 0x2009, addr, 64),
                              bytes([(blk + b) & 0xFF for b in range(64)]))
                chk = bytearray(64)
                chk[0], chk[1] = 0x00, 0x09
                w.control_in(ft + 0.0005, struct.pack("<BBHHH", 0xC0, 0x01, 0x200A, 0x3F00, 64), bytes(chk))
            dev_req(ts + 0.35, 1, cur_dev, cmd_pkt(0x69, 0x01, b"\xc0\x1c"))
            if reenumerate:
                cur_dev += 1

        # Per-scan setup + bulk IN scan data + stop
        t = ts + 0.40
        dev_req(t, 1, cur_dev, cmd_pkt(0x10, 0x01))
        dev_req(t + 0.01, 1, cur_dev, cmd_pkt(0x25, 0x01, b"\x01"))
        dev_req(t + 0.02, 1, cur_dev, cmd_pkt(0x12, 0x01))
        dev_req(t + 0.03, 1, cur_dev, cmd_pkt(0x24, 0x01))
        dev_req(t + 0.04, 1, cur_dev, cmd_pkt(0x22, 0x01, b"\x00\x00\x00\x00\x00\x00"))
        dev_req(t + 0.05, 1, cur_dev, cmd_pkt(0x76, 0x01, b"\x10\x00\x10\x00\x10\x00"))
        dev_req(t + 0.06, 1, cur_dev, setup_scan_pkt(dpi))
        dev_req(t + 0.07, 1, cur_dev, cmd_pkt(0x43, 0x01))
        for p in range(2):
            dev_req(t + 0.10 + p * 0.03, 1, cur_dev, cmd_pkt(0x35, 0x01))

        w.bus, w.dev = 1, cur_dev
        for c in range(max(4, dpi // 10)):
            w.in_(t + 0.20 + c * 0.01, 0x81, b"\x00" * 4096, xtype=3)

        dev_req(t + 0.50, 1, cur_dev, cmd_pkt(0x42, 0x01))
        dev_req(t + 0.51, 1, cur_dev, cmd_pkt(0x12, 0x01))
        dev_req(t + 0.52, 1, cur_dev, cmd_pkt(0x24, 0x01))

    w.save(out_pcap)


def _make_sysfs(tmp_path: Path) -> Path:
    root = tmp_path / "sysfs"
    root.mkdir()
    rows = [
        ("usb1", "1d6b", "0002", 1, 1, "09", "Linux", "xHCI Host Controller"),
        ("1-2", "046d", "c52b", 1, 2, "00", "Logitech", "USB Keyboard"),
        ("1-3", "046d", "c077", 1, 3, "00", "Logitech", "USB Mouse"),
        ("1-7", "05d8", "4002", 1, 7, "00", "Artec", "Ultima 2000"),
    ]
    for name, vid, pid, bus, dev, cls, man, prod in rows:
        d = root / name
        d.mkdir()
        for k, v in dict(
            idVendor=vid, idProduct=pid, busnum=str(bus), devnum=str(dev),
            bDeviceClass=cls, manufacturer=man, product=prod,
        ).items():
            (d / k).write_text(v + "\n", encoding="utf-8")
    return root


@pytest.mark.skipif(sys.platform.startswith("win"), reason="Linux usbmon/sysfs end-to-end CLI flow")
def test_scanner_full_cli_workflow_with_dumpcap_shim(tmp_path, monkeypatch, capsys):
    root = _make_sysfs(tmp_path)
    monkeypatch.setattr(devices, "SYSFS", root)
    monkeypatch.setattr(capture, "linux_preflight", lambda: None)

    # Shim dumpcap on PATH: waits until SIGTERM/SIGINT, then writes the replayed capture
    # aligned to the real marks written during the session.
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    dumpcap = shim_dir / "dumpcap"
    dumpcap.write_text(
        f"#!{sys.executable}\n"
        "import signal, sys, time\n"
        "out = sys.argv[sys.argv.index('-w') + 1]\n"
        "iface = sys.argv[sys.argv.index('-i') + 1]\n"
        "open(out + '.iface', 'w').write(iface)\n"
        "stop = False\n"
        "def _h(*_): global stop; stop = True\n"
        "signal.signal(signal.SIGTERM, _h)\n"
        "signal.signal(signal.SIGINT, _h)\n"
        "while not stop:\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    dumpcap.chmod(dumpcap.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(shim_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.chdir(tmp_path)

    # 1) capture start --device 05d8:4002
    assert main(["capture", "start", "-o", "scanner.pcapng", "--device", "05d8:4002"]) == 0
    start_out = capsys.readouterr().out
    assert "recording only bus 1" in start_out
    assert "05d8:4002" in start_out
    assert "you do not need to replug" in start_out
    assert (tmp_path / "scanner.pcapng.iface").read_text() == "usbmon1"

    # 2) mark 4 DPI values with realistic spacing
    base = time.time()
    mark_times = []
    for i, dpi in enumerate((50, 75, 100, 150)):
        assert main(["mark", "-m", "scanner.pcapng.actions.json", f"dpi {dpi}"]) == 0
        capsys.readouterr()
        mark_times.append((f"dpi {dpi}", base + i * 2.0))

    # Align mark timestamps to the synthetic scan windows so the test stays fast
    marks = json.loads((tmp_path / "scanner.pcapng.actions.json").read_text())
    for m, (_, ts) in zip(marks, mark_times):
        m["start"] = ts
        m["end"] = None
    (tmp_path / "scanner.pcapng.actions.json").write_text(json.dumps(marks))

    # 3) replay the prepared pcap into scanner.pcapng before stopping (as dumpcap would flush it)
    make_gt6801_capture(tmp_path / "scanner.pcapng", mark_times)
    assert main(["capture", "stop"]) == 0
    stop_out = capsys.readouterr().out
    assert "stopped" in stop_out and "Nothing was recorded" not in stop_out

    # 4) report, scaffold, dissector
    assert main(["report", "scanner.pcapng", "-o", "report.md"]) == 0
    rep_err = capsys.readouterr().err
    assert "05d8:4002" in rep_err and "Artec Ultima 2000" in rep_err
    assert "VID:PID unknown" not in rep_err and "replug" not in rep_err

    assert main(["scaffold", "scanner.pcapng", "-o", "scanner_driver.py"]) == 0
    capsys.readouterr()
    assert main(["dissector", "scanner.pcapng", "-o", "scanner.lua"]) == 0
    capsys.readouterr()

    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert f"Device: {BT}05d8:4002{BT}" in report
    assert "0000:0000" not in report
    assert "## Firmware or data upload" in report
    assert "32768 bytes" in report
    assert "repeats before every action" in report
    assert "## Data transfers" in report
    assert f"## {BT}dpi{BT}" in report
    assert "- Confidence: 100%" in report
    assert "| 12-13 | value | " + BT + "u16le round(value * 1 + 0)" + BT + " |" in report
    assert "| 22-23 | value | " + BT + "u16le round(value * 1 + 0)" + BT + " |" in report
    assert "fewer than 3 samples" not in report
    assert "24-63 | const" in report

    driver = (tmp_path / "scanner_driver.py").read_text(encoding="utf-8")
    compile(driver, "scanner_driver.py", "exec")
    assert "VID = 0x05d8" in driver and "PID = 0x4002" in driver
    assert "def upload_firmware(" in driver
    assert "ctrl_transfer(0x40, 0x01, 0x2009, i, block)" in driver
    assert "def set_dpi(" in driver
    assert "query_control_read_c0010a20" not in driver

    lua = (tmp_path / "scanner.lua").read_text(encoding="utf-8")
    assert "05d8:4002" in lua and "dpi" in lua
    assert "Proto(" in lua


def test_scanner_reenumeration_groups_all_four_actions(tmp_path):
    t0 = 1_798_748_530.0
    mark_times = [(f"dpi {d}", t0 + i * 25.0) for i, d in enumerate((50, 75, 100, 150))]
    cap = tmp_path / "scanner.pcapng"
    marks_path = tmp_path / "scanner.pcapng.actions.json"
    marks_path.write_text(json.dumps([{"label": lb, "start": ts, "end": None} for lb, ts in mark_times]))
    snap = devices.snapshot_connected(_make_sysfs(tmp_path))
    sel = next(d for d in snap if d["vid"] == 0x05D8)
    devices.write_sidecar(cap, snap, sel)
    make_gt6801_capture(cap, mark_times, reenumerate=True)

    proto = analyze(cap, marks_path)
    assert (proto.vid, proto.pid) == (0x05D8, 0x4002)
    assert [c.name for c in proto.commands] == ["dpi"]
    assert proto.commands[0].confidence == 1.0
    assert len({lb for lb, _, _ in proto.commands[0].samples}) == 4
    assert not any("ignored" in n for n in proto.commands[0].notes)
    assert proto.firmware and len(proto.firmware) == 4


def test_scanner_ui_state_uses_sidecar_name_and_ids(tmp_path, monkeypatch):
    # The saved name is a fallback: ignore whichever USB ID database is installed on this machine.
    from usb_rea.ui import summarize
    monkeypatch.setattr(summarize, "_lookup_name", lambda vid, pid: (f"{vid:04x}:{pid:04x}", ""))
    t0 = 1_798_748_530.0
    mark_times = [(f"dpi {d}", t0 + i * 25.0) for i, d in enumerate((50, 75, 100, 150))]
    cap = tmp_path / "scanner.pcapng"
    marks_path = tmp_path / "scanner.pcapng.actions.json"
    marks_path.write_text(json.dumps([{"label": lb, "start": ts, "end": None} for lb, ts in mark_times]))
    snap = devices.snapshot_connected(_make_sysfs(tmp_path))
    sel = next(d for d in snap if d["vid"] == 0x05D8)
    devices.write_sidecar(cap, snap, sel)
    make_gt6801_capture(cap, mark_times)

    ui = UIState()
    try:
        state = ui.load_file(cap)
        assert state["mode"] == "results"
        assert state["summary"]["vid_pid"] == "05d8:4002"
        assert state["summary"]["device_name"] == "Artec Ultima 2000"
        assert [c["name"] for c in state["summary"]["commands"]] == ["dpi"]
    finally:
        ui.reset()


# Verbatim 64-byte setup_scan (opcode 20 01) payloads from a real 05d8:4002 capture
_REAL_PKT94 = {
    50: bytes.fromhex("200100003c00dcfff414846032001200c0010f0003003200" + "00" * 40),
    75: bytes.fromhex("200100003800d8fff81584604b001200c002150003004b00" + "00" * 40),
    100: bytes.fromhex("200100003c00d6fffa1484606400120080031e0003006400" + "00" * 40),
    150: bytes.fromhex("200100003c00d4fffc1484609600120040052d0003009600" + "00" * 40),
}
_REAL_PKT97 = {
    50: bytes.fromhex("200100003c00dcfff414846032001200c0010f0007013200" + "00" * 40),
    75: bytes.fromhex("200100003800d8fff81584604b001200c002150007014b00" + "00" * 40),
    100: bytes.fromhex("200100003c00d6fffa1484606400120080031e0007016400" + "00" * 40),
    150: bytes.fromhex("200100003c00d4fffc1484609600120040052d0007019600" + "00" * 40),
}
_REAL_PKT100 = {
    50: bytes.fromhex("2001a8009c1bdcfff414826032001200c0014d02090032001000" + "00" * 38),
    75: bytes.fromhex("2001a800981bd8fff81582604b001200c002730309004b001000" + "00" * 38),
    100: bytes.fromhex("2001a800961bd6fffa1482606400120080039904090064001000" + "00" * 38),
    150: bytes.fromhex("2001a400981bd4fffc148260960012004005e606090096001000" + "00" * 38),
}


def make_gt6801_real_capture(path: Path, mark_times: list[tuple[str, float]]):
    """Build a 05d8:4002 capture matching the real 102-packet-per-action traffic (no firmware upload)."""
    w = UsbmonWriter(bus=1, dev=7)
    setup_cmd = struct.pack("<BBHHH", 0x40, 0x01, 0x2010, 0x3F40, 64)
    setup_res = struct.pack("<BBHHH", 0xC0, 0x01, 0x2011, 0x3F00, 64)

    seq = [0]

    def send_cmd(ts: float, payload: bytes):
        seq[0] += 1
        w.control_out(ts, setup_cmd, payload)
        w.control_in(ts + 0.001, setup_res, bytes([0x00, payload[0]]) + bytes(62))

    def afe(reg: int, val: int, b4: int = 0x2C, b5: int = 0x06, b6: int = 0x2A, b7: int = 0x04) -> bytes:
        return bytes([0x22, 0x01, reg, val, b4, b5, b6, b7]) + bytes(56)

    def exp(b8: int, b12: int) -> bytes:
        return bytes([0x76, 0x01, 0x04, 0x00, 0x57, 0x01, 0x04, 0x00, b8, 0x01, 0x04, 0x00, b12, 0x01]) + bytes(50)

    jitter = {50: (0x01, 0x05, 0x03, 0), 75: (0x02, 0x04, 0x02, 1), 100: (0x01, 0x05, 0x03, 1), 150: (0x01, 0x05, 0x03, 0)}

    for label, start in mark_times:
        dpi = int(label.split()[1])
        j1, j13, j15, ej = jitter[dpi]
        t = start + 0.5
        for p in range(1, 26):
            if p in (1, 2):
                pl = afe(0x26, j1)
            elif p in (13, 14):
                pl = afe(0x2C, j13, 0x32, 0x03, 0x30, 0x03)
            elif p in (15, 16):
                pl = afe(0x2D, 0x05, 0x32, 0x02, 0x31, j15)
            else:
                pl = afe(0x26 + ((p * 3 + 2) % 8), 0x02 + (p % 3), 0x2C + ((p * 5) % 19), 0x06, 0x2A + ((p * 7) % 11), 0x04)
            send_cmd(t, pl)
            t += 0.011 + (seq[0] % 7) * 0.006
        for k in range(34):
            b12 = max(0x04, 0x52 - k * 2 + (ej if k % 3 != 0 else 0))
            b8 = 0x58 if dpi == 75 and k == 0 else 0x59
            send_cmd(t, exp(b8, b12))
            t += 0.011 + (seq[0] % 7) * 0.006
            send_cmd(t, afe(0x26 + ((k * 5 + 1) % 8), 0x02 + (k % 3), 0x2C + ((k * 7) % 19), 0x06, 0x2A + ((k * 3) % 11), 0x04))
            t += 0.011 + (seq[0] % 7) * 0.006
        send_cmd(t, _REAL_PKT94[dpi]); t += 0.01
        send_cmd(t, exp(0x59, 0x0C + ej)); t += 0.011 + (seq[0] % 7) * 0.006
        send_cmd(t, afe(0x27, 0x02, 0x60)); t += 0.011 + (seq[0] % 7) * 0.006
        send_cmd(t, _REAL_PKT97[dpi]); t += 0.01
        send_cmd(t, exp(0x59, 0x0A + ej)); t += 0.011 + (seq[0] % 7) * 0.006
        send_cmd(t, afe(0x27, 0x02, 0x61)); t += 0.011 + (seq[0] % 7) * 0.006
        send_cmd(t, _REAL_PKT100[dpi]); t += 0.01
        send_cmd(t, exp(0x59, 0x08 + ej)); t += 0.011 + (seq[0] % 7) * 0.006
        send_cmd(t, afe(0x27, 0x02, 0x62)); t += 0.011 + (seq[0] % 7) * 0.006
        for _ in range(16):
            w.in_(t, 0x81, bytes([0x80 + (dpi % 16)]) * 4096, xtype=3)
            t += 0.002

    w.save(path)


def test_scanner_real_payloads_report_and_driver(tmp_path):
    """Real 05d8:4002 102-packet payloads (no firmware upload): concise report, u16le dpi, calibration summary."""
    t0 = 1_798_750_000.0
    mark_times = [(f"dpi {d}", t0 + i * 25.0) for i, d in enumerate((50, 75, 100, 150))]
    cap = tmp_path / "real_scanner.pcapng"
    marks_path = tmp_path / "real_scanner.pcapng.actions.json"
    marks_path.write_text(json.dumps([{"label": lb, "start": ts, "end": None} for lb, ts in mark_times]))
    snap = devices.snapshot_connected(_make_sysfs(tmp_path))
    sel = next(d for d in snap if d["vid"] == 0x05D8)
    devices.write_sidecar(cap, snap, sel)
    make_gt6801_real_capture(cap, mark_times)

    proto = analyze(cap, marks_path)
    assert (proto.vid, proto.pid) == (0x05D8, 0x4002)
    assert not getattr(proto, "firmware", None)
    assert [c.name for c in proto.commands] == ["dpi"]

    cmd = proto.commands[0]
    all_steps = [cmd, *cmd.steps]
    assert len(all_steps) == 102

    # Packets 94, 97, 100 (0-indexed 93, 96, 99) carry u16le xdpi (12-13), scan_bpl (16-17), scan_ys (18-19), ydpi (22-23)
    p100 = all_steps[99]
    by_off = {f.offset: f for f in p100.fields}
    for off in (12, 16, 18, 22):
        assert by_off[off].kind == "value"
        assert by_off[off].width == 2 and by_off[off].endian == "le"
    assert (by_off[12].scale, by_off[12].bias) == (1.0, 0.0)
    assert (by_off[22].scale, by_off[22].bias) == (1.0, 0.0)

    # Calibration packets detected, with no bogus lookup or checksum roles
    cal_steps = [st for st in all_steps if st.role == "calibration"]
    assert len(cal_steps) >= 37
    for st in cal_steps:
        assert not any(f.kind in ("lookup", "checksum") for f in st.fields)
    # No bogus cross-packet checksums anywhere in the transaction
    for st in all_steps:
        assert not any(f.kind == "checksum" for f in st.fields)

    # Report: concise (< 300 lines), "Where the setting is" at the top, calibration & fixed setup summarized
    rep = render(proto, capture="real_scanner.pcapng")
    rep_lines = rep.splitlines()
    assert len(rep_lines) < 300, f"report too long: {len(rep_lines)} lines"
    assert "## Where the setting is" in rep
    assert rep.index("## Where the setting is") < rep.index("## `dpi [packet 94]`")
    assert "bytes 12-13" in rep and "bytes 22-23" in rep and "u16le" in rep
    assert "bytes 16-17" in rep and "bytes 18-19" in rep
    assert "Calibration:" in rep
    assert "Fixed setup sequence" in rep
    assert "| checksum |" not in rep

    # Generated driver compiles, builds setup_scan with u16le fields (including unseen DPI 300),
    # and reads firmware from a separate local file using the GT6801 fallback.
    drv_src = generate(proto)
    compile(drv_src, "real_scanner_driver.py", "exec")
    assert "def set_dpi(" in drv_src
    assert not proto.firmware
    assert "GT6801 compatibility quirk" in drv_src
    assert "FIRMWARE_FILE = None" in drv_src
    ns: dict = {}
    exec(compile(drv_src, "real_scanner_driver.py", "exec"), ns)
    spec = ns["DPI"]
    # Encode packet 100 for captured DPI 100 and unseen DPI 300
    p100_spec = spec["then"][98]
    out100 = ns["encode"](p100_spec, (100,))
    assert out100[12:14] == (100).to_bytes(2, "little")
    assert out100[16:18] == (896).to_bytes(2, "little")
    assert out100[18:20] == (1177).to_bytes(2, "little")
    assert out100[22:24] == (100).to_bytes(2, "little")
    for dpi_val, bpl, ys in ((50, 448, 589), (75, 704, 883), (150, 1344, 1766)):
        out = ns["encode"](p100_spec, (dpi_val,))
        assert out[12:14] == dpi_val.to_bytes(2, "little")
        assert out[16:18] == bpl.to_bytes(2, "little")
        assert out[18:20] == ys.to_bytes(2, "little")
        assert out[22:24] == dpi_val.to_bytes(2, "little")
    # Calibration packet replays nearest captured value cleanly even for unseen DPI 300
    cal_spec = spec["then"][24]
    assert cal_spec.get("calibration")
    assert len(ns["encode"](cal_spec, (300,))) == 64
