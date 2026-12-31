"""Unit and HTTP integration tests for the generated usb-rea control panel."""
from __future__ import annotations

import ast
import http.client
import json
import threading
from pathlib import Path

from usb_rea.checksums import compute
from usb_rea.cli import main as cli_main
from usb_rea.pipeline import analyze
from usb_rea.synth import make_capture
from usb_rea.ui import build_control_schema, create_server, generate_control_app


def _start_server(**kwargs):
    httpd, state = create_server(host="127.0.0.1", port=0, **kwargs)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, state, port, t


def _stop_server(httpd, state, thread):
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=3)
    state.cleanup()


def _http(port: int, method: str, path: str, *, headers: dict | None = None, body: bytes | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, dict(resp.getheaders()), resp.read()
    finally:
        conn.close()


def _make_fan_demo(tmp_path: Path) -> Path:
    out = tmp_path / "fan_demo"
    assert cli_main(["demo", "--device", "fan", "-o", str(out)]) == 0
    return out / "fan.pcap"


def test_control_schema_from_fan_pcap(tmp_path: Path):
    cap = _make_fan_demo(tmp_path)
    proto = analyze(cap)
    schema = build_control_schema(proto, device_type="fan")

    assert schema["device_type"] == "fan"
    assert schema["vid_pid"] == "1234:abcd"
    by_id = {c["id"]: c for c in schema["controls"]}
    assert set(by_id) == {"mode", "fan", "color"}

    mode = by_id["mode"]
    assert mode["kind"] == "segmented"
    assert [o["value"] for o in mode["options"]] == [1, 2, 3]
    assert mode["default"] == 3

    fan = by_id["fan"]
    assert fan["kind"] == "slider"
    assert fan["min"] == 800
    assert fan["max"] == 4000
    assert fan["unit"] == "RPM"
    assert 2650 in fan["presets"]
    assert fan["value_indices"] == [3, 4]

    color = by_id["color"]
    assert color["kind"] == "color"
    assert len(color["palette"]) == 5
    assert color["hint"] == "Active in mode 3"
    assert color["value_indices"] == [3, 4, 5]


def test_control_http_send_dry_run_and_csrf(tmp_path: Path):
    cap = _make_fan_demo(tmp_path)
    httpd, state, port, thread = _start_server(pcap=cap)
    try:
        # GET /api/control/schema
        st, _, raw = _http(port, "GET", "/api/control/schema")
        assert st == 200
        schema = json.loads(raw)
        assert schema["dry_run"] is True
        assert schema["last_packet"] is not None

        # POST /api/control/send without CSRF token -> 403
        st, _, _ = _http(
            port, "POST", "/api/control/send",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"command": "fan", "value": 2650, "dry_run": True}).encode(),
        )
        assert st == 403

        # POST /api/control/send with CSRF token in dry_run mode
        hdrs = {"Content-Type": "application/json", "X-USB-REA-Token": state.token}
        st, _, raw = _http(
            port, "POST", "/api/control/send",
            headers=hdrs,
            body=json.dumps({"command": "fan", "value": 2650, "dry_run": True}).encode(),
        )
        assert st == 200
        res = json.loads(raw)
        assert res["ok"] is True
        assert res["dry_run"] is True
        assert res["value_indices"] == [3, 4]
        pkt = bytes.fromhex(res["packet_hex"])
        assert len(pkt) == 8
        assert pkt[0] == 0x5A and pkt[2] == 0x10
        assert int.from_bytes(pkt[3:5], "big") == 2650
        # Verify CRC-16/MODBUS matches bytes[0:6]
        assert int.from_bytes(pkt[6:8], "little") == compute("crc16_modbus", pkt[:6])

        # Switch to mode 2, then send color -> auto-switches mode back to 3
        st, _, raw = _http(
            port, "POST", "/api/control/send",
            headers=hdrs,
            body=json.dumps({"command": "mode", "value": 2, "dry_run": True}).encode(),
        )
        assert st == 200
        assert json.loads(raw)["values"]["mode"] == 2

        st, _, raw = _http(
            port, "POST", "/api/control/send",
            headers=hdrs,
            body=json.dumps({"command": "color", "value": "#d98a4a", "dry_run": True}).encode(),
        )
        assert st == 200
        color_res = json.loads(raw)
        assert color_res["ok"] is True
        assert color_res["values"]["mode"] == 3
        assert color_res["value_indices"] == [3, 4, 5]
        cpkt = bytes.fromhex(color_res["packet_hex"])
        assert cpkt[3:6] == bytes([0xD9, 0x8A, 0x4A])
        assert int.from_bytes(cpkt[6:8], "little") == compute("crc16_modbus", cpkt[:6])

        # Live mode without hardware returns friendly error, never a 500 traceback
        st, _, raw = _http(
            port, "POST", "/api/control/send",
            headers=hdrs,
            body=json.dumps({"command": "fan", "value": 1200, "dry_run": False}).encode(),
        )
        assert st == 200
        live_res = json.loads(raw)
        assert live_res["ok"] is False
        assert live_res["error"]
        assert "Traceback" not in live_res["error"]

        # Toggle dry-run back on via /api/control/dry-run
        st, _, raw = _http(
            port, "POST", "/api/control/dry-run",
            headers=hdrs,
            body=json.dumps({"dry_run": True}).encode(),
        )
        assert st == 200
        assert json.loads(raw)["dry_run"] is True
    finally:
        _stop_server(httpd, state, thread)


def test_export_control_app_and_cli_panel(tmp_path: Path):
    cap = _make_fan_demo(tmp_path)
    httpd, state, port, thread = _start_server(pcap=cap)
    try:
        st, hdrs, raw = _http(port, "GET", "/api/export/control-app")
        assert st == 200
        low = {k.lower(): v for k, v in hdrs.items()}
        assert "attachment;" in low.get("content-disposition", "")
        assert "control_panel.py" in low.get("content-disposition", "")
        src = raw.decode("utf-8")
        ast.parse(src)
        compile(src, "fan_control_panel.py", "exec")
        assert "127.0.0.1" in src
        assert "X-USB-REA-Token" in src
        assert "https://" not in src
    finally:
        _stop_server(httpd, state, thread)

    out_script = tmp_path / "out_panel.py"
    assert cli_main(["panel", str(cap), "-o", str(out_script)]) == 0
    cli_src = out_script.read_text(encoding="utf-8")
    ast.parse(cli_src)
    compile(cli_src, str(out_script), "exec")


def test_control_app_escapes_hostile_labels(tmp_path: Path):
    cap, markers = make_capture(tmp_path / "lamp.pcap")
    marks = json.loads(markers.read_text(encoding="utf-8"))
    triple = chr(34) * 3
    for m in marks:
        if m["label"].startswith("power"):
            m["label"] = f"power {triple}\nINJECTED_CODE_LINE = 1\n{triple} <script>alert(1)</script>"
    markers.write_text(json.dumps(marks), encoding="utf-8")
    proto = analyze(cap)
    src = generate_control_app(
        proto,
        device_type="lamp",
        device_name=f"Evil {triple}\nINJECTED_CODE_LINE = 1\n{triple} <script>alert(1)</script>",
    )
    ast.parse(src)
    compile(src, "evil_control_panel.py", "exec")
    assert "\nINJECTED_CODE_LINE = 1\n" not in src
    assert "<script>alert(1)</script>" not in src
