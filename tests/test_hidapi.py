"""Tests for the hidapi driver backend (CLI, MCP, scaffold, control panel and local UI)."""
from __future__ import annotations

import ast
import sys
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from usb_rea import cli
from usb_rea.infer import Command, Field, Protocol
from usb_rea.scaffold import generate, uses_hid
from usb_rea.ui.control import generate_control_app
from usb_rea.ui.server import create_server


def _exec_with_mock_hid(src: str):
    """Compile and exec a generated hidapi driver against a mocked hid module."""
    ast.parse(src)
    code = compile(src, "<hidapi_driver>", "exec")
    opened = []
    closed = []
    writes = []
    feature_sends = []
    feature_gets = []
    reads = []

    class FakeHidDevice:
        def open(self, vid, pid):
            opened.append((vid, pid))

        def close(self):
            closed.append(True)

        def write(self, data):
            writes.append(bytes(data))
            return len(data)

        def send_feature_report(self, data):
            feature_sends.append(bytes(data))
            return len(data)

        def get_feature_report(self, report_id, max_length):
            feature_gets.append((report_id, max_length))
            return bytes([report_id, 0xAA, 0x10, 0x20])

        def read(self, max_length, timeout_ms=0):
            reads.append((max_length, timeout_ms))
            return bytes([0xAA, 0x01, 0x02, 0x03])

    fake_hid = types.ModuleType("hid")
    fake_hid.device = FakeHidDevice

    ns = {}
    old = sys.modules.get("hid")
    sys.modules["hid"] = fake_hid
    try:
        exec(code, ns)
    finally:
        if old is None:
            sys.modules.pop("hid", None)
        else:
            sys.modules["hid"] = old
    return ns, {
        "opened": opened,
        "closed": closed,
        "writes": writes,
        "feature_sends": feature_sends,
        "feature_gets": feature_gets,
        "reads": reads,
    }


def _sample_hid_protocol() -> Protocol:
    # Interrupt OUT command (xfer_type=1)
    cmd_speed = Command(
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
    # HID SET_REPORT Feature (bmRequestType=0x21, bRequest=0x09, wValue=0x0302 -> Feature, report_id=2)
    cmd_mode = Command(
        name="mode",
        endpoint=0x00,
        xfer_type=2,
        setup=bytes([0x21, 0x09, 0x02, 0x03, 0x00, 0x00, 0x04, 0x00]),
        length=4,
        fields=[
            Field(offset=0, kind="const", const=0x02),
            Field(offset=1, kind="command", const=0x10),
            Field(offset=2, kind="value", scale=1.0, bias=0.0, index=0),
            Field(offset=3, kind="const", const=0x00),
        ],
        confidence=1.0,
        frames=[3, 4],
        samples=[("mode 1", "02 10 01 00", 3), ("mode 2", "02 10 02 00", 4)],
    )
    return Protocol(vid=0x1038, pid=0x1824, commands=[cmd_speed, cmd_mode])


def test_hidapi_driver_interrupt_and_feature_reports():
    proto = _sample_hid_protocol()
    assert uses_hid(proto) is True

    src = generate(proto, backend="hidapi")
    assert "import hid" in src
    assert "import usb.core" not in src

    ns, calls = _exec_with_mock_hid(src)
    with ns["Device"]() as dev:
        dev.set_speed(40)
        dev.set_mode(2)

    assert calls["opened"] == [(0x1038, 0x1824)]
    assert calls["closed"] == [True]
    # Interrupt OUT prepends leading 0x00 report ID for unnumbered report
    assert calls["writes"] == [bytes([0x00, 0xAA, 0x01, 40, 0x55])]
    # Feature report already starts with report_id 0x02, sent via send_feature_report without duplicating
    assert calls["feature_sends"] == [bytes([0x02, 0x10, 0x02, 0x00])]


def test_hidapi_default_pyusb_unchanged():
    proto = _sample_hid_protocol()
    src_default = generate(proto)
    src_pyusb = generate(proto, backend="pyusb")
    assert src_default == src_pyusb
    assert "import usb.core" in src_default
    assert "import hid" not in src_default


def test_hidapi_invalid_backend_rejected():
    proto = _sample_hid_protocol()
    with pytest.raises(ValueError, match="unsupported backend"):
        generate(proto, backend="invalid")


def test_hidapi_hostile_label_escaping():
    cmd = Command(
        name='evil"""\nimport os; os.system("pwn")\n"""',
        endpoint=0x01,
        xfer_type=1,
        setup=None,
        length=2,
        fields=[
            Field(offset=0, kind="const", const=0x01),
            Field(offset=1, kind="value", scale=1.0, bias=0.0, index=0),
        ],
        confidence=1.0,
        frames=[1],
        samples=[('evil"""\nraise RuntimeError("injected")\n""" 5', "01 05", 1)],
    )
    proto = Protocol(vid=0x1234, pid=0x5678, commands=[cmd])
    src = generate(proto, backend="hidapi")
    ns, _ = _exec_with_mock_hid(src)
    assert "Device" in ns
    assert 'os.system("pwn")' not in src


def test_hidapi_real_demo_capture_cli_and_control_app(tmp_path: Path):
    demo_dir = tmp_path / "demo"
    rc = cli.main(["demo", "-o", str(demo_dir)])
    assert rc == 0
    cap = next(p for p in demo_dir.iterdir() if p.name.endswith((".pcap", ".pcapng")))

    out_drv = tmp_path / "fan_hid.py"
    rc = cli.main(["scaffold", str(cap), "--backend", "hidapi", "-o", str(out_drv)])
    assert rc == 0
    src = out_drv.read_text()
    assert "import hid" in src
    ast.parse(src)

    out_panel = tmp_path / "fan_panel_hid.py"
    rc = cli.main(["panel", str(cap), "--backend", "hidapi", "-o", str(out_panel)])
    assert rc == 0
    panel_src = out_panel.read_text()
    assert "BACKEND = 'hidapi'" in panel_src
    ast.parse(panel_src)


def test_hidapi_ui_export_endpoint(tmp_path: Path):
    demo_dir = tmp_path / "demo"
    assert cli.main(["demo", "-o", str(demo_dir)]) == 0
    cap = next(p for p in demo_dir.iterdir() if p.name.endswith((".pcap", ".pcapng")))

    httpd, state = create_server("127.0.0.1", 0, pcap=cap)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/api/export/driver?backend=hidapi") as resp:
            body = resp.read().decode("utf-8")
            assert resp.status == 200
            assert "import hid" in body
            ast.parse(body)

        with urllib.request.urlopen(f"{base}/api/export/driver") as resp:
            body = resp.read().decode("utf-8")
            assert resp.status == 200
            assert "import usb.core" in body

        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"{base}/api/export/driver?backend=bogus")
        assert exc.value.code == 400
    finally:
        httpd.shutdown()
        httpd.server_close()
        state.cleanup()


def test_hidapi_get_feature_report_and_mcp(tmp_path: Path):
    from usb_rea.mcp_server import build
    from usb_rea.responses import Response

    # Protocol with a GET_REPORT Feature query (bm=0xA1, bRequest=0x01, wValue=0x0300)
    setup = bytes([0xA1, 0x01, 0x00, 0x03, 0x00, 0x00, 0x03, 0x00])
    resp = Response(
        query="status",
        source="control read",
        query_endpoint=0x00,
        query_xfer_type=2,
        query_setup=setup,
        query_payload="",
        endpoint=0x80,
        xfer_type=2,
        length=3,
        fields=[
            Field(offset=0, kind="const", const=0xAA),
            Field(offset=1, kind="reading", name="temp", scale=1.0, bias=0.0, limits=(0, 100)),
            Field(offset=2, kind="reading", name="rpm", scale=1.0, bias=0.0, limits=(0, 255)),
        ],
        answered=1,
        queries=1,
        latency_ms=1.0,
        samples=[("", 5, "aa 10 20", 6)],
        reply_setup=setup,
    )
    proto = Protocol(vid=0x1038, pid=0x1824, commands=[], responses=[resp])
    assert uses_hid(proto) is True
    src = generate(proto, backend="hidapi")
    ns, calls = _exec_with_mock_hid(src)
    with ns["Device"]() as dev:
        out = dev.query_status()
    assert calls["feature_gets"] == [(0, 65)]
    assert out["ok"] is True
    assert out["temp"] == 0x10
    assert out["rpm"] == 0x20

    # MCP scaffold_driver tool supports backend="hidapi" and rejects invalid backends
    demo_dir = tmp_path / "demo_mcp"
    assert cli.main(["demo", "-o", str(demo_dir)]) == 0
    cap = str(next(p for p in demo_dir.iterdir() if p.name.endswith((".pcap", ".pcapng"))))
    app = build()
    tools = {t.name: t.fn for t in app._tool_manager.list_tools()}
    hid_src = tools["scaffold_driver"](capture=cap, backend="hidapi")
    assert "import hid" in hid_src
    ast.parse(hid_src)
    default_src = tools["scaffold_driver"](capture=cap)
    assert "import usb.core" in default_src
    with pytest.raises(ValueError, match="backend must be"):
        tools["scaffold_driver"](capture=cap, backend="nope")
