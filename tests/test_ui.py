"""Unit and HTTP integration tests for the local usb-rea browser UI."""
from __future__ import annotations

import base64
import http.client
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from usb_rea.cli import main as cli_main
from usb_rea.ui import DEVICE_TYPES, create_server, detect_device_type, render_diagram
from usb_rea.ui import server as ui_server


def _start_test_server(**kwargs):
    httpd, state = create_server(host="127.0.0.1", port=0, **kwargs)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, state, port, t


def _stop_test_server(httpd, state, thread):
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=3)
    state.cleanup()


def _http(port: int, method: str, path: str, *, headers: dict | None = None, body: bytes | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


def _make_fan_demo(tmp_path: Path) -> tuple[Path, Path]:
    out = tmp_path / "fan_demo"
    assert cli_main(["demo", "--device", "fan", "-o", str(out)]) == 0
    cap = out / "fan.pcap"
    marks = Path(str(cap) + ".actions.json")
    assert marks.is_file()
    return cap, marks


def test_diagrams_and_device_detection():
    for kind in DEVICE_TYPES:
        svg = render_diagram(kind)
        assert svg.startswith("<svg ")
        assert svg.endswith("</svg>")
        assert "var(--ink)" in svg
        assert "var(--faint)" in svg
    assert render_diagram("unknown-kind") == render_diagram("generic")

    assert detect_device_type("fan.pcap", ["mode", "fan", "color"]) == "fan"
    assert detect_device_type("desk-lamp.pcap", ["brightness", "color"]) == "lamp"
    assert detect_device_type("rival300.pcap", ["dpi", "polling"]) == "mouse"
    assert detect_device_type("asus-tuf-lc3-lcd.pcap", []) == "lcd"
    assert detect_device_type("capture.pcap", ["mode"], has_streams=True) == "lcd"
    assert detect_device_type("mystery.pcap", ["cmd1"]) == "generic"


def test_index_html_security_and_offline():
    httpd, state, port, thread = _start_test_server()
    try:
        status, headers, body = _http(port, "GET", "/")
        assert status == 200
        html = body.decode("utf-8")
        assert "__USB_REA_TOKEN__" not in html
        assert "</script>" in html
        assert state.token in html
        # 100% offline: no external CDN font or script links
        assert "fonts.googleapis.com" not in html
        assert "cdn." not in html
        assert "https://" not in html
        # Security headers
        low = {k.lower(): v for k, v in headers.items()}
        assert low.get("x-content-type-options") == "nosniff"
        assert low.get("x-frame-options") == "DENY"
        assert "default-src 'self'" in low.get("content-security-policy", "")
    finally:
        _stop_test_server(httpd, state, thread)


def test_csrf_host_and_origin_enforcement():
    httpd, state, port, thread = _start_test_server()
    try:
        # Missing token -> 403
        st, _, data = _http(port, "POST", "/api/reset", body=b"{}")
        assert st == 403
        assert "token" in json.loads(data)["error"].lower()

        # Wrong token -> 403
        st, _, _ = _http(
            port, "POST", "/api/reset",
            headers={"X-USB-REA-Token": "wrong-token"},
            body=b"{}",
        )
        assert st == 403

        # Cross-origin POST -> 403
        st, _, _ = _http(
            port, "POST", "/api/reset",
            headers={"X-USB-REA-Token": state.token, "Origin": "https://evil.example"},
            body=b"{}",
        )
        assert st == 403

        # Forbidden Host header -> 403
        st, _, _ = _http(
            port, "GET", "/api/state",
            headers={"Host": "evil.example:8765"},
        )
        assert st == 403

        # Valid token + localhost origin -> 200
        st, _, data = _http(
            port, "POST", "/api/reset",
            headers={
                "X-USB-REA-Token": state.token,
                "Origin": f"http://127.0.0.1:{port}",
                "Content-Type": "application/json",
            },
            body=b"{}",
        )
        assert st == 200
        assert json.loads(data)["mode"] == "record"
    finally:
        _stop_test_server(httpd, state, thread)


def test_preload_pcap_state_and_exports(tmp_path: Path):
    cap, _ = _make_fan_demo(tmp_path)
    httpd, state, port, thread = _start_test_server(pcap=cap)
    try:
        st, _, data = _http(port, "GET", "/api/state")
        assert st == 200
        snap = json.loads(data)
        assert snap["mode"] == "results"
        assert snap["device_type"] == "fan"
        assert snap["can_export"] == {"driver": True, "report": True, "dissector": True, "control_app": True, "udev": True}
        names = [c["name"] for c in snap["summary"]["commands"]]
        assert "fan" in names and "mode" in names and "color" in names
        fan_cmd = next(c for c in snap["summary"]["commands"] if c["name"] == "fan")
        assert fan_cmd["value_offsets"] == [3, 4]
        assert len(fan_cmd["samples"]) >= 3

        # Export driver, report, dissector
        for ep, marker in (
            ("/api/export/driver", "class "),
            ("/api/export/report", "# "),
            ("/api/export/dissector", "Proto("),
        ):
            st, hdrs, raw = _http(port, "GET", ep)
            assert st == 200
            low = {k.lower(): v for k, v in hdrs.items()}
            assert "attachment;" in low.get("content-disposition", "")
            assert marker in raw.decode("utf-8")
    finally:
        _stop_test_server(httpd, state, thread)


def test_analyze_multipart_and_json_and_blind_gz(tmp_path: Path):
    cap, marks = _make_fan_demo(tmp_path)
    httpd, state, port, thread = _start_test_server()
    try:
        # 1) Multipart upload of pcap + markers_file
        boundary = "----UsbReaTestBoundary"
        parts = [
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="pcap"; filename="fan.pcap"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8") + cap.read_bytes() + b"\r\n",
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="labels_file"; filename="fan.pcap.actions.json"\r\n'
            f"Content-Type: application/json\r\n\r\n".encode("utf-8") + marks.read_bytes() + b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
        body = b"".join(parts)
        st, _, data = _http(
            port, "POST", "/api/analyze",
            headers={
                "X-USB-REA-Token": state.token,
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
            body=body,
        )
        assert st == 200
        snap = json.loads(data)
        assert snap["mode"] == "results"
        assert snap["device_type"] == "fan"
        assert snap["can_export"]["driver"] is True

        # 2) JSON upload of real .pcap.gz sample without labels -> blind mode
        gz_sample = Path(__file__).parent / "data" / "asus-tuf-lc3-lcd.pcap.gz"
        payload = json.dumps({
            "filename": gz_sample.name,
            "pcap_b64": base64.b64encode(gz_sample.read_bytes()).decode("ascii"),
        }).encode("utf-8")
        st, _, data = _http(
            port, "POST", "/api/analyze",
            headers={"X-USB-REA-Token": state.token, "Content-Type": "application/json"},
            body=payload,
        )
        assert st == 200
        snap2 = json.loads(data)
        assert snap2["mode"] == "results"
        assert snap2["device_type"] == "lcd"
        assert snap2["summary"]["kind"] == "blind"
        assert snap2["can_export"]["report"] is True
        assert snap2["can_export"]["driver"] is False

        # Blind report export works; driver export returns friendly 400
        st, _, rep = _http(port, "GET", "/api/export/report")
        assert st == 200 and len(rep) > 50
        st, _, err = _http(port, "GET", "/api/export/driver")
        assert st == 400 and "Traceback" not in err.decode("utf-8")

        # 3) Malformed pcap returns friendly 400 without traceback
        bad = json.dumps({
            "filename": "broken.pcap",
            "pcap_b64": base64.b64encode(b"not a pcap at all").decode("ascii"),
        }).encode("utf-8")
        st, _, data = _http(
            port, "POST", "/api/analyze",
            headers={"X-USB-REA-Token": state.token, "Content-Type": "application/json"},
            body=bad,
        )
        assert st == 400
        msg = json.loads(data)["error"]
        assert "Traceback" not in msg
    finally:
        _stop_test_server(httpd, state, thread)


def test_live_capture_flow_and_xss_label_safety(tmp_path: Path, monkeypatch):
    cap, marks = _make_fan_demo(tmp_path)
    cap_bytes = cap.read_bytes()

    # Fake capture.start that writes a valid pcap so stop_capture can analyze it
    def fake_start(out: str, bus: int = 0, workdir: str = ".") -> int:
        Path(out).write_bytes(cap_bytes)
        return 12345

    def fake_stop(workdir: str = ".") -> bool:
        return True

    monkeypatch.setattr(ui_server.capture_mod, "start", fake_start)
    monkeypatch.setattr(ui_server.capture_mod, "stop", fake_stop)

    httpd, state, port, thread = _start_test_server()
    try:
        hdr = {"X-USB-REA-Token": state.token, "Content-Type": "application/json"}
        st, _, data = _http(port, "POST", "/api/capture/start", headers=hdr, body=b"{}")
        assert st == 200
        assert json.loads(data)["recording"] is True

        # Add a label with HTML/script characters to verify safe JSON handling
        xss_label = '<img src=x onerror="alert(1)">'
        st, _, data = _http(
            port, "POST", "/api/capture/label",
            headers=hdr,
            body=json.dumps({"label": xss_label}).encode("utf-8"),
        )
        assert st == 200
        labels = json.loads(data)["labels"]
        assert len(labels) == 1 and labels[0]["label"] == xss_label

        # Stop capture (timestamps won't match synthetic pcap so it gracefully yields results)
        st, _, data = _http(port, "POST", "/api/capture/stop", headers=hdr, body=b"{}")
        assert st == 200
        assert json.loads(data)["mode"] == "results"
    finally:
        _stop_test_server(httpd, state, thread)

    # Also verify graceful error when capture tool is unavailable
    def fail_start(out: str, bus: int = 0, workdir: str = ".") -> int:
        raise RuntimeError("tshark not found")

    monkeypatch.setattr(ui_server.capture_mod, "start", fail_start)
    httpd2, state2, port2, thread2 = _start_test_server()
    try:
        st, _, data = _http(
            port2, "POST", "/api/capture/start",
            headers={"X-USB-REA-Token": state2.token, "Content-Type": "application/json"},
            body=b"{}",
        )
        assert st == 400
        err = json.loads(data)["error"]
        assert "tshark" in err.lower() and "Traceback" not in err
    finally:
        _stop_test_server(httpd2, state2, thread2)


def test_cli_ui_help(capsys):
    with pytest.raises(SystemExit) as exc:
        cli_main(["ui", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--port" in out and "--no-browser" in out and "--pcap" in out


def test_new_diagram_templates_and_detection():
    from usb_rea.ui import DEVICE_TYPES
    assert DEVICE_TYPES == ("fan", "lamp", "mouse", "headset", "lcd", "psu", "keypad", "generic")
    for kind in ("headset", "psu", "keypad"):
        svg = render_diagram(kind)
        assert svg.startswith("<svg ")
        assert "var(--ink)" in svg and "var(--faint)" in svg
    assert detect_device_type("steelseries-arctis-7.pcap", []) == "headset"
    assert detect_device_type("capture.pcap", ["sidetone", "inactive time"]) == "headset"
    assert detect_device_type("nzxt-epsu.pcap", []) == "psu"
    assert detect_device_type("corsair-hid-psu.pcap", []) == "psu"
    assert detect_device_type("sayodevice-o3c.pcap", []) == "keypad"
    assert detect_device_type("fan.pcap", ["fan"]) == "fan"
    assert detect_device_type("rival.pcap", ["polling rate"]) == "mouse"


def test_catalog_and_devices_api():
    from usb_rea.ui.catalog import catalog
    data = catalog()
    assert data["total"] == 50
    counts = {c["label"]: c["count"] for c in data["categories"]}
    assert counts == {
        "Mice": 10,
        "Headsets": 14,
        "Coolers & Fans": 15,
        "LCD Screens": 5,
        "RGB & Lighting": 3,
        "Power Supplies": 2,
        "Keypads": 1,
    }
    assert set(data["diagrams"]) == set(DEVICE_TYPES)
    rival = catalog("rival 3")["devices"]
    assert any(d["name"] == "SteelSeries Rival 3" and d["vid_pid"] == "1038:1824" for d in rival)
    assert all(d["device_type"] == "mouse" for d in catalog(category="mice")["devices"])
    assert catalog("8089:0009")["devices"][0]["device_type"] == "keypad"

    httpd, state, port, thread = _start_test_server()
    try:
        st, _, raw = _http(port, "GET", "/api/devices")
        assert st == 200
        body = json.loads(raw)
        assert body["total"] == 50
        assert len(body["devices"]) == 50
        st, _, raw = _http(port, "GET", "/api/devices?q=headset&category=headsets")
        found = json.loads(raw)["devices"]
        assert found and all(d["category"] == "headsets" for d in found)
        st, _, raw = _http(port, "GET", "/api/devices?category=mice")
        assert len(json.loads(raw)["devices"]) == 10
        st, _, page = _http(port, "GET", "/")
        html = page.decode("utf-8")
        assert 'id="search-input"' in html
        assert "Search devices..." in html
    finally:
        _stop_test_server(httpd, state, thread)
