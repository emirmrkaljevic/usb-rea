import json
import os
import signal
import subprocess
import sys

import pytest

from usb_rea import capture

REAL_KILL = os.kill


@pytest.fixture(autouse=True)
def private_runtime(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))
    kills = []
    monkeypatch.setattr(capture.os, "kill", lambda pid, sig: kills.append(pid))
    return kills


def write_state(workdir, **state):
    capture._state_file(str(workdir)).write_text(json.dumps(state))


def test_pidfile_in_workdir_is_ignored(tmp_path, private_runtime):
    (tmp_path / ".usb-rea-capture.pid").write_text("-1")
    assert capture.stop(str(tmp_path)) is False
    assert private_runtime == []


@pytest.mark.parametrize("pid", [0, -1, -4242, "12", True])
def test_non_positive_or_odd_pid_is_never_signalled(tmp_path, private_runtime, pid):
    write_state(tmp_path, pid=pid, tool="dumpcap", start_time=None)
    assert capture.stop(str(tmp_path)) is True
    assert private_runtime == []
    assert not capture._state_file(str(tmp_path)).exists()


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="needs /proc")
def test_pid_of_another_program_is_not_signalled(tmp_path, private_runtime):
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        write_state(tmp_path, pid=other.pid, tool="dumpcap", start_time=capture._start_time(other.pid))
        capture.stop(str(tmp_path))
        assert private_runtime == []
    finally:
        REAL_KILL(other.pid, signal.SIGKILL)
        other.wait()


def test_unknown_tool_name_is_not_signalled(tmp_path, private_runtime):
    write_state(tmp_path, pid=os.getpid(), tool="bash", start_time=None)
    capture.stop(str(tmp_path))
    assert private_runtime == []


def test_symlinked_state_file_is_not_followed(tmp_path, private_runtime):
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"pid": os.getpid(), "tool": "dumpcap"}))
    capture._state_file(str(tmp_path)).symlink_to(target)
    capture.stop(str(tmp_path))
    assert private_runtime == []
    assert target.exists()


def test_start_then_stop_signals_own_child(tmp_path, private_runtime, monkeypatch):
    monkeypatch.setattr(capture, "capture_command", lambda out, bus=0: [sys.executable, "-c", "import time; time.sleep(30)"])
    pid = capture.start("x.pcapng", workdir=str(tmp_path))
    proc = capture._running[str(capture._state_file(str(tmp_path)))]
    assert not (tmp_path / ".usb-rea-capture.pid").exists()
    mode = capture._state_file(str(tmp_path)).stat().st_mode & 0o777
    assert mode == 0o600
    try:
        assert capture.stop(str(tmp_path)) is True
        assert private_runtime == [pid]
        assert capture._running == {}
    finally:
        REAL_KILL(proc.pid, signal.SIGKILL)
        proc.wait()


def test_stop_without_capture(tmp_path):
    assert capture.stop(str(tmp_path)) is False
