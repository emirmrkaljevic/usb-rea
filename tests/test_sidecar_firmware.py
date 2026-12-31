"""VID:PID saved at capture start, and firmware uploads."""
import json

from usb_rea.cli import main
from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter

T0 = 1_798_748_530.0
SEL = {"vid": 0x05D8, "pid": 0x4002, "bus": 1, "devnum": 7, "product": "Scanner",
       "manufacturer": "Hanvon", "name": "Hanvon Scanner", "hub": False}


def session(tmp_path, reenumerate=True, firmware=True):
    w = UsbmonWriter()
    marks = []
    for i, v in enumerate((50, 75, 100, 150)):
        ts = T0 + 4 + i * 110
        marks.append({"label": f"dpi {v}", "start": ts, "end": None})
        dev = 7 + i if reenumerate else 7
        w.bus, w.dev = 1, dev
        if firmware:
            for k in range(8):
                w.out(ts + 1 + k * 0.01, 0x02, bytes([k + 1]) * 4096)
        if reenumerate:
            dev += 1
        w.bus, w.dev = 1, dev
        for j in range(6):
            w.out(ts + 2 + j * 0.01, 0x01, bytes([0x1B, j, v, 0]))
        for k in range(10):
            w.in_(ts + 3 + k * 0.01, 0x81, bytes(16384), xtype=3)
    cap = tmp_path / "scanner.pcapng"
    w.save(cap)
    (tmp_path / "scanner.pcapng.actions.json").write_text(json.dumps(marks))
    (tmp_path / "scanner.pcapng.devices.json").write_text(json.dumps({"devices": [SEL], "selected": SEL}))
    return cap


def test_sidecar_vid_pid_used_after_reenumeration(tmp_path, capsys):
    cap = session(tmp_path)
    proto = analyze(cap, cap.parent / "scanner.pcapng.actions.json")
    assert (proto.vid, proto.pid) == (0x05D8, 0x4002)
    assert [c.name for c in proto.commands] == ["dpi"]
    assert proto.commands[0].samples
    for cmd, out, needle in (("report", "r.md", "Device: `05d8:4002`"),
                             ("dissector", "d.lua", "05d8:4002"),
                             ("scaffold", "d.py", "VID = 0x05d8")):
        assert main([cmd, str(cap), "-o", str(tmp_path / out)]) == 0
        text = (tmp_path / out).read_text()
        assert needle in text
        assert "VID:PID unknown" not in text and "VID = 0x0000" not in text and "PID = 0x0000" not in text
    err = capsys.readouterr().err
    assert "replug" not in err
    assert "05d8:4002" in err


def test_firmware_upload_summarized_and_not_a_command(tmp_path):
    cap = session(tmp_path)
    proto = analyze(cap, cap.parent / "scanner.pcapng.actions.json")
    assert proto.firmware and len(proto.firmware) == 4
    assert sum(u["bytes"] for u in proto.firmware) == 4 * 8 * 4096
    assert proto.firmware[0]["every_action"]
    assert all(c.endpoint != 0x02 for c in proto.commands)
    main(["report", str(cap), "-o", str(tmp_path / "r.md")])
    text = (tmp_path / "r.md").read_text()
    assert "Firmware or data upload (131072 bytes)" in text
    assert "repeats before every action" in text
    main(["scaffold", str(cap), "-o", str(tmp_path / "d.py")])
    drv = (tmp_path / "d.py").read_text()
    assert "TODO: this device has no firmware of its own" in drv
    assert "def upload_firmware" in drv and "FIRMWARE_FILE = None" in drv
    compile(drv, "d.py", "exec")
    assert generate(proto).count("upload_firmware") >= 1


def test_no_firmware_section_without_large_writes(tmp_path):
    cap = session(tmp_path, firmware=False)
    proto = analyze(cap, cap.parent / "scanner.pcapng.actions.json")
    assert not proto.firmware
