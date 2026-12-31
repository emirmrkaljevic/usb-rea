"""Defensive regression tests for the local UI, standalone control app, gzip reader and update cache."""
from __future__ import annotations

import gzip
import http.client
import json
import os
import socket
import stat
import threading
import time
from pathlib import Path

import pytest

from usb_rea import update_check as uc
from usb_rea.cli import main as cli_main
from usb_rea.pcap import MAX_DECOMPRESSED_BYTES, read_transfers
from usb_rea.synth import make_capture
from usb_rea.ui import generate_control_app
from usb_rea.ui import server as ui_server
from usb_rea.ui.server import UIState, create_server
from usb_rea.pipeline import analyze


def _start(**kwargs):
    httpd, state = create_server(host=kwargs.pop("host", "127.0.0.1"), port=0, **kwargs)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, state, port, t


def _stop(httpd, state, thread):
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=3)
    state.cleanup()


def _req(port, method, path, *, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
    finally:
        conn.close()


def _raw(port, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(request)
        chunks = []
        while True:
            try:
                data = s.recv(65536)
            except socket.timeout:
                break
            if not data:
                break
            chunks.append(data)
            if b"\r\n\r\n" in b"".join(chunks) and len(data) < 65536:
                break
        return b"".join(chunks)


def _status(raw: bytes) -> int:
    return int(raw.split(b" ", 2)[1])


@pytest.fixture
def fan(tmp_path):
    cap, marks = make_capture(tmp_path / "fan.pcap")
    return Path(cap), Path(marks)


def _bomb(size: int) -> bytes:
    return gzip.compress(b"\0" * size)


# --- gzip caps -------------------------------------------------------------

def test_gzip_reader_caps_single_layer(fan, tmp_path, monkeypatch):
    cap, _ = fan
    monkeypatch.setattr("usb_rea.pcap.MAX_DECOMPRESSED_BYTES", 1024)
    gz = tmp_path / "big.pcap.gz"
    gz.write_bytes(_bomb(64 * 1024))
    with pytest.raises(ValueError, match="size limit"):
        read_transfers(gz)
    ok = tmp_path / "fan.pcap.gz"
    ok.write_bytes(gzip.compress(cap.read_bytes()))
    monkeypatch.setattr("usb_rea.pcap.MAX_DECOMPRESSED_BYTES", MAX_DECOMPRESSED_BYTES)
    assert read_transfers(ok)


def test_gzip_reader_caps_nested_layers(fan, tmp_path, monkeypatch):
    cap, _ = fan
    inner = gzip.compress(b"\0" * (256 * 1024))
    nested = tmp_path / "nested.pcap.gz"
    nested.write_bytes(gzip.compress(inner))
    monkeypatch.setattr("usb_rea.pcap.MAX_DECOMPRESSED_BYTES", 4096)
    with pytest.raises(ValueError, match="size limit"):
        read_transfers(nested)
    monkeypatch.setattr("usb_rea.pcap.MAX_DECOMPRESSED_BYTES", MAX_DECOMPRESSED_BYTES)
    double = tmp_path / "double.pcap.gz"
    double.write_bytes(gzip.compress(gzip.compress(cap.read_bytes())))
    assert [t.data for t in read_transfers(double)] == [t.data for t in read_transfers(cap)]
    deep = tmp_path / "deep.pcap.gz"
    data = cap.read_bytes()
    for _ in range(4):
        data = gzip.compress(data)
    deep.write_bytes(data)
    with pytest.raises(ValueError, match="nested too deeply"):
        read_transfers(deep)


def test_gzip_errors_do_not_include_directories(tmp_path):
    bad = tmp_path / "broken.pcap"
    bad.write_bytes(b"not a capture")
    with pytest.raises(ValueError) as ei:
        read_transfers(bad)
    assert str(tmp_path) not in str(ei.value)
    assert "broken.pcap" in str(ei.value)


def _upload_json(port, token, raw: bytes, filename: str):
    import base64
    body = json.dumps({"pcap_b64": base64.b64encode(raw).decode(), "filename": filename}).encode()
    return _req(port, "POST", "/api/analyze", headers={
        "Content-Type": "application/json",
        "X-USB-REA-Token": token,
    }, body=body)


def test_ui_rejects_gzip_bomb_and_nested_gzip(fan):
    cap, _ = fan
    httpd, state, port, thread = _start()
    try:
        st, _, body = _upload_json(port, state.token, gzip.compress(gzip.compress(cap.read_bytes())), "fan.pcap.gz")
        assert st == 400
        assert "Nested gzip" in json.loads(body)["error"]
        inner = gzip.compress(b"\0" * (2 * 1024 * 1024))
        st, _, body = _upload_json(port, state.token, gzip.compress(inner), "nested.pcap.gz")
        assert st == 400
        assert "Nested gzip" in json.loads(body)["error"]
        st, _, _ = _upload_json(port, state.token, gzip.compress(cap.read_bytes()), "fan.pcap.gz")
        assert st == 200
    finally:
        _stop(httpd, state, thread)


def test_ui_single_gzip_bomb_rejected(monkeypatch):
    monkeypatch.setattr(ui_server, "MAX_UPLOAD_BYTES", 1024 * 1024)
    httpd, state, port, thread = _start()
    try:
        st, _, body = _upload_json(port, state.token, _bomb(4 * 1024 * 1024), "bomb.pcap.gz")
        assert st == 400
        assert "64 MB" in json.loads(body)["error"]
    finally:
        _stop(httpd, state, thread)


# --- bind host -------------------------------------------------------------

@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "::"])
def test_non_local_host_refused_without_allow_remote(host):
    with pytest.raises(ValueError, match="allow-remote"):
        create_server(host=host, port=0)
    with pytest.raises(ValueError, match="allow-remote"):
        ui_server.serve(host=host, port=0, open_browser=False)


def test_cli_refuses_non_local_host(capsys):
    assert cli_main(["ui", "--host", "0.0.0.0", "--no-browser", "--port", "0"]) == 2
    assert "allow-remote" in capsys.readouterr().err


def test_allow_remote_warns_on_stderr(capsys):
    httpd, state = create_server(host="0.0.0.0", port=0, allow_remote=True)
    try:
        assert "warning" in capsys.readouterr().err
    finally:
        httpd.server_close()
        state.cleanup()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_loopback_hosts_still_allowed(host, capsys):
    httpd, state = create_server(host=host, port=0)
    try:
        assert "warning" not in capsys.readouterr().err
    finally:
        httpd.server_close()
        state.cleanup()


# --- request checks on the main UI ------------------------------------------

def test_hostile_and_missing_host_on_index_rejected():
    httpd, state, port, thread = _start()
    try:
        raw = _raw(port, b"GET / HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
        assert _status(raw) == 403
        assert state.token.encode() not in raw
        raw = _raw(port, b"GET / HTTP/1.1\r\nConnection: close\r\n\r\n")
        assert _status(raw) == 403
        assert state.token.encode() not in raw
        st, _, _ = _req(port, "GET", "/", headers={"Host": "localhost"})
        assert st == 200
    finally:
        _stop(httpd, state, thread)


def test_non_ascii_token_returns_403():
    httpd, state, port, thread = _start()
    try:
        raw = _raw(
            port,
            b"POST /api/reset HTTP/1.1\r\nHost: 127.0.0.1\r\nX-USB-REA-Token: \xc3\xa9\xff\r\n"
            b"Content-Length: 0\r\nConnection: close\r\n\r\n",
        )
        assert _status(raw) == 403
    finally:
        _stop(httpd, state, thread)


def test_transfer_encoding_and_bad_content_length_rejected():
    httpd, state, port, thread = _start()
    token = state.token.encode()
    try:
        raw = _raw(
            port,
            b"POST /api/reset HTTP/1.1\r\nHost: 127.0.0.1\r\nX-USB-REA-Token: " + token
            + b"\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n0\r\n\r\n",
        )
        assert _status(raw) == 400
        for value in (b"-5", b"abc", b"1.5"):
            raw = _raw(
                port,
                b"POST /api/reset HTTP/1.1\r\nHost: 127.0.0.1\r\nX-USB-REA-Token: " + token
                + b"\r\nContent-Length: " + value + b"\r\nConnection: close\r\n\r\n",
            )
            assert _status(raw) == 400, value
    finally:
        _stop(httpd, state, thread)


def test_handler_has_socket_timeout():
    httpd, state, port, thread = _start()
    try:
        assert httpd.RequestHandlerClass.timeout == 30
    finally:
        _stop(httpd, state, thread)


# --- upload names, paths ---------------------------------------------------

@pytest.mark.parametrize("name", [".", "..", "...", "", "  "])
def test_odd_upload_filenames_are_safe(fan, name):
    cap, _ = fan
    httpd, state, port, thread = _start()
    try:
        st, _, body = _upload_json(port, state.token, cap.read_bytes(), name)
        assert st == 200, body
        assert state.capture_path is not None
        assert state.capture_path.parent == state._tmpdir
        assert state.capture_path.name == "capture.pcapng"
        if os.name != "nt":
            assert stat.S_IMODE(state.capture_path.stat().st_mode) == 0o600
    finally:
        _stop(httpd, state, thread)


def test_upload_does_not_follow_symlink(fan, tmp_path):
    cap, _ = fan
    state = UIState()
    try:
        target = tmp_path / "outside.pcap"
        target.write_bytes(b"keep")
        try:
            (state._tmpdir / "fan.pcap").symlink_to(target)
        except OSError as exc:
            pytest.skip(f"symlinks unavailable: {exc}")
        state.analyze_bytes(cap.read_bytes(), "fan.pcap")
        assert target.read_bytes() == b"keep"
        assert not (state._tmpdir / "fan.pcap").is_symlink()
    finally:
        state.cleanup()


def test_ui_errors_and_reports_hide_temp_paths(fan):
    cap, marks = fan
    httpd, state, port, thread = _start()
    tmp = str(state._tmpdir)
    try:
        st, _, body = _upload_json(port, state.token, b"garbage bytes", "bad.pcap")
        assert st == 400
        assert tmp not in body.decode()
        assert "bad.pcap" in body.decode()
        st, _, _ = _req(port, "POST", "/api/analyze", headers={
            "Content-Type": "multipart/form-data; boundary=xx",
            "X-USB-REA-Token": state.token,
        }, body=(
            b"--xx\r\nContent-Disposition: form-data; name=\"pcap\"; filename=\"fan.pcap\"\r\n\r\n"
            + cap.read_bytes()
            + b"\r\n--xx\r\nContent-Disposition: form-data; name=\"markers_file\"; filename=\"fan.pcap.actions.json\"\r\n\r\n"
            + marks.read_bytes()
            + b"\r\n--xx--\r\n"
        ))
        assert st == 200
        st, _, report = _req(port, "GET", "/api/export/report")
        assert st == 200
        assert tmp not in report.decode()
        assert "fan.pcap" in report.decode()
    finally:
        _stop(httpd, state, thread)


def test_blind_report_hides_temp_path(fan):
    cap, _ = fan
    httpd, state, port, thread = _start()
    try:
        st, _, _ = _upload_json(port, state.token, cap.read_bytes(), "blind.pcap")
        assert st == 200
        st, _, report = _req(port, "GET", "/api/export/report")
        assert st == 200
        assert str(state._tmpdir) not in report.decode()
    finally:
        _stop(httpd, state, thread)


def test_preload_checks_size_before_reading(fan, monkeypatch):
    cap, _ = fan
    monkeypatch.setattr(ui_server, "MAX_UPLOAD_BYTES", 10)
    state = UIState()
    try:
        with pytest.raises(ValueError, match="size limit"):
            state.load_file(cap)
    finally:
        state.cleanup()


def test_preload_checks_markers_sidecar_size(fan, monkeypatch):
    cap, marks = fan
    sidecar = cap.with_name(cap.name + ".actions.json")
    if not sidecar.exists():
        sidecar.write_bytes(marks.read_bytes() if marks.exists() else b"[]")
    state = UIState()
    try:
        monkeypatch.setattr(ui_server, "MAX_UPLOAD_BYTES", cap.stat().st_size + 1)
        sidecar.write_bytes(b" " * (cap.stat().st_size + 100))
        with pytest.raises(ValueError, match="Markers file exceeds"):
            state.load_file(cap)
    finally:
        state.cleanup()


# --- update cache ------------------------------------------------------------

def test_update_cache_refuses_symlinked_directory(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "usb-rea"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    uc.write_cache("9.9.9", link / "update-check.json")
    assert list(real.iterdir()) == []
    (real / "update-check.json").write_text(json.dumps({"checked_at": time.time(), "latest": "9.9.9"}), encoding="utf-8")
    assert uc.read_cache(link / "update-check.json") is None


def test_update_cache_file_is_private_and_atomic(tmp_path):
    cache = tmp_path / "usb-rea" / "update-check.json"
    uc.write_cache("9.9.9", cache)
    assert uc.read_cache(cache) == "9.9.9"
    if os.name != "nt":
        assert stat.S_IMODE(cache.stat().st_mode) == 0o600
    assert sorted(p.name for p in cache.parent.iterdir()) == ["update-check.json"]
    target = tmp_path / "elsewhere.json"
    target.write_text("{}", encoding="utf-8")
    linked = tmp_path / "linked.json"
    try:
        linked.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    uc.write_cache("9.9.8", linked)
    assert target.read_text(encoding="utf-8") == "{}"


# --- standalone control app ---------------------------------------------------

def _standalone(fan_paths, tmp_path):
    cap, marks = fan_paths
    proto = analyze(cap, markers=marks)
    src = generate_control_app(proto, device_type="fan")
    ns: dict = {"__name__": "standalone_panel"}
    exec(compile(src, "panel.py", "exec"), ns)
    return ns


def test_standalone_control_app_hardening(fan, tmp_path):
    ns = _standalone(fan, tmp_path)
    started = {}
    orig = ns["ThreadingHTTPServer"]

    class Capturing(orig):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            started["httpd"] = self

    ns["ThreadingHTTPServer"] = Capturing
    t = threading.Thread(target=lambda: ns["serve"](port=0, open_browser=False), daemon=True)
    t.start()
    for _ in range(100):
        if "httpd" in started:
            break
        time.sleep(0.05)
    httpd = started["httpd"]
    port = httpd.server_address[1]
    try:
        assert httpd.RequestHandlerClass.timeout == 30
        raw = _raw(port, b"GET / HTTP/1.1\r\nConnection: close\r\n\r\n")
        assert _status(raw) == 403
        raw = _raw(port, b"GET / HTTP/1.1\r\nHost: \r\nConnection: close\r\n\r\n")
        assert _status(raw) == 403
        raw = _raw(port, b"GET / HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
        assert _status(raw) == 403
        for host in ("[::1]", f"[::1]:{port}", "127.0.0.1", "localhost"):
            st, hdrs, body = _req(port, "GET", "/", headers={"Host": host})
            assert st == 200, host
            assert hdrs.get("cache-control") == "no-store"
            assert "frame-ancestors 'none'" in hdrs.get("content-security-policy", "")
            assert hdrs.get("x-content-type-options") == "nosniff"
            assert hdrs.get("x-frame-options") == "DENY"
        st, hdrs, _ = _req(port, "GET", "/api/state", headers={"Host": "localhost"})
        assert st == 200
        assert hdrs.get("cache-control") == "no-store"
        assert "content-security-policy" in hdrs

        raw = _raw(
            port,
            b"POST /api/dry-run HTTP/1.1\r\nHost: 127.0.0.1\r\nX-USB-REA-Token: \xc3\xa9\r\n"
            b"Content-Length: 2\r\nConnection: close\r\n\r\n{}",
        )
        assert _status(raw) == 403
        import re
        token = re.search(rb'name="usb-rea-token" content="([^"]+)"', body).group(1)
        raw = _raw(
            port,
            b"POST /api/dry-run HTTP/1.1\r\nHost: 127.0.0.1\r\nX-USB-REA-Token: " + token
            + b"\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n0\r\n\r\n",
        )
        assert _status(raw) == 400
        for value in (b"-1", b"xyz"):
            raw = _raw(
                port,
                b"POST /api/dry-run HTTP/1.1\r\nHost: 127.0.0.1\r\nX-USB-REA-Token: " + token
                + b"\r\nContent-Length: " + value + b"\r\nConnection: close\r\n\r\n",
            )
            assert _status(raw) == 400, value
        raw = _raw(
            port,
            b"POST /api/dry-run HTTP/1.1\r\nHost: [::1]\r\nX-USB-REA-Token: " + token
            + b'\r\nContent-Length: 17\r\nConnection: close\r\n\r\n{"dry_run": true}',
        )
        assert _status(raw) == 200
    finally:
        httpd.shutdown()
        httpd.server_close()
        t.join(timeout=3)


def test_ui_analysis_errors_are_generic(fan, monkeypatch, capsys):
    cap, marks = fan
    httpd, state, port, thread = _start()
    try:
        def boom(*a, **k):
            raise ValueError("could not convert string to float: 'turbo'")
        monkeypatch.setattr(ui_server, "analyze", boom)
        st, _, body = _req(port, "POST", "/api/analyze", headers={
            "Content-Type": "multipart/form-data; boundary=xx",
            "X-USB-REA-Token": state.token,
        }, body=(
            b"--xx\r\nContent-Disposition: form-data; name=\"pcap\"; filename=\"fan.pcap\"\r\n\r\n"
            + cap.read_bytes()
            + b"\r\n--xx\r\nContent-Disposition: form-data; name=\"markers_file\"; filename=\"fan.pcap.actions.json\"\r\n\r\n"
            + marks.read_bytes()
            + b"\r\n--xx--\r\n"
        ))
        assert st == 400
        msg = json.loads(body)["error"]
        assert "turbo" not in msg
        assert "could not convert" not in msg
        assert msg.startswith("Could not analyze fan.pcap.")
        assert "turbo" in capsys.readouterr().err
    finally:
        _stop(httpd, state, thread)
