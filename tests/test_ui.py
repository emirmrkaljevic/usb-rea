"""Unit and HTTP integration tests for the local usb-rea browser UI."""
from __future__ import annotations

import base64
import http.client
import json
import threading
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


def _export_ui_source():
    path = Path(ui_server.__file__).resolve().parent / "static" / "index.html"
    html = path.read_text(encoding="utf-8")
    start = html.index('      const curFile = appState.filename || "";')
    end = html.index("    } else if (can.report) {", start)
    marker = '  document.addEventListener("keydown", function (ev) {\n    if (ev.key === "Escape" && exportPopoverOpen)'
    close = html.index(marker)
    close_end = html.index("})();\n</script>", close)
    return html[start:end], html[close:close_end]


def test_export_popover_simplified_markup():
    httpd, state, port, thread = _start_test_server()
    try:
        status, _, body = _http(port, "GET", "/")
        assert status == 200
        html = body.decode("utf-8")
    finally:
        _stop_test_server(httpd, state, thread)
    source, _ = _export_ui_source()
    for text in (
        'makeExportRow("System", "Target operating system")',
        'makeExportRow("Driver library", "Driver library")',
        "Includes the driver, USB permissions (udev.rules), and setup notes.",
        "Ready to run on Windows. Includes the driver, quick-start script, and setup notes.",
        "Includes the driver, quick-start script, and a short Zadig setup guide.",
        'pyLink.textContent = "Download .py only"',
        'advBtn.textContent = "Advanced"',
        "appState.default_backend",
        "adv.appendChild(bkParts.row)",
    ):
        assert text in source
        assert text in html
    notes = source[source.index("function exportNoteText"):source.index("function makeExportRow")]
    sentences = [line for line in notes.splitlines() if "Includes the driver" in line]
    assert len(sentences) == 3
    for line in sentences:
        sentence = line[line.index('"'):line.rindex('"') + 1] if 'bkVal ==' not in line else line.split("?", 1)[1]
        for jargon in ("pyusb", "hidapi", "libusb"):
            assert jargon not in sentence.lower()
    assert '"Backend"' not in source
    assert "let exportAdvancedOpen = false;" in html


def test_export_popover_behavior():
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source, close = _export_ui_source()
    dom = r"""
const assert = require("assert");
class El {
  constructor(tag) {
    this.tag = tag; this.children = []; this.dataset = {}; this.attrs = {};
    this.events = {}; this.hidden = false; this.textContent = ""; this.className = "";
    this.classList = {
      toggle: (c, on) => {
        const s = new Set(this.className.split(" ").filter(Boolean));
        if (on) s.add(c); else s.delete(c);
        this.className = Array.from(s).join(" ");
      },
      remove: (c) => this.classList.toggle(c, false),
    };
  }
  appendChild(c) { c.parent = this; this.children.push(c); return c; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(k, f) { this.events[k] = f; }
  click(ev) { if (this.events.click) this.events.click(ev || {stopPropagation() {}}); }
  focus() {}
  contains(el) { for (let e = el; e; e = e.parent) if (e === this) return true; return false; }
}
const bar = new El("div");
const docEvents = {};
function find(el, id) {
  if (el.id === id) return el;
  for (const c of el.children) { const f = find(c, id); if (f) return f; }
  return null;
}
const document = {
  createElement: (tag) => new El(tag),
  getElementById: (id) => find(bar, id),
  addEventListener: (k, f) => { docEvents[k] = f; },
};
function visible(el) {
  if (el.hidden) return "";
  return [el.textContent, ...el.children.map(visible)].filter(Boolean).join(" | ");
}
let driverBackend = "pyusb";
let exportTargetOs = "";
let exportPopoverOpen = false;
let exportAdvancedOpen = false;
let lastSuggestedFile = "";
function render(platform, backend) {
  driverBackend = "pyusb";
  exportTargetOs = "";
  exportPopoverOpen = false;
  exportAdvancedOpen = false;
  lastSuggestedFile = "";
  bar.children = [];
  const appState = {filename: "d.pcap", host_os: platform, default_backend: backend,
                    suggested_backend: backend === "hidapi" ? "pyusb" : "hidapi"};
  build(appState);
}
function build(appState) {
@@SOURCE@@
}
@@CLOSE@@

for (const platform of ["linux", "windows", "macos"]) {
  for (const backend of ["pyusb", "hidapi"]) {
    render(platform, backend);
    const btn = document.getElementById("export-driver-btn");
    const pop = document.getElementById("export-popover");
    const adv = document.getElementById("export-advanced");
    const toggle = document.getElementById("export-advanced-toggle");
    btn.click();
    assert(pop.className.includes("open"));
    assert.strictEqual(adv.hidden, true);
    const os = platform === "windows" ? "windows" : "linux";
    const dl = pop.children.find(c => c.className.includes("export-pop-download"));
    const links = pop.children.find(c => c.className === "export-pop-links").children;
    assert.strictEqual(dl.href, "/api/export/bundle?os=" + os + "&backend=" + backend);
    assert.strictEqual(links[0].href, "/api/export/driver?backend=" + backend);
    assert.deepStrictEqual(links.map(l => l.textContent), ["Download .py only", "Advanced"]);
    assert(!/pyusb|hidapi|libusb|Backend/.test(visible(pop)), visible(pop));
    assert(visible(pop).includes("System"));

    const osButtons = pop.children[0].children[1].children;
    osButtons[1].click();
    assert.strictEqual(dl.textContent, "Download Windows .zip");
    const note = pop.children.find(c => c.className === "export-pop-note");
    assert(note.textContent.includes(backend === "hidapi" ? "Ready to run on Windows" : "Zadig"));
    osButtons[0].click();
    assert(note.textContent.includes("udev.rules"));

    toggle.click();
    assert.strictEqual(adv.hidden, false);
    assert.strictEqual(toggle.attrs["aria-expanded"], "true");
    assert(visible(adv).includes("Driver library"));
    const libButtons = adv.children[0].children[1].children;
    assert(libButtons.find(b => b.dataset.val === backend).className.includes("active"));
    const other = backend === "hidapi" ? "pyusb" : "hidapi";
    libButtons.find(b => b.dataset.val === other).click();
    assert.strictEqual(dl.href, "/api/export/bundle?os=linux&backend=" + other);
    assert.strictEqual(links[0].href, "/api/export/driver?backend=" + other);

    docEvents.keydown({key: "Escape"});
    assert(!pop.className.includes("open"));
    btn.click();
    assert.strictEqual(adv.hidden, true);

    toggle.click();
    docEvents.click({target: new El("div")});
    assert(!pop.className.includes("open"));
    btn.click();
    assert.strictEqual(adv.hidden, true);

    toggle.click();
    btn.click();
    btn.click();
    assert.strictEqual(adv.hidden, true);
  }
}
"""
    script = dom.replace("@@SOURCE@@", source).replace("@@CLOSE@@", close)
    result = subprocess.run([node, "-"], input=script, text=True, encoding="utf-8",
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
