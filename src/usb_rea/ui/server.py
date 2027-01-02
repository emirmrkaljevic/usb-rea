"""Stdlib local HTTP server for the usb-rea browser interface."""
from __future__ import annotations

import base64
import hmac
import json
import os
import secrets
import shutil
import sys
import tempfile
import zlib
import threading
import time
import urllib.parse
import webbrowser
from email.parser import BytesParser
from email.policy import default as email_policy
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any

from .. import capture as capture_mod
from ..actions import append_marker, read_labels
from ..blind import blind, render_blind
from ..dissector import generate as generate_dissector
from ..infer import Protocol
from ..pcap import CaptureFormatError, gunzip_limited
from ..pipeline import analyze, default_markers, sha256
from ..report import render as render_report
from ..scaffold import BACKENDS, generate as generate_driver, uses_hid
from ..bundle import TARGET_OSES, build_bundle, host_os
from ..udev import generate_udev_rules, is_valid_id, udev_filename
from ..update_check import check_update
from .catalog import catalog
from .control import ControlSession, generate_control_app
from .diagrams import render_diagram
from .summarize import summarize_blind, summarize_protocol

MAX_UPLOAD_BYTES = 64 * 1024 * 1024  # 64 MB
TOKEN_HEADER = "X-USB-REA-Token"
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})


def _safe_filename(name: str) -> str:
    base = Path(name or "capture.pcapng").name
    cleaned = "".join(ch for ch in base if ch.isalnum() or ch in "._- ").strip()
    if not cleaned or set(cleaned) <= {"."}:
        return "capture.pcapng"
    return cleaned


def _write_private(path: Path, data: bytes) -> None:
    """Write data to a new private file, never following or replacing a symlink in place."""
    if path.is_symlink() or path.exists():
        path.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    return h in ("127.0.0.1", "localhost", "::1")


def check_bind_host(host: str, allow_remote: bool = False) -> None:
    """Refuse to bind the local UI to a non-loopback address unless explicitly allowed."""
    if is_loopback_host(host):
        return
    if not allow_remote:
        raise ValueError(
            f"refusing to bind usb-rea ui to {host!r}: the interface is meant for local use only. "
            "Use 127.0.0.1, or pass --allow-remote if you really want to expose it on the network."
        )
    import sys
    print(
        f"usb-rea: warning: listening on {host}, which is not a local-only address. "
        "Anyone who can reach this port can read the session and send commands to connected USB devices.",
        file=sys.stderr,
    )


def _maybe_gunzip(raw: bytes, filename: str) -> tuple[bytes, str]:
    if raw[:2] == b"\x1f\x8b" or filename.lower().endswith(".gz"):
        try:
            out = gunzip_limited(raw, MAX_UPLOAD_BYTES)
        except ValueError:
            raise ValueError("Decompressed capture exceeds the 64 MB size limit.") from None
        except (OSError, EOFError, zlib.error):
            raise ValueError("Damaged gzip capture file.") from None
        if out[:2] == b"\x1f\x8b":
            raise ValueError("Nested gzip captures are not supported. Decompress the file first.")
        out_name = filename[:-3] if filename.lower().endswith(".gz") else filename
        return out, out_name or "capture.pcap"
    return raw, filename


def _parse_labels_text(text: str) -> list[str]:
    text = text.strip()
    if not text:
        return []
    # JSON list of strings
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed):
                return [x.strip() for x in parsed if x.strip()]
        except ValueError:
            pass
    # CSV / newline / semicolon separated
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if len(lines) == 1 and ";" in lines[0]:
        return [s.strip() for s in lines[0].split(";") if s.strip()]
    out: list[str] = []
    for ln in lines:
        if "," in ln and len(ln.split(",")) == 2 and ln.split(",")[0].lower() in ("label", "action"):
            continue
        out.append(ln)
    return out


def _parse_multipart(content_type: str, body: bytes) -> dict[str, tuple[bytes, str | None]]:
    """Parse multipart/form-data using stdlib email.parser (Python 3.10-3.14 safe)."""
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
    msg = BytesParser(policy=email_policy).parsebytes(header + body)
    if not msg.is_multipart():
        raise ValueError("Expected multipart/form-data payload.")
    fields: dict[str, tuple[bytes, str | None]] = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        fields[str(name)] = (payload, filename)
    return fields


def _generic_analysis_error(state, display_name, exc):
    print(f"usb-rea ui: could not analyze {display_name}: {type(exc).__name__}: "
          f"{state._clean_message(str(exc))}", file=sys.stderr)
    shown = _safe_filename(display_name)
    return ValueError(
        f"Could not analyze {shown}. Make sure it is a valid USB capture (.pcap, .pcapng or .gz) "
        "and that the labels or markers file matches it."
    )


class UIState:
    """Thread-safe state for one local usb-rea UI server session."""

    def __init__(self, *, token: str | None = None) -> None:
        self.token = token or secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._tmpdir = Path(tempfile.mkdtemp(prefix="usb-rea-ui-"))
        self.mode: str = "record"
        self.recording: bool = False
        self.started_at: float | None = None
        self.capture_path: Path | None = None
        self.markers_path: Path | None = None
        self.filename: str = ""
        self.labels: list[dict[str, Any]] = []
        self.protocol: Protocol | None = None
        self.blind_data: dict[str, Any] | None = None
        self.summary: dict[str, Any] | None = None
        self.device_type: str = "generic"
        self.control: ControlSession | None = None
        self.update_available: dict[str, str] | None = None

    def start_update_check(self, *, checker: Any = None) -> None:
        """Check PyPI for a newer version in a background daemon thread without blocking startup."""
        fn = checker or check_update

        def _worker() -> None:
            try:
                info = fn()
            except Exception:
                info = None
            if info:
                with self._lock:
                    self.update_available = dict(info)

        threading.Thread(target=_worker, daemon=True).start()

    def cleanup(self) -> None:
        with self._lock:
            if self.recording:
                try:
                    capture_mod.stop(str(self._tmpdir))
                except Exception:
                    pass
                self.recording = False
            shutil.rmtree(self._tmpdir, ignore_errors=True)

    def _udev_ids(self) -> tuple[int, int] | None:
        """VID and PID of the current analysis. Caller holds self._lock."""
        vid = pid = None
        if self.protocol is not None:
            vid, pid = self.protocol.vid, self.protocol.pid
        elif self.blind_data is not None:
            vid, pid = self.blind_data.get("vid"), self.blind_data.get("pid")
        if is_valid_id(vid) and is_valid_id(pid):
            return vid, pid
        return None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            elapsed = 0.0
            if self.recording and self.started_at is not None:
                elapsed = max(0.0, time.time() - self.started_at)
            has_proto = self.protocol is not None
            has_blind = self.blind_data is not None
            return {
                "mode": self.mode,
                "recording": self.recording,
                "elapsed": round(elapsed, 1),
                "filename": self.filename,
                "device_type": self.device_type,
                "device_svg": render_diagram(self.device_type),
                "labels": list(self.labels),
                "summary": self.summary,
                "control": self.control.snapshot() if self.control is not None else None,
                "host_os": host_os(),
                "suggested_backend": "hidapi" if (has_proto and uses_hid(self.protocol)) else "pyusb",
                "default_backend": "hidapi" if (has_proto and uses_hid(self.protocol)) else "pyusb",
                "update_available": dict(self.update_available) if self.update_available else None,
                "devices_found": list(getattr(self, "devices_found", [])),
                "device_choice_needed": bool(getattr(self, "device_choice_needed", False)),
                "can_export": {
                    "driver": has_proto,
                    "report": has_proto or has_blind,
                    "dissector": has_proto,
                    "control_app": has_proto,
                    "udev": self._udev_ids() is not None,
                },
            }

    def choose_device(self, device: str) -> dict[str, Any]:
        last = getattr(self, "_last_analysis", None)
        if last is None:
            raise ValueError("Open or record a capture first.")
        device = str(device or "").strip()
        if not device or len(device) > 20:
            raise ValueError("Pick a device from the list.")
        cap_path, display_name, markers_path, labels = last
        return self._run_analysis(cap_path, display_name, markers_path=markers_path, labels=labels, device=device)

    def reset(self) -> dict[str, Any]:
        with self._lock:
            if self.recording:
                try:
                    capture_mod.stop(str(self._tmpdir))
                except Exception:
                    pass
            self.mode = "record"
            self.recording = False
            self.started_at = None
            self.capture_path = None
            self.markers_path = None
            self.filename = ""
            self.labels = []
            self.protocol = None
            self.blind_data = None
            self.summary = None
            self.device_type = "generic"
            self.control = None
        return self.snapshot()

    def start_capture(self, bus: int = 0) -> dict[str, Any]:
        with self._lock:
            if self.recording:
                raise ValueError("A capture is already running.")
            cap = self._tmpdir / "live-capture.pcapng"
            marks = default_markers(cap)
            if cap.exists():
                cap.unlink()
            if marks.exists():
                marks.unlink()
            try:
                capture_mod.start(str(cap), bus=bus, workdir=str(self._tmpdir))
            except (RuntimeError, FileNotFoundError, PermissionError, OSError) as exc:
                raise RuntimeError(
                    f"Could not start live USB capture: {exc}. "
                    "You can still open an existing .pcap or .pcapng file."
                ) from exc
            try:
                from ..devices import snapshot_connected, write_sidecar
                write_sidecar(cap, snapshot_connected())
            except OSError:
                pass
            self.mode = "record"
            self.recording = True
            self.started_at = time.time()
            self.capture_path = cap
            self.markers_path = marks
            self.filename = cap.name
            self.labels = []
            self.protocol = None
            self.blind_data = None
            self.summary = None
            self.device_type = "generic"
            self.control = None
        return self.snapshot()

    def add_label(self, label: str) -> dict[str, Any]:
        cleaned = (label or "").strip()
        if not cleaned:
            raise ValueError("Label cannot be empty.")
        if len(cleaned) > 200:
            raise ValueError("Label is too long (maximum 200 characters).")
        with self._lock:
            if not self.recording or self.markers_path is None:
                raise ValueError("No capture is currently running.")
            entry = append_marker(self.markers_path, cleaned)
            elapsed = max(0.0, time.time() - (self.started_at or time.time()))
            self.labels.append({
                "label": cleaned,
                "ts": entry.get("ts", time.time()),
                "elapsed": round(elapsed, 1),
            })
        return self.snapshot()

    def stop_capture(self) -> dict[str, Any]:
        with self._lock:
            if not self.recording or self.capture_path is None:
                raise ValueError("No capture is currently running.")
            try:
                capture_mod.stop(str(self._tmpdir))
            finally:
                self.recording = False
            cap = self.capture_path
            marks = self.markers_path
            fname = self.filename
            has_labels = bool(self.labels)
        note = capture_mod.last_stop_note
        if note is None and cap.exists() and cap.stat().st_size > 0:
            note = capture_mod.empty_capture_message(cap)
        if note or not cap.exists() or cap.stat().st_size == 0:
            if not note:
                note = capture_mod.empty_capture_message(cap) or (
                    "Nothing was recorded: the capture file has no USB traffic."
                )
            snap = self.reset()
            snap["notice"] = note
            return snap
        return self._run_analysis(
            cap,
            fname,
            markers_path=marks if (has_labels and marks and marks.exists()) else None,
            labels=None,
        )

    def load_file(self, pcap_path: str | Path, labels_path: str | Path | None = None) -> dict[str, Any]:
        src = Path(pcap_path)
        if not src.is_file():
            raise FileNotFoundError(f"Capture file not found: {src}")
        if src.stat().st_size > MAX_UPLOAD_BYTES:
            raise ValueError("Capture file exceeds the 64 MB size limit.")
        raw = src.read_bytes()
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError("Capture file exceeds the 64 MB size limit.")
        labels_list = read_labels(str(labels_path)) if labels_path else None
        markers_raw: bytes | None = None
        sidecar = default_markers(src)
        if not labels_list and sidecar.is_file():
            if sidecar.stat().st_size > MAX_UPLOAD_BYTES:
                raise ValueError("Markers file exceeds the 64 MB size limit.")
            markers_raw = sidecar.read_bytes()
        from ..devices import sidecar_path
        dev_side = sidecar_path(src)
        devices_raw: bytes | None = None
        if dev_side.is_file() and dev_side.stat().st_size < 4 * 1024 * 1024:
            devices_raw = dev_side.read_bytes()
        return self.analyze_bytes(
            raw, src.name, labels=labels_list, markers_bytes=markers_raw, devices_bytes=devices_raw
        )

    def analyze_bytes(
        self,
        raw: bytes,
        filename: str,
        *,
        labels: list[str] | None = None,
        markers_bytes: bytes | None = None,
        devices_bytes: bytes | None = None,
    ) -> dict[str, Any]:
        if not raw:
            raise ValueError("Capture file is empty.")
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError("Capture file exceeds the 64 MB size limit.")
        safe_name = _safe_filename(filename)
        data, out_name = _maybe_gunzip(raw, safe_name)
        dest = self._tmpdir / _safe_filename(out_name)
        _write_private(dest, data)

        markers_path: Path | None = None
        if markers_bytes:
            markers_path = default_markers(dest)
            _write_private(markers_path, markers_bytes)
        elif default_markers(dest).exists():
            default_markers(dest).unlink()

        from ..devices import sidecar_path
        dev_dest = sidecar_path(dest)
        if devices_bytes:
            _write_private(dev_dest, devices_bytes)
        elif dev_dest.exists():
            dev_dest.unlink()

        return self._run_analysis(dest, safe_name, markers_path=markers_path, labels=labels)

    def _clean_message(self, message: str) -> str:
        """Drop the private temp directory from messages shown in the browser."""
        text = str(message)
        tmp = str(self._tmpdir)
        return text.replace(tmp + os.sep, "").replace(tmp, "")

    def _run_analysis(
        self,
        cap_path: Path,
        display_name: str,
        *,
        markers_path: Path | None,
        labels: list[str] | None,
        device: str | None = None,
    ) -> dict[str, Any]:
        from ..devices import AmbiguousDevice, list_devices, read_sidecar
        from ..pcap import read_transfers
        self._last_analysis = (cap_path, display_name, markers_path, labels)
        try:
            found = list_devices(read_transfers(cap_path), read_sidecar(cap_path))
        except Exception:
            found = []
        self.devices_found = [
            {
                "id": d.bus_addr,
                "label": (d.name or (d.vid_pid or f"USB device {d.bus_addr}")),
                "detail": d.label(),
                "packets": d.packets,
                "hub": d.is_hub or d.address == 0,
            }
            for d in found
        ]
        self.device_choice_needed = False
        proto: Protocol | None = None
        blind_data: dict[str, Any] | None = None
        try:
            if markers_path is not None or labels:
                proto = analyze(cap_path, markers=markers_path, device=device, labels=labels)
                summary = summarize_protocol(proto, display_name)
            else:
                blind_data = blind(str(cap_path), device)
                summary = summarize_blind(blind_data, display_name)
        except AmbiguousDevice:
            self.device_choice_needed = True
            with self._lock:
                self.mode = "results"
                self.recording = False
                self.capture_path = cap_path
                self.markers_path = markers_path
                self.filename = display_name
                self.protocol = None
                self.blind_data = None
                self.summary = None
                self.control = None
            snap = self.snapshot()
            snap["notice"] = "This recording has more than one USB device. Which device is yours?"
            from ..pcap import read_transfers
            capture_warnings: list[str] = []
            read_transfers(cap_path, warnings=capture_warnings)
            if capture_warnings:
                snap["notice"] = capture_warnings[0] + " " + snap["notice"]
            return snap
        except CaptureFormatError as exc:
            shown = _safe_filename(display_name)
            raise ValueError(f"Could not read {shown}: {exc.detail}") from None
        except ValueError as exc:
            if device is None:
                raise _generic_analysis_error(self, display_name, exc) from exc
            print(f"usb-rea ui: could not use device {device}: {self._clean_message(str(exc))}", file=sys.stderr)
            raise ValueError("That device could not be used for this recording. Pick one from the list.") from None
        except Exception as exc:
            # Parser and inference errors can contain internal details; show a generic message
            # and keep the details on the server console only.
            print(f"usb-rea ui: could not analyze {display_name}: {type(exc).__name__}: "
                  f"{self._clean_message(str(exc))}", file=sys.stderr)
            shown = _safe_filename(display_name)
            raise ValueError(
                f"Could not analyze {shown}. Make sure it is a valid USB capture (.pcap, .pcapng or .gz) "
                "and that the labels or markers file matches it."
            ) from exc

        with self._lock:
            self.mode = "results"
            self.recording = False
            self.capture_path = cap_path
            self.markers_path = markers_path
            self.filename = display_name
            self.protocol = proto
            self.blind_data = blind_data
            self.summary = summary
            self.device_type = summary.get("device_type", "generic")
            self.control = (
                ControlSession(
                    proto,
                    device_type=self.device_type,
                    device_name=summary.get("device_name"),
                )
                if proto is not None
                else None
            )
        return self.snapshot()

    def export_driver(self, backend: str = "pyusb") -> tuple[str, str]:
        if backend not in BACKENDS:
            raise ValueError(f"Unsupported backend {backend!r}. Use 'pyusb' or 'hidapi'.")
        with self._lock:
            proto = self.protocol
            fname = self.filename
        if proto is None:
            raise ValueError("Driver export requires labelled actions. Record live or supply labels.")
        stem = Path(fname or "device").stem.split(".")[0] or "device"
        return f"{stem}_driver.py", generate_driver(proto, backend=backend)

    def export_bundle(self, target_os: str = "linux", backend: str = "pyusb") -> tuple[str, bytes]:
        if target_os not in TARGET_OSES:
            raise ValueError(f"Unsupported target OS {target_os!r}. Use 'linux' or 'windows'.")
        if backend not in BACKENDS:
            raise ValueError(f"Unsupported backend {backend!r}. Use 'pyusb' or 'hidapi'.")
        with self._lock:
            proto = self.protocol
            fname = self.filename
            device_name = (self.summary or {}).get("device_name")
        if proto is None:
            raise ValueError("Driver export requires labelled actions. Record live or supply labels.")
        stem = Path(fname or "device").stem.split(".")[0] or "device"
        return build_bundle(
            proto,
            target_os=target_os,
            backend=backend,
            slug=stem,
            device_name=device_name if isinstance(device_name, str) else None,
        )

    def export_report(self) -> tuple[str, str]:
        with self._lock:
            proto = self.protocol
            blind_data = self.blind_data
            cap = self.capture_path
            fname = self.filename
        stem = Path(fname or "capture").stem.split(".")[0] or "capture"
        if proto is not None and cap is not None:
            return f"{stem}_report.md", render_report(proto, fname or cap.name, sha256(cap))
        if blind_data is not None:
            return f"{stem}_report.md", render_blind(blind_data, fname or "capture")
        raise ValueError("No analysis result available to export.")

    def export_dissector(self) -> tuple[str, str]:
        with self._lock:
            proto = self.protocol
            fname = self.filename
        if proto is None:
            raise ValueError("Dissector export requires labelled actions. Record live or supply labels.")
        stem = Path(fname or "usbrea").stem.split(".")[0] or "usbrea"
        safe_proto = "".join(ch for ch in stem.lower() if ch.isalnum() or ch == "_") or "usbrea"
        return f"{safe_proto}.lua", generate_dissector(proto, safe_proto)

    def export_udev(self) -> tuple[str, str]:
        with self._lock:
            ids = self._udev_ids()
            device_name = (self.summary or {}).get("device_name")
        if ids is None:
            raise ValueError("No USB VID:PID is available for this capture.")
        vid, pid = ids
        filename = udev_filename(vid, pid)
        return filename, generate_udev_rules(
            vid, pid,
            device_name=device_name if isinstance(device_name, str) else None,
            filename=filename,
        )

    def control_schema(self) -> dict[str, Any]:
        with self._lock:
            ctrl = self.control
        if ctrl is None:
            raise ValueError("Control panel requires labelled actions. Record live or supply labels.")
        return ctrl.snapshot()

    def control_send(self, command: str, value: Any, dry_run: bool | None = None) -> dict[str, Any]:
        with self._lock:
            ctrl = self.control
        if ctrl is None:
            raise ValueError("Control panel requires labelled actions. Record live or supply labels.")
        return ctrl.send(command, value, dry_run=dry_run)

    def control_set_dry_run(self, dry_run: bool) -> dict[str, Any]:
        with self._lock:
            ctrl = self.control
        if ctrl is None:
            raise ValueError("Control panel requires labelled actions. Record live or supply labels.")
        return ctrl.set_dry_run(dry_run)

    def export_control_app(self, backend: str = "pyusb") -> tuple[str, str]:
        if backend not in BACKENDS:
            raise ValueError(f"Unsupported backend {backend!r}. Use 'pyusb' or 'hidapi'.")
        with self._lock:
            proto = self.protocol
            fname = self.filename
            device_type = self.device_type
            device_name = (self.summary or {}).get("device_name")
        if proto is None:
            raise ValueError("Control app export requires labelled actions. Record live or supply labels.")
        stem = Path(fname or "device").stem.split(".")[0] or "device"
        return f"{stem}_control_panel.py", generate_control_app(
            proto, device_type=device_type, device_name=device_name, backend=backend
        )


def _load_index_html(token: str) -> bytes:
    html_file = resources.files("usb_rea.ui").joinpath("static/index.html")
    text = html_file.read_text(encoding="utf-8")
    return text.replace("__USB_REA_TOKEN__", token).encode("utf-8")


def _host_allowed(host_header: str | None, bind_host: str) -> bool:
    if not host_header:
        return False
    h = host_header.strip().lower()
    if h.startswith("["):
        host = h.split("]", 1)[0] + "]"
    else:
        host = h.split(":", 1)[0]
    allowed = set(_LOCAL_HOSTS)
    allowed.add(bind_host.lower())
    return host in allowed


def _origin_allowed(origin_header: str | None, bind_host: str) -> bool:
    if not origin_header:
        return True
    parsed = urllib.parse.urlparse(origin_header)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    allowed = {"127.0.0.1", "localhost", "::1", bind_host.lower()}
    return host in allowed


def _token_matches(sent: str, expected: str) -> bool:
    """Constant-time token comparison that tolerates non-ASCII header values."""
    try:
        return hmac.compare_digest(
            sent.encode("utf-8", "surrogateescape"),
            expected.encode("utf-8", "surrogateescape"),
        )
    except Exception:
        return False


def _make_handler(state: UIState, bind_host: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _security_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
            )

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self._security_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_download_bytes(self, filename: str, raw: bytes, content_type: str) -> None:
            safe = _safe_filename(filename)
            self.send_response(HTTPStatus.OK)
            self._security_headers()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Disposition", f'attachment; filename="{safe}"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_download(self, filename: str, text: str, content_type: str) -> None:
            self._send_download_bytes(filename, text.encode("utf-8"), content_type)

        def _check_host(self) -> bool:
            if not _host_allowed(self.headers.get("Host"), bind_host):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden host."})
                return False
            return True

        def _check_csrf(self) -> bool:
            if not _origin_allowed(self.headers.get("Origin"), bind_host):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden origin."})
                return False
            sent = self.headers.get(TOKEN_HEADER, "")
            if not sent or not _token_matches(sent, state.token):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing session token."})
                return False
            return True

        def _read_body(self) -> bytes | None:
            if self.headers.get("Transfer-Encoding") is not None:
                self.close_connection = True
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Transfer-Encoding is not supported."})
                return None
            raw_length = (self.headers.get("Content-Length") or "0").strip()
            if not raw_length.isdigit():
                self.close_connection = True
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length."})
                return None
            length = int(raw_length)
            if length > MAX_UPLOAD_BYTES + 1024 * 1024:
                self.close_connection = True
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Upload exceeds size limit."})
                return None
            return self.rfile.read(length) if length else b""

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_host():
                return
            path = urllib.parse.urlsplit(self.path).path
            try:
                if path in ("/", "/index.html"):
                    raw = _load_index_html(state.token)
                    self.send_response(HTTPStatus.OK)
                    self._security_headers()
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                elif path == "/api/state":
                    self._send_json(HTTPStatus.OK, state.snapshot())
                elif path == "/api/devices":
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    self._send_json(HTTPStatus.OK, catalog(
                        query.get("q", [""])[0],
                        query.get("category", [""])[0],
                    ))
                elif path == "/api/export/driver":
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    backend = query.get("backend", ["pyusb"])[0]
                    name, text = state.export_driver(backend=backend)
                    self._send_download(name, text, "text/x-python; charset=utf-8")
                elif path == "/api/export/bundle":
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    target_os = query.get("os", ["linux"])[0]
                    backend = query.get("backend", ["pyusb"])[0]
                    name, data = state.export_bundle(target_os=target_os, backend=backend)
                    self._send_download_bytes(name, data, "application/zip")
                elif path == "/api/export/report":
                    name, text = state.export_report()
                    self._send_download(name, text, "text/markdown; charset=utf-8")
                elif path == "/api/export/dissector":
                    name, text = state.export_dissector()
                    self._send_download(name, text, "text/plain; charset=utf-8")
                elif path == "/api/export/udev":
                    name, text = state.export_udev()
                    self._send_download(name, text, "text/plain; charset=utf-8")
                elif path == "/api/export/control-app":
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    backend = query.get("backend", ["pyusb"])[0]
                    name, text = state.export_control_app(backend=backend)
                    self._send_download(name, text, "text/x-python; charset=utf-8")
                elif path == "/api/control/schema":
                    self._send_json(HTTPStatus.OK, state.control_schema())
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": state._clean_message(str(exc))})
            except Exception:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Unexpected server error."})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_host() or not self._check_csrf():
                return
            path = urllib.parse.urlsplit(self.path).path
            body = self._read_body()
            if body is None:
                return
            try:
                if path == "/api/reset":
                    self._send_json(HTTPStatus.OK, state.reset())
                elif path == "/api/capture/start":
                    payload = json.loads(body.decode("utf-8")) if body else {}
                    bus = int(payload.get("bus", 0)) if isinstance(payload, dict) else 0
                    self._send_json(HTTPStatus.OK, state.start_capture(bus=bus))
                elif path == "/api/capture/label":
                    payload = json.loads(body.decode("utf-8")) if body else {}
                    label = payload.get("label", "") if isinstance(payload, dict) else ""
                    self._send_json(HTTPStatus.OK, state.add_label(str(label)))
                elif path == "/api/capture/stop":
                    self._send_json(HTTPStatus.OK, state.stop_capture())
                elif path == "/api/device":
                    payload = json.loads(body.decode("utf-8")) if body else {}
                    if not isinstance(payload, dict):
                        raise ValueError("Expected JSON.")
                    self._send_json(HTTPStatus.OK, state.choose_device(str(payload.get("device") or "")))
                elif path == "/api/analyze":
                    self._handle_analyze(body)
                elif path == "/api/control/send":
                    payload = json.loads(body.decode("utf-8")) if body else {}
                    if not isinstance(payload, dict) or not payload.get("command"):
                        raise ValueError("Expected JSON with 'command'.")
                    dry = payload.get("dry_run")
                    res = state.control_send(
                        str(payload["command"]),
                        payload.get("value"),
                        dry_run=None if dry is None else bool(dry),
                    )
                    self._send_json(HTTPStatus.OK, res)
                elif path == "/api/control/dry-run":
                    payload = json.loads(body.decode("utf-8")) if body else {}
                    dry = bool(payload.get("dry_run", True)) if isinstance(payload, dict) else True
                    self._send_json(HTTPStatus.OK, state.control_set_dry_run(dry))
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
            except (ValueError, RuntimeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": state._clean_message(str(exc))})
            except Exception:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Unexpected server error."})

        def _handle_analyze(self, body: bytes) -> None:
            ctype = self.headers.get("Content-Type", "")
            if ctype.startswith("multipart/form-data"):
                parts = _parse_multipart(ctype, body)
                if "pcap" not in parts:
                    raise ValueError("Missing 'pcap' file in upload.")
                raw, fname = parts["pcap"]
                labels_list: list[str] | None = None
                markers_bytes: bytes | None = None
                if "markers_file" in parts and parts["markers_file"][0]:
                    markers_bytes = parts["markers_file"][0]
                if "labels_file" in parts and parts["labels_file"][0]:
                    lraw, lfname = parts["labels_file"]
                    ltext = lraw.decode("utf-8", errors="replace").strip()
                    if (lfname or "").lower().endswith(".actions.json") or (
                        ltext.startswith("[") and '"ts"' in ltext
                    ):
                        markers_bytes = lraw
                    else:
                        labels_list = _parse_labels_text(ltext)
                elif "labels" in parts and parts["labels"][0]:
                    labels_list = _parse_labels_text(parts["labels"][0].decode("utf-8", errors="replace"))
                snap = state.analyze_bytes(
                    raw, fname or "capture.pcapng", labels=labels_list, markers_bytes=markers_bytes
                )
                self._send_json(HTTPStatus.OK, snap)
                return

            if ctype.startswith("application/json"):
                payload = json.loads(body.decode("utf-8")) if body else {}
                if not isinstance(payload, dict) or not payload.get("pcap_b64"):
                    raise ValueError("Expected JSON with 'pcap_b64'.")
                raw = base64.b64decode(payload["pcap_b64"], validate=True)
                fname = str(payload.get("filename") or "capture.pcapng")
                labels_list = None
                if isinstance(payload.get("labels"), list):
                    labels_list = [str(x).strip() for x in payload["labels"] if str(x).strip()]
                elif isinstance(payload.get("labels"), str) and payload["labels"].strip():
                    labels_list = _parse_labels_text(payload["labels"])
                markers_bytes = None
                if payload.get("markers_json"):
                    mval = payload["markers_json"]
                    markers_bytes = (
                        mval.encode("utf-8") if isinstance(mval, str) else json.dumps(mval).encode("utf-8")
                    )
                snap = state.analyze_bytes(raw, fname, labels=labels_list, markers_bytes=markers_bytes)
                self._send_json(HTTPStatus.OK, snap)
                return

            raise ValueError("Unsupported Content-Type. Send multipart/form-data or application/json.")

    return Handler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    pcap: str | Path | None = None,
    labels: str | Path | None = None,
    allow_remote: bool = False,
) -> tuple[ThreadingHTTPServer, UIState]:
    """Create a configured ThreadingHTTPServer and its UIState without starting the loop."""
    check_bind_host(host, allow_remote)
    state = UIState()
    state.start_update_check()
    if pcap:
        state.load_file(pcap, labels)
    httpd = ThreadingHTTPServer((host, port), _make_handler(state, host))
    return httpd, state


def _is_headless() -> bool:
    if os.name == "nt":
        return False
    if os.uname().sysname == "Darwin":
        return False
    return not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    open_browser: bool = True,
    pcap: str | Path | None = None,
    labels: str | Path | None = None,
    allow_remote: bool = False,
) -> int:
    """Start the local HTTP server until interrupted."""
    httpd, state = create_server(host=host, port=port, pcap=pcap, labels=labels, allow_remote=allow_remote)
    actual_port = httpd.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"usb-rea ui listening on {url} (Ctrl+C to stop)")
    if open_browser and not _is_headless():
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        state.cleanup()
    return 0
