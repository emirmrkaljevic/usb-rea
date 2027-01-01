"""Existing GT6801 capture without a firmware upload: reuse the local SANE firmware."""
from __future__ import annotations

import gzip
import json
import random
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from usb_rea import devices, sane_firmware
from usb_rea.cli import main
from usb_rea.pipeline import analyze
from usb_rea.synth import UsbmonWriter

CMD = struct.pack("<BBHHH", 0x40, 0x01, 0x2010, 0x3F40, 64)
RES = struct.pack("<BBHHH", 0xC0, 0x01, 0x2011, 0x3F00, 64)


def command(op):
    return bytes([op, 1]) + bytes(62)


def pattern(width, height):
    return bytes(((x + 3 * y) % 251) for y in range(height) for x in range(width))


def decode_png(data):
    assert data[:8] == bytes([137, 80, 78, 71, 13, 10, 26, 10])
    pos = 8
    compressed = bytearray()
    while pos < len(data):
        n = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            width, height, depth, color = struct.unpack(">IIBB", body[:10])
            assert depth == 8 and color == 0
        elif kind == b"IDAT":
            compressed.extend(body)
        pos += 12 + n
    raw = zlib.decompress(compressed)
    pixels = bytearray()
    for y in range(height):
        row = raw[y * (width + 1):(y + 1) * (width + 1)]
        assert row[0] == 0
        pixels.extend(row[1:])
    return width, height, bytes(pixels)


@pytest.fixture
def sane_tree(tmp_path, monkeypatch):
    config = tmp_path / "etc-sane"
    share = tmp_path / "share-sane"
    local = tmp_path / "local-share-sane"
    config.mkdir()
    (share / "gt68xx").mkdir(parents=True)
    (local / "gt68xx").mkdir(parents=True)
    monkeypatch.setattr(sane_firmware, "CONFIG_DIR", config)
    monkeypatch.setattr(sane_firmware, "SHARE_DIRS", (share, local))
    # The first section belongs to another scanner and must never be selected.
    (config / "gt68xx.conf").write_text(
        'usb 0x055f 0x021e\nfirmware "other.usb"\n'
        'usb 0x05d8 0x4002\n#firmware "commented.usb"\nfirmware "custom fw.usb"\n',
        encoding="utf-8",
    )
    rng = random.Random(110)
    fw = bytes(rng.randrange(256) for _ in range(4096 + 17))
    (share / "gt68xx" / "custom fw.usb").write_bytes(fw)
    (share / "gt68xx" / "other.usb").write_bytes(b"wrong scanner firmware")
    (share / "gt68xx" / "commented.usb").write_bytes(b"commented firmware")
    return config, share, local, fw


@pytest.fixture(scope="module")
def payloads():
    path = Path(__file__).parent / "data" / "gt6801-real-payloads.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return {int(d): [bytes.fromhex(p) for p in ps] for d, ps in json.load(f).items()}


@pytest.fixture
def capture_file(tmp_path, payloads):
    cap = tmp_path / "scanner.pcapng"
    w = UsbmonWriter(bus=1, dev=7)
    marks = []
    for i, (dpi, packets) in enumerate(payloads.items()):
        start = 1_798_760_000.0 + i * 40
        marks.append({"label": f"dpi {dpi}", "start": start, "end": start + 35})
        t = start + 0.5

        def send(payload):
            w.control_out(t + 0.0, CMD, payload)

        for n, payload in enumerate(packets, 1):
            send(payload)
            w.control_in(t + 0.001, RES, bytes([0, payload[0]]) + bytes(62))
            if n in (96, 99, 102):
                setup = packets[{96: 93, 99: 96, 102: 99}[n]]
                width = int.from_bytes(setup[16:18], "little")
                height = int.from_bytes(setup[18:20], "little")
                t += 0.24
                for op, offset in ((0x43, 0), (0x35, 0.08)):
                    w.control_out(t + offset, CMD, command(op))
                    w.control_in(t + offset + 0.001, RES, bytes([0, op]) + bytes(62))
                data = pattern(width, height) if n == 102 else bytes([0x11]) * (width * height)
                bt = t + 0.10
                for off in range(0, len(data), 16384):
                    w.in_(bt, 0x81, data[off:off + 16384], xtype=3)
                    bt += 0.0005
                w.control_out(t + 0.20, CMD, command(0x42))
                w.control_in(t + 0.201, RES, bytes([0, 0x42]) + bytes(62))
            t += 0.24
    w.save(cap)
    Path(str(cap) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    dev = {"bus": 1, "devnum": 7, "vid": 0x05D8, "pid": 0x4002, "name": "Scanner",
           "vendor": "USB Labs", "product": "Scanner"}
    devices.write_sidecar(cap, [dev], dev)
    return cap


class Scanner:
    def __init__(self, firmware):
        self.firmware = firmware
        self.fw = bytearray()
        self.verifies = 0
        self.booted = False
        self.setup = None
        self.active = False
        self.pending = bytearray()
        self.scans = 0
        self.stops = 0
        self.reply = bytes(64)
        self.polls = 0
        self.reply_lengths = []
        self.initial_poll = True

    def __iter__(self):
        return iter([])

    def ctrl_transfer(self, bm, req, value, index, data, timeout=None):
        if (bm, req, value) == (0x40, 0x01, 0x2009):
            assert index == len(self.fw) and len(data) == 64
            self.fw.extend(data)
            return 64
        if (bm, req, value, index) == (0xC0, 0x01, 0x200A, 0x3F00):
            assert data == 64
            self.verifies += 1
            return bytes([0, 9]) + bytes(62)
        if (bm, req, value, index) == (0xC0, 0x01, 0x2011, 0x3F00):
            self.reply_lengths.append(data)
            assert data == 64, "control reply must request all 64 bytes"
            return self.reply[:data]
        assert (bm, req, value, index) == (0x40, 0x01, 0x2010, 0x3F40)
        pkt = bytes(data)
        assert len(pkt) == 64
        self.reply = bytes([0, pkt[0]]) + bytes(62)
        if pkt[:2] == bytes([0x69, 0x01]):
            assert pkt == bytes([0x69, 0x01, 0xC0, 0x1C]) + bytes(60)
            padded = self.firmware + bytes((-len(self.firmware)) % 64)
            assert bytes(self.fw) == padded
            assert self.verifies == len(padded) // 64
            self.booted = True
            return 64
        assert self.booted
        if pkt[0] == 0x20:
            assert not self.pending
            self.setup = pkt
        elif pkt[0] == 0x43:
            assert not self.active and self.setup is not None
            width = int.from_bytes(self.setup[16:18], "little")
            height = int.from_bytes(self.setup[18:20], "little")
            final = self.setup[10] == 0x82
            self.pending = bytearray(pattern(width, height) if final else bytes([0x11]) * width * height)
            self.active = True
            self.ready = True
            self.scans += 1
        elif pkt[0] == 0x35:
            if self.initial_poll:
                self.initial_poll = False
                self.reply = bytes([1, 0x35]) + bytes(62)
        elif pkt[0] == 0x42:
            assert not self.pending
            self.active = False
            self.stops += 1
        return 64

    def read(self, ep, size, timeout=None):
        assert ep == 0x81 and self.active
        part = bytes(self.pending[:size])
        del self.pending[:size]
        return part


def run_scan(folder, firmware, dpi=100):
    sim = Scanner(firmware)
    path = folder / "scan.py"
    ns = {"__file__": str(path), "__name__": "scan_test"}
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), ns)
    ns["_find_device"] = lambda vid, pid: sim
    out = folder / f"scan-{dpi}.png"
    info = ns["Device"](dev=sim).scan(dpi, out_path=str(out))
    return sim, info, out


def test_existing_capture_bundles_sane_firmware_and_scans(tmp_path, monkeypatch, capsys, sane_tree, capture_file):
    config, share, local, fw = sane_tree
    monkeypatch.chdir(tmp_path)
    proto = analyze(capture_file)
    assert not proto.firmware and proto._firmware_bytes is None
    assert proto.data_stream["reply_setup"][-1] == 64
    assert proto.data_stream.get("gt6801_timelines")

    assert main(["bundle", str(capture_file), "--os", "windows"]) == 0
    output = capsys.readouterr().out
    assert "Using firmware from your SANE install: custom fw.usb" in output
    folder = tmp_path / "windows"
    with zipfile.ZipFile(tmp_path / "scanner-windows.zip") as z:
        assert set(z.namelist()) == {"scan.py", "firmware.bin", "run.bat", "README-windows.txt"}
        assert z.read("firmware.bin") == fw
        for name in z.namelist():
            if name != "firmware.bin":
                assert str(tmp_path).encode() not in z.read(name)
        assert fw[:16].hex().encode() not in z.read("scan.py")
        z.extractall(folder)

    sim, info, out = run_scan(folder, fw, 100)
    assert info["format"] == "png"
    assert (sim.scans, sim.stops) == (3, 3)
    assert decode_png(out.read_bytes()) == (896, 1177, pattern(896, 1177))

    single = tmp_path / "single"
    single.mkdir()
    assert main(["scaffold", str(capture_file), "-o", str(single / "scan.py")]) == 0
    assert "Using firmware from your SANE install: custom fw.usb" in capsys.readouterr().out
    assert (single / "firmware.bin").read_bytes() == fw
    sim, info, out = run_scan(single, fw, 50)
    assert decode_png(out.read_bytes())[:2] == (448, 589)
    assert decode_png(out.read_bytes())[2] == pattern(448, 589)


def test_default_override_explicit_and_missing_firmware(tmp_path, monkeypatch, capsys, sane_tree, capture_file):
    config, share, local, fw = sane_tree
    monkeypatch.chdir(tmp_path)
    (share / "gt68xx" / "custom fw.usb").unlink()
    default = bytes(random.Random(7).randrange(256) for _ in range(2048))
    (local / "gt68xx" / "PS1fw.usb").write_bytes(default)

    assert main(["bundle", str(capture_file), "--os", "linux"]) == 0
    assert "Using firmware from your SANE install: PS1fw.usb" in capsys.readouterr().out
    with zipfile.ZipFile(tmp_path / "scanner-linux.zip") as z:
        assert z.read("firmware.bin") == default

    artec = b"artec synthetic firmware" * 8
    (share / "gt68xx" / "gt680xfw.usb").write_bytes(artec)
    with (config / "gt68xx.conf").open("a", encoding="utf-8") as f:
        f.write('override "artec-ultima-2000"\n')
    assert sane_firmware.find_sane_firmware(analyze(capture_file))[1] == artec

    explicit = tmp_path / "my-firmware.bin"
    explicit.write_bytes(fw)
    assert main(["bundle", str(capture_file), "--os", "windows", "--firmware", str(explicit)]) == 0
    assert "Using firmware: my-firmware.bin" in capsys.readouterr().out
    with zipfile.ZipFile(tmp_path / "scanner-windows.zip") as z:
        assert z.read("firmware.bin") == fw

    out = tmp_path / "explicit"
    out.mkdir()
    assert main(["scaffold", str(capture_file), "--firmware", str(explicit), "-o", str(out / "scan.py")]) == 0
    assert (out / "firmware.bin").read_bytes() == fw
    capsys.readouterr()
    assert main(["bundle", str(capture_file), "--firmware", str(tmp_path / "absent.bin")]) == 2
    capsys.readouterr()

    (local / "gt68xx" / "PS1fw.usb").unlink()
    (share / "gt68xx" / "gt680xfw.usb").unlink()
    assert main(["bundle", str(capture_file), "--os", "windows", "-o", "missing.zip"]) == 0
    missing = capsys.readouterr().out
    assert "No firmware found" in missing
    assert "/usr/share/sane/gt68xx/" in missing and "--firmware PATH" in missing
    with zipfile.ZipFile("missing.zip") as z:
        assert "firmware.bin" not in z.namelist()


def test_other_sane_backend_firmware(sane_tree, capture_file):
    config, share, local, fw = sane_tree
    (config / "gt68xx.conf").unlink()
    absolute = config / "selected.bin"
    absolute.write_bytes(fw)
    (config / "otherbackend.conf").write_text(
        "usb 0x1234:0x5678\nfirmware nope.bin\nusb 0x05d8:0x4002\n"
        f'option firmware = "{absolute}"\n',
        encoding="utf-8",
    )
    found = sane_firmware.find_sane_firmware(analyze(capture_file))
    assert found == (absolute, fw)


@pytest.mark.parametrize("connected", [True, False])
def test_old_capture_without_device_id(tmp_path, monkeypatch, capsys, sane_tree, capture_file, connected):
    fw = sane_tree[3]
    Path(str(capture_file) + ".devices.json").unlink()
    devices.write_sidecar(capture_file, [], {"bus": 1, "devnum": 7, "vid": None, "pid": None, "name": ""})
    scanner = {"bus": 2, "devnum": 3, "vid": 0x05D8, "pid": 0x4002, "name": "Scanner", "hub": False}
    monkeypatch.setattr(devices, "snapshot_connected", lambda root=None: [scanner] if connected else [])
    out = tmp_path / "old.zip"
    assert main(["bundle", str(capture_file), "--os", "windows", "-o", str(out)]) == 0
    assert "Using firmware from your SANE install: custom fw.usb" in capsys.readouterr().out
    folder = tmp_path / "old"
    with zipfile.ZipFile(out) as z:
        assert z.read("firmware.bin") == fw
        z.extractall(folder)
    assert "VID = 0x05d8" in (folder / "scan.py").read_text(encoding="utf-8")
    proto = analyze(capture_file, device="05d8:4002")
    assert (proto.vid, proto.pid) == (0x05D8, 0x4002)
