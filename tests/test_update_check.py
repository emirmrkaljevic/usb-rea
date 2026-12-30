"""Tests for the non-blocking, offline-safe update-available check."""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from pathlib import Path

from usb_rea import update_check as uc
from usb_rea.ui.server import create_server


def test_version_parsing_and_comparison():
    assert uc.parse_version("0.9.0") == (0, 9, 0)
    assert uc.parse_version("1.12.3") == (1, 12, 3)
    assert uc.parse_version("0.9.0rc1") is None
    assert uc.parse_version("not-a-version") is None
    assert uc.parse_version("0.9.0; rm -rf /") is None
    assert uc.parse_version(None) is None

    assert uc.is_newer("0.9.1", "0.9.0") is True
    assert uc.is_newer("1.0.0", "0.9.9") is True
    assert uc.is_newer("0.9.0", "0.9.0") is False
    assert uc.is_newer("0.8.9", "0.9.0") is False
    assert uc.is_newer("bad", "0.9.0") is False


def test_cache_hit_and_expiry(tmp_path: Path):
    cache_file = tmp_path / "update-check.json"
    calls = []

    def fake_fetch(_timeout: float) -> str | None:
        calls.append(1)
        return "0.9.5"

    t0 = 1_700_000_000.0
    info = uc.check_update(
        current="0.9.0",
        cache_file=cache_file,
        force=True,
        fetcher=fake_fetch,
        now=t0,
    )
    assert info == {
        "latest": "0.9.5",
        "current": "0.9.0",
        "command": "pip install -U usb-rea",
    }
    assert len(calls) == 1
    assert cache_file.is_file()

    # Within TTL: uses cache, does not call fetcher again
    info2 = uc.check_update(
        current="0.9.0",
        cache_file=cache_file,
        force=True,
        fetcher=fake_fetch,
        now=t0 + 3600,
    )
    assert info2 == info
    assert len(calls) == 1

    # Expired TTL: calls fetcher again
    info3 = uc.check_update(
        current="0.9.0",
        cache_file=cache_file,
        force=True,
        fetcher=fake_fetch,
        now=t0 + uc.CACHE_TTL + 10,
    )
    assert info3 == info
    assert len(calls) == 2


def test_network_failure_and_invalid_version_return_none(tmp_path: Path):
    cache_file = tmp_path / "update-check.json"

    def failing_fetch(_timeout: float) -> str | None:
        raise OSError("network unreachable")

    assert uc.check_update(
        current="0.9.0",
        cache_file=cache_file,
        force=True,
        fetcher=failing_fetch,
    ) is None

    def bad_version_fetch(_timeout: float) -> str | None:
        return "0.9.9<script>alert(1)</script>"

    assert uc.check_update(
        current="0.9.0",
        cache_file=cache_file,
        force=True,
        fetcher=bad_version_fetch,
    ) is None
    assert not cache_file.exists()


def test_opt_out_env_skips_network(tmp_path: Path, monkeypatch):
    called = []

    def boom(_timeout: float) -> str | None:
        called.append(True)
        return "9.9.9"

    assert uc.is_disabled({"USB_REA_NO_UPDATE_CHECK": "1"}) is True
    assert uc.is_disabled({"CI": "true"}) is True
    assert uc.is_disabled({"PYTEST_CURRENT_TEST": "x"}) is True
    assert uc.is_disabled({}) is False

    monkeypatch.setenv("USB_REA_NO_UPDATE_CHECK", "1")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("CI", raising=False)
    assert uc.check_update(
        current="0.9.0",
        cache_file=tmp_path / "c.json",
        fetcher=boom,
    ) is None
    assert called == []


def test_format_cli_notice():
    msg = uc.format_cli_notice({
        "latest": "0.9.1",
        "current": "0.9.0",
        "command": "pip install -U usb-rea",
    })
    assert msg == "usb-rea 0.9.1 is available (you have 0.9.0). Update with: pip install -U usb-rea"


def test_ui_state_exposes_update_available_nonblocking():
    httpd, state = create_server("127.0.0.1", 0)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/api/state") as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert "update_available" in data
        assert data["update_available"] is None

        # Simulate background update check finding a newer version
        done = threading.Event()

        def fake_checker():
            done.set()
            return {"latest": "0.9.9", "current": "0.9.0", "command": "pip install -U usb-rea"}

        state.start_update_check(checker=fake_checker)
        assert done.wait(timeout=2.0)
        # Allow lock assignment to complete
        deadline = time.time() + 1.0
        while state.snapshot()["update_available"] is None and time.time() < deadline:
            time.sleep(0.01)

        with urllib.request.urlopen(f"{base}/api/state") as resp:
            data2 = json.loads(resp.read().decode("utf-8"))
        assert data2["update_available"] == {
            "latest": "0.9.9",
            "current": "0.9.0",
            "command": "pip install -U usb-rea",
        }
    finally:
        httpd.shutdown()
        httpd.server_close()
        state.cleanup()
