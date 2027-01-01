"""End-to-end test: record a firmware-less scanner on Linux, export Windows/Linux bundles,
and run the generated scan.py against a simulated USB device (including Windows libusb_package path).

Uses synthetic random bytes for firmware and a deterministic grayscale test pattern for image data.
"""
from __future__ import annotations

import json
import os
import random
import stat
import struct
import sys
import time
import types
import zipfile
import zlib
from pathlib import Path

import pytest

from usb_rea import capture, devices
from usb_rea.cli import main
from usb_rea.synth import UsbmonWriter


def _make_sysfs(tmp_path: Path) -> Path:
    root = tmp_path / "sysfs"
    root.mkdir()
    rows = [
        ("usb1", "1d6b", "0002", 1, 1, "09", "Linux", "xHCI Host Controller"),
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


def _test_pattern(width: int, height: int) -> bytes:
    """Deterministic 8-bit grayscale test pattern (horizontal gradient + 8px checkerboard)."""
    out = bytearray(width * height)
    for y in range(height):
        row = y * width
        for x in range(width):
            grad = (x * 255) // max(width - 1, 1)
            chk = 40 if ((x // 8) + (y // 8)) % 2 == 0 else 0
            out[row + x] = min(255, (grad + chk) & 0xFF)
    return bytes(out)


def _decode_png(png_bytes: bytes) -> tuple[int, int, int, bytes]:
    """Minimal pure-Python PNG decoder for test verification."""
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    w = h = ctype = 0
    idat = bytearray()
    while pos < len(png_bytes):
        ln = struct.unpack(">I", png_bytes[pos:pos + 4])[0]
        tag = png_bytes[pos + 4:pos + 8]
        payload = png_bytes[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if tag == b"IHDR":
            w, h, bit_depth, ctype = struct.unpack(">IIBB", payload[:10])
            assert bit_depth == 8
        elif tag == b"IDAT":
            idat.extend(payload)
        elif tag == b"IEND":
            break
    ch = 3 if ctype == 2 else 1
    raw = zlib.decompress(bytes(idat))
    stride = w * ch
    pixels = bytearray()
    for y in range(h):
        row_start = y * (1 + stride)
        assert raw[row_start] == 0
        pixels.extend(raw[row_start + 1:row_start + 1 + stride])
    return w, h, ch, bytes(pixels)


def _make_full_scanner_capture(
    out_pcap: Path,
    mark_times: list[tuple[str, float]],
    firmware_bytes: bytes,
    *,
    include_firmware: bool = True,
) -> None:
    """Build a realistic SANE gt68xx capture: replug, firmware upload + verify + boot,
    re-enumeration at a new address, then 4 DPI actions with fixed setup, calibration,
    setup_scan (u16le xdpi/bpl/ys/ydpi), start_scan, bulk IN test-pattern image, and stop_scan."""
    w = UsbmonWriter(bus=1, dev=7)
    setup_cmd = struct.pack("<BBHHH", 0x40, 0x01, 0x2010, 0x3F40, 64)
    setup_res = struct.pack("<BBHHH", 0xC0, 0x01, 0x2011, 0x3F00, 64)

    def send_cmd(ts: float, dev_addr: int, payload: bytes):
        w.bus, w.dev = 1, dev_addr
        w.control_out(ts, setup_cmd, payload)
        w.control_in(ts + 0.001, setup_res, bytes([0x00, payload[0]]) + bytes(62))

    def setup_scan_pkt(dpi: int) -> bytes:
        buf = bytearray(64)
        buf[0x00], buf[0x01] = 0x20, 0x01
        buf[0x0A], buf[0x0B] = 0x82, 0x60
        bpl = dpi * 2        # 100, 150, 200, 300 bytes/line (exact u16le linear)
        ys = dpi * 2         # 100, 150, 200, 300 lines (exact u16le linear)
        struct.pack_into("<H", buf, 12, dpi)
        buf[14] = 0x12
        struct.pack_into("<HH", buf, 16, bpl, ys)
        buf[20] = 0x09
        struct.pack_into("<H", buf, 22, dpi)
        return bytes(buf)

    t_pre = mark_times[0][1] - 5.0
    if include_firmware:
        # Unplug/replug: GET_DESCRIPTOR(DEVICE) for 05d8:4002 at address 7
        desc = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0110, 0xFF, 0, 0, 64, 0x05D8, 0x4002, 0x0100, 1, 2, 0, 1)
        w.bus, w.dev = 1, 7
        w.control_in(t_pre, struct.pack("<BBHHH", 0x80, 6, 0x0100, 0, 18), desc)
        # Firmware upload: 64-byte vendor control OUT memory writes (wValue=0x2009, wIndex=offset) + verify reads
        for off in range(0, len(firmware_bytes), 64):
            blk = firmware_bytes[off:off + 64]
            ft = t_pre + 0.1 + (off // 64) * 0.002
            w.control_out(ft, struct.pack("<BBHHH", 0x40, 0x01, 0x2009, off, 64), blk)
            w.control_in(ft + 0.0005, struct.pack("<BBHHH", 0xC0, 0x01, 0x200A, 0x3F00, 64), b"\x00\x09" + bytes(62))
        # Boot request (69 01 c0 1c) right after firmware blocks -> device re-enumerates at address 8
        boot_pkt = bytes([0x69, 0x01, 0xC0, 0x1C]) + bytes(60)
        send_cmd(t_pre + 0.6, 7, boot_pkt)
        dev_addr = 8
    else:
        dev_addr = 7

    jitter = {50: 0, 75: 1, 100: 1, 150: 0}
    seq = 0
    for label, start in mark_times:
        dpi = int(label.split()[1])
        ej = jitter[dpi]
        t = start + 0.1
        # Fixed setup packets (6 constant 22 01 packets)
        for p in range(6):
            seq += 1
            pl = bytes([0x22, 0x01, 0x26 + p, 0x02, 0x2C + p, 0x06]) + bytes(58)
            send_cmd(t, dev_addr, pl)
            t += 0.011 + (seq % 5) * 0.004
        # Calibration sweep (6 packets of 76 01 stepping down monotonically, differing per scan)
        for k in range(6):
            seq += 1
            b12 = 0x52 - k * 5 + (ej if k % 2 == 0 else 0)
            pl = bytes([0x76, 0x01, 0x04, 0x00, 0x57, 0x01, 0x04, 0x00, 0x59, 0x01, 0x04, 0x00, b12, 0x01]) + bytes(50)
            send_cmd(t, dev_addr, pl)
            t += 0.012 + (seq % 5) * 0.004
        # Real setup_scan (20 01) + start_scan (43 01)
        send_cmd(t, dev_addr, setup_scan_pkt(dpi))
        t += 0.02
        send_cmd(t, dev_addr, bytes([0x43, 0x01]) + bytes(62))
        t += 0.03
        # Bulk IN image stream: exact test pattern of size (dpi*2) x (dpi*2)
        width = height = dpi * 2
        img = _test_pattern(width, height)
        w.bus, w.dev = 1, dev_addr
        for off in range(0, len(img), 4096):
            w.in_(t, 0x81, img[off:off + 4096], xtype=3)
            t += 0.002
        # Post-scan stop_scan (42 01)
        t += 0.02
        send_cmd(t, dev_addr, bytes([0x42, 0x01]) + bytes(62))

    w.save(out_pcap)


class _SimulatedGT6801:
    """Fake pyusb device answering like SANE gt68xx: verifies firmware upload + boot,
    parses setup_scan u16le fields, and streams the exact test pattern over bulk IN."""

    def __init__(self, expected_firmware: bytes):
        self.expected_firmware = expected_firmware
        self.fw_chunks: dict[int, bytes] = {}
        self.verify_reads = 0
        self.booted = False
        self.setup_scan_dpi: tuple[int, int, int, int] | None = None
        self.started = False
        self.stopped = False
        self.image_buf = b""
        self.read_pos = 0

    def __iter__(self):
        return iter([])

    def ctrl_transfer(self, bm, req, wval, widx, data_or_len, timeout=None):
        # Firmware memory write
        if bm == 0x40 and req == 0x01 and wval == 0x2009:
            self.fw_chunks[widx] = bytes(data_or_len)
            return len(data_or_len)
        # Firmware verify read
        if bm == 0xC0 and req == 0x01 and wval == 0x200A:
            self.verify_reads += 1
            return b"\x00\x09" + bytes(data_or_len - 2)
        # send_cmd
        if bm == 0x40 and req == 0x01 and wval == 0x2010:
            pkt = bytes(data_or_len)
            op = pkt[:2]
            if op == b"\x69\x01":
                # Verify full firmware image arrived before boot
                reassembled = b"".join(self.fw_chunks[k] for k in sorted(self.fw_chunks))
                assert reassembled == self.expected_firmware, "firmware bytes mismatch"
                self.booted = True
            elif op == b"\x20\x01":
                xdpi = int.from_bytes(pkt[12:14], "little")
                bpl = int.from_bytes(pkt[16:18], "little")
                ys = int.from_bytes(pkt[18:20], "little")
                ydpi = int.from_bytes(pkt[22:24], "little")
                self.setup_scan_dpi = (xdpi, bpl, ys, ydpi)
                self.image_buf = _test_pattern(bpl, ys)
                self.read_pos = 0
            elif op == b"\x43\x01":
                assert self.booted, "start_scan sent before firmware boot"
                assert self.setup_scan_dpi is not None, "start_scan sent before setup_scan"
                self.started = True
            elif op == b"\x42\x01":
                self.stopped = True
            return len(pkt)
        # recv_res
        if bm == 0xC0 and req == 0x01 and wval == 0x2011:
            return bytes(data_or_len)
        raise AssertionError(f"unexpected ctrl_transfer: {(bm, req, wval, widx)}")

    def read(self, ep, size, timeout=None):
        assert ep == 0x81 and self.started
        chunk = self.image_buf[self.read_pos:self.read_pos + size]
        self.read_pos += len(chunk)
        return chunk


@pytest.mark.skipif(sys.platform.startswith("win"), reason="Linux usbmon/sysfs capture flow")
def test_scanner_record_to_windows_package_and_simulated_scan(tmp_path, monkeypatch, capsys):
    root = _make_sysfs(tmp_path)
    monkeypatch.setattr(devices, "SYSFS", root)
    monkeypatch.setattr(capture, "linux_preflight", lambda: None)

    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    dumpcap = shim_dir / "dumpcap"
    dumpcap.write_text(
        f"#!{sys.executable}\n"
        "import signal, sys, time\n"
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

    # Synthetic random firmware (8 KB = 128 x 64-byte blocks)
    rng = random.Random(42)
    fw_bytes = bytes(rng.getrandbits(8) for _ in range(8192))

    # 1) capture start --device 05d8:4002 shows firmware replug guidance
    assert main(["capture", "start", "-o", "scanner.pcapng", "--device", "05d8:4002"]) == 0
    start_out = capsys.readouterr().out
    assert "unplug it now and plug it back in after recording has started" in start_out

    # 2) mark 4 DPI actions
    base = time.time()
    mark_times = []
    for i, dpi in enumerate((50, 75, 100, 150)):
        assert main(["mark", "-m", "scanner.pcapng.actions.json", f"dpi {dpi}"]) == 0
        capsys.readouterr()
        mark_times.append((f"dpi {dpi}", base + i * 3.0))

    marks = json.loads((tmp_path / "scanner.pcapng.actions.json").read_text())
    for m, (_, ts) in zip(marks, mark_times):
        m["start"] = ts
        m["end"] = None
    (tmp_path / "scanner.pcapng.actions.json").write_text(json.dumps(marks))

    # 3) Write capture (with replug + firmware upload + boot + 4 scans) and stop
    _make_full_scanner_capture(tmp_path / "scanner.pcapng", mark_times, fw_bytes, include_firmware=True)
    assert main(["capture", "stop"]) == 0
    stop_out = capsys.readouterr().out
    assert "Device re-plug detected during capture." in stop_out
    assert "Firmware upload recorded (8192 bytes)." in stop_out

    # 4) report, scaffold, bundle (--os windows and --os linux)
    assert main(["report", "scanner.pcapng", "-o", "report.md"]) == 0
    capsys.readouterr()
    assert main(["scaffold", "scanner.pcapng", "-o", "scan.py"]) == 0
    scaf_out = capsys.readouterr().out
    assert "firmware.bin" in scaf_out
    assert (tmp_path / "firmware.bin").read_bytes() == fw_bytes
    # Firmware bytes must never be embedded in generated source
    scan_src = (tmp_path / "scan.py").read_text(encoding="utf-8")
    assert fw_bytes[:16].hex() not in scan_src

    assert main(["bundle", "scanner.pcapng", "--os", "windows", "-o", "scanner-windows.zip"]) == 0
    capsys.readouterr()
    assert main(["bundle", "scanner.pcapng", "--os", "linux", "-o", "scanner-linux.zip"]) == 0
    capsys.readouterr()

    # 5) Inspect Windows & Linux ZIP bundles
    win_dir = tmp_path / "win_pkg"
    win_dir.mkdir()
    with zipfile.ZipFile(tmp_path / "scanner-windows.zip") as zf:
        names = set(zf.namelist())
        assert names == {"scan.py", "firmware.bin", "run.bat", "README-windows.txt"}
        zf.extractall(win_dir)
    assert (win_dir / "firmware.bin").read_bytes() == fw_bytes
    readme_win = (win_dir / "README-windows.txt").read_text(encoding="utf-8")
    assert "pip install pyusb libusb-package" in readme_win
    assert "Zadig" in readme_win and "List All Devices" in readme_win and "WinUSB" in readme_win
    assert "run.bat" in readme_win
    run_bat = (win_dir / "run.bat").read_text(encoding="utf-8")
    assert "scan.py" in run_bat and "--dpi" in run_bat

    with zipfile.ZipFile(tmp_path / "scanner-linux.zip") as zf:
        lnames = set(zf.namelist())
        assert {"scan.py", "firmware.bin", "README.txt"} <= lnames
        assert any(n.endswith(".rules") for n in lnames)

    # 6) Run extracted scan.py against the simulated USB device at DPI 100 and verify PNG pixels!
    sim = _SimulatedGT6801(fw_bytes)
    ns: dict = {"__file__": str(win_dir / "scan.py"), "__name__": "scan_test"}
    exec(compile((win_dir / "scan.py").read_text(encoding="utf-8"), str(win_dir / "scan.py"), "exec"), ns)
    ns["_find_device"] = lambda vid, pid: sim
    dev = ns["Device"](dev=sim)
    out_png = win_dir / "scan.png"
    info = dev.scan(100, out_path=str(out_png))
    assert info["format"] == "png"
    assert (info["width"], info["height"], info["channels"]) == (200, 200, 1)
    assert sim.booted and sim.verify_reads == 128 and sim.started and sim.stopped
    assert sim.setup_scan_dpi == (100, 200, 200, 100)
    w, h, ch, pixels = _decode_png(out_png.read_bytes())
    assert (w, h, ch) == (200, 200, 1)
    assert pixels == _test_pattern(200, 200)

    # 7) Run the Windows path of scan.py under mocks (sys.platform = "win32" + libusb_package)
    sim_win = _SimulatedGT6801(fw_bytes)
    fake_backend = object()
    called_with: list = []
    fake_libusb_pkg = types.ModuleType("libusb_package")
    fake_libusb_pkg.get_libusb1_backend = lambda: fake_backend
    monkeypatch.setitem(sys.modules, "libusb_package", fake_libusb_pkg)
    monkeypatch.setattr(sys, "platform", "win32")

    def fake_find(*, idVendor=None, idProduct=None, backend=None):
        called_with.append((idVendor, idProduct, backend))
        if backend is None:
            raise ns["usb"].core.NoBackendError("No backend available")
        return sim_win

    ns_win: dict = {"__file__": str(win_dir / "scan.py"), "__name__": "scan_win_test"}
    exec(compile((win_dir / "scan.py").read_text(encoding="utf-8"), str(win_dir / "scan.py"), "exec"), ns_win)
    monkeypatch.setattr(ns_win["usb"].core, "find", fake_find)
    dev_win = ns_win["Device"]()
    out_win_png = win_dir / "scan_win.png"
    info_win = dev_win.scan(75, out_path=str(out_win_png))
    assert any(b is fake_backend for _, _, b in called_with)
    assert info_win["format"] == "png" and (info_win["width"], info_win["height"]) == (150, 150)
    w2, h2, ch2, pix2 = _decode_png(out_win_png.read_bytes())
    assert (w2, h2, ch2) == (150, 150, 1) and pix2 == _test_pattern(150, 150)


def test_capture_stop_warns_when_bulk_data_has_no_firmware(tmp_path):
    """When bulk IN data is captured with no firmware upload, capture_stop_summary warns plainly."""
    t0 = 1_798_760_000.0
    marks = [(f"dpi {d}", t0 + i * 3.0) for i, d in enumerate((50, 75, 100, 150))]
    cap = tmp_path / "nofw.pcapng"
    _make_full_scanner_capture(cap, marks, b"", include_firmware=False)
    note = capture.capture_stop_summary(cap)
    assert note is not None
    assert "No firmware upload was found" in note
    assert "unplug it" in note
