"""Non-blocking, offline-safe update check against PyPI (stdlib only)."""
from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import __version__

PYPI_URL = "https://pypi.org/pypi/usb-rea/json"
UPDATE_COMMAND = "pip install -U usb-rea"
CACHE_TTL = 24 * 60 * 60  # 24 hours
DEFAULT_TIMEOUT = 1.5
_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def parse_version(value: Any) -> tuple[int, int, int] | None:
    """Parse a strict MAJOR.MINOR.PATCH version string, or return None."""
    if not isinstance(value, str):
        return None
    m = _VERSION_RE.match(value.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def is_newer(latest: str, current: str) -> bool:
    """Return True if latest is a strictly newer valid semver than current."""
    lv = parse_version(latest)
    cv = parse_version(current)
    return lv is not None and cv is not None and lv > cv


def is_disabled(env: dict[str, str] | None = None) -> bool:
    """Return True when update checks are disabled via environment."""
    e = os.environ if env is None else env
    opt_out = (e.get("USB_REA_NO_UPDATE_CHECK") or "").strip().lower()
    if opt_out in ("1", "true", "yes", "on"):
        return True
    ci = (e.get("CI") or "").strip().lower()
    if ci in ("1", "true", "yes"):
        return True
    if e.get("PYTEST_CURRENT_TEST"):
        return True
    return False


def cache_path(env: dict[str, str] | None = None) -> Path:
    e = os.environ if env is None else env
    xdg = (e.get("XDG_CACHE_HOME") or "").strip()
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "usb-rea" / "update-check.json"


def _cache_dir_safe(directory: Path) -> bool:
    """True if the cache directory is a real directory owned by this user (not a symlink)."""
    try:
        st = os.lstat(directory)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return False
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        return False
    return True


def read_cache(
    path: Path | None = None,
    *,
    ttl: float = CACHE_TTL,
    now: float | None = None,
) -> str | None:
    """Return cached latest version if present, valid, and within TTL; else None."""
    try:
        p = path or cache_path()
        if p.parent.exists() or p.parent.is_symlink():
            if not _cache_dir_safe(p.parent):
                return None
        if not p.is_file() or p.is_symlink():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        checked_at = float(data.get("checked_at", 0))
        latest = data.get("latest")
        ts = time.time() if now is None else now
        if ts - checked_at < 0 or ts - checked_at >= ttl:
            return None
        if parse_version(latest) is None:
            return None
        return str(latest).strip()
    except Exception:
        return None


def write_cache(
    latest: str,
    path: Path | None = None,
    *,
    now: float | None = None,
) -> None:
    """Best-effort write of the cached PyPI version. Never raises."""
    try:
        if parse_version(latest) is None:
            return
        p = path or cache_path()
        if p.parent.is_symlink():
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        if not _cache_dir_safe(p.parent):
            return
        if p.is_symlink():
            return
        payload = {
            "checked_at": time.time() if now is None else now,
            "latest": latest.strip(),
        }
        fd, tmp = tempfile.mkstemp(prefix=".update-check-", dir=p.parent)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(payload))
            os.replace(tmp, p)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except Exception:
        return


def fetch_latest(timeout: float = DEFAULT_TIMEOUT, url: str = PYPI_URL) -> str | None:
    """Fetch the latest usb-rea version from PyPI with a short timeout. Never raises."""
    try:
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": f"usb-rea/{__version__}"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(256 * 1024)
        data = json.loads(raw.decode("utf-8", errors="replace"))
        version = data.get("info", {}).get("version") if isinstance(data, dict) else None
        if parse_version(version) is None:
            return None
        return str(version).strip()
    except Exception:
        return None


def check_update(
    *,
    current: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    cache_file: Path | None = None,
    ttl: float = CACHE_TTL,
    force: bool = False,
    fetcher: Callable[[float], str | None] | None = None,
    now: float | None = None,
) -> dict[str, str] | None:
    """Check if a newer usb-rea version is available on PyPI.

    Returns {"latest": ..., "current": ..., "command": ...} or None.
    Never raises and never writes to stdout.
    """
    try:
        if not force and is_disabled():
            return None
        cur = (current or __version__).strip()
        if parse_version(cur) is None:
            return None
        p = cache_file or cache_path()
        latest = read_cache(p, ttl=ttl, now=now)
        if latest is None:
            fn = fetcher or (lambda t: fetch_latest(timeout=t))
            latest = fn(timeout)
            if latest and parse_version(latest) is not None:
                write_cache(latest, p, now=now)
        if latest and is_newer(latest, cur):
            return {
                "latest": latest,
                "current": cur,
                "command": UPDATE_COMMAND,
            }
        return None
    except Exception:
        return None


def check_update_nonblocking(
    *,
    timeout: float = DEFAULT_TIMEOUT,
    **kwargs: Any,
) -> dict[str, str] | None:
    """Run check_update in a daemon thread bounded strictly by timeout seconds."""
    try:
        if not kwargs.get("force") and is_disabled():
            return None
        result: list[dict[str, str] | None] = [None]

        def _run() -> None:
            result[0] = check_update(timeout=timeout, **kwargs)

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        t.join(timeout=timeout)
        return result[0]
    except Exception:
        return None


def format_cli_notice(info: dict[str, str]) -> str:
    return (
        f"usb-rea {info['latest']} is available (you have {info['current']}). "
        f"Update with: {info['command']}"
    )
