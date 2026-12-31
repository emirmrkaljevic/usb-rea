import json
import os
import signal
import subprocess
import sys

import pytest

from usb_rea import capture

REAL_KILL = os.kill


def _force_kill(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        _force_kill(proc)
    else:
        REAL_KILL(proc.pid, signal.SIGKILL)


@pytest.fixture(autouse=True)
def private_runtime(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))
    kills = []
    monkeypatch.setattr(capture.os, "kill", lambda pid, sig: kills.append((pid, sig)))
    return kills


def write_state(workdir, **state):
    capture._state_file(str(workdir)).write_text(json.dumps(state), encoding="utf-8")


def test_pidfile_in_workdir_is_ignored(tmp_path, private_runtime):
    (tmp_path / ".usb-rea-capture.pid").write_text("-1", encoding="utf-8")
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
        _force_kill(other)
        other.wait()


def test_unknown_tool_name_is_not_signalled(tmp_path, private_runtime):
    write_state(tmp_path, pid=os.getpid(), tool="bash", start_time=None)
    capture.stop(str(tmp_path))
    assert private_runtime == []


def test_symlinked_state_file_is_not_followed(tmp_path, private_runtime):
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"pid": os.getpid(), "tool": "dumpcap"}), encoding="utf-8")
    link = capture._state_file(str(tmp_path))
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable on this platform: {exc}")
    capture.stop(str(tmp_path))
    assert private_runtime == []
    assert target.exists()


def test_start_then_stop_signals_own_child(tmp_path, private_runtime, monkeypatch):
    monkeypatch.setattr(capture, "capture_command", lambda out, bus=0: [sys.executable, "-c", "import time; time.sleep(30)"])
    monkeypatch.setattr(capture, "linux_preflight", lambda: None)
    monkeypatch.setattr(capture.sys, "platform", "linux")
    pid = capture.start("x.pcapng", workdir=str(tmp_path))
    proc = capture._running[str(capture._state_file(str(tmp_path)))]
    assert not (tmp_path / ".usb-rea-capture.pid").exists()
    if os.name != "nt":
        mode = capture._state_file(str(tmp_path)).stat().st_mode & 0o777
        assert mode == 0o600
    try:
        assert capture.stop(str(tmp_path)) is True
        if not sys.platform.startswith("win"):
            assert [p for p, _ in private_runtime] == [pid]
        assert capture._running == {}
    finally:
        proc.kill()
        proc.wait()


def test_stop_without_capture(tmp_path):
    assert capture.stop(str(tmp_path)) is False


# --- Windows capture tests (mocked on all platforms) -------------------------

def test_windows_capture_command_missing_usbpcap_raises(monkeypatch):
    monkeypatch.setattr(capture.sys, "platform", "win32")
    monkeypatch.setattr(capture, "find_usbpcap_exe", lambda: None)
    with pytest.raises(RuntimeError, match="USBPcapCMD.exe not found"):
        capture.capture_command("out.pcapng", bus=2)


def test_windows_capture_command_uses_found_exe_and_hub(monkeypatch):
    monkeypatch.setattr(capture.sys, "platform", "win32")
    monkeypatch.setattr(capture, "find_usbpcap_exe", lambda: r"C:\Program Files\USBPcap\USBPcapCMD.exe")
    cmd = capture.capture_command("out.pcapng", bus=3)
    assert cmd == [r"C:\Program Files\USBPcap\USBPcapCMD.exe", "-d", r"\\.\USBPcap3", "-o", "out.pcapng", "-A"]
    cmd_default = capture.capture_command("out.pcapng", bus=0)
    assert cmd_default[2] == r"\\.\USBPcap1"


def test_windows_find_usbpcap_exe_checks_program_files(tmp_path, monkeypatch):
    pf = tmp_path / "Program Files"
    exe = pf / "USBPcap" / "USBPcapCMD.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setattr(capture.shutil, "which", lambda _name: None)
    monkeypatch.setenv("ProgramFiles", str(pf))
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    assert capture.find_usbpcap_exe() == str(exe)


def test_list_usbpcap_hubs_parses_extcap_output(monkeypatch):
    monkeypatch.setattr(capture.sys, "platform", "win32")
    monkeypatch.setattr(capture, "find_usbpcap_exe", lambda: "USBPcapCMD.exe")

    class FakeProc:
        stdout = (
            "interface {value=\\\\.\\USBPcap2}{display=USBPcap2}\n"
            "interface {value=\\\\.\\USBPcap1}{display=USBPcap1}\n"
            "interface {value=\\\\.\\USBPcap2}{display=USBPcap2}\n"
        )
        stderr = ""

    monkeypatch.setattr(capture.subprocess, "run", lambda *a, **kw: FakeProc())
    assert capture.list_usbpcap_hubs() == [r"\\.\USBPcap1", r"\\.\USBPcap2"]


def test_list_usbpcap_hubs_empty_on_linux(monkeypatch):
    monkeypatch.setattr(capture.sys, "platform", "linux")
    assert capture.list_usbpcap_hubs() == []


def test_windows_start_sets_process_group_and_clean_stop(tmp_path, private_runtime, monkeypatch):
    monkeypatch.setattr(capture.sys, "platform", "win32")
    monkeypatch.setattr(capture, "find_usbpcap_exe", lambda: "USBPcapCMD.exe")
    monkeypatch.setattr(capture, "windows_preflight", lambda bus=0: [1])
    monkeypatch.setattr(capture.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200, raising=False)
    monkeypatch.setattr(capture.signal, "CTRL_BREAK_EVENT", 1, raising=False)

    popen_calls = []

    class FakePopen:
        def __init__(self, cmd, **kwargs):
            popen_calls.append((cmd, kwargs))
            self.pid = 42424
            self.signals = []
            self.terminated = False
            self._alive = True

        def poll(self):
            return None if self._alive else 0

        def send_signal(self, sig):
            self.signals.append(sig)
            self._alive = False

        def terminate(self):
            self.terminated = True
            self._alive = False

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(capture.subprocess, "Popen", FakePopen)
    pid = capture.start("cap.pcapng", workdir=str(tmp_path))
    assert pid == 42424
    assert len(popen_calls) == 1
    assert popen_calls[0][1].get("creationflags") == 0x00000200

    proc = capture._running[str(capture._state_file(str(tmp_path)))]
    assert capture.stop(str(tmp_path)) is True
    assert proc.signals == [1]
    assert private_runtime == []  # never calls os.kill(..., SIGINT) on Windows

# --- Windows executable lookup must not search the current directory ---------

def _touch_exe(directory):
    directory.mkdir(parents=True, exist_ok=True)
    exe = directory / "USBPcapCMD.exe"
    exe.write_bytes(b"")
    return exe


def _no_default_install(monkeypatch, tmp_path):
    # Point the standard install folders at empty directories.
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "no-pf"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "no-pf-x86"))
    real = capture._existing_absolute_file
    monkeypatch.setattr(capture, "_existing_absolute_file",
                        lambda p: None if "Program Files" in str(p) else real(p))


def test_windows_lookup_ignores_exe_in_current_directory(tmp_path, monkeypatch):
    cwd_exe = _touch_exe(tmp_path / "download")
    monkeypatch.chdir(cwd_exe.parent)
    _no_default_install(monkeypatch, tmp_path)
    for path_value in ("", ".", "relative/bin", os.pathsep.join(["", ".", cwd_exe.parent.name])):
        monkeypatch.setenv("PATH", path_value)
        assert capture.find_usbpcap_exe() is None


def test_windows_lookup_prefers_program_files_over_path(tmp_path, monkeypatch):
    pf_exe = _touch_exe(tmp_path / "Program Files" / "USBPcap")
    other = _touch_exe(tmp_path / "elsewhere")
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "Program Files"))
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.setenv("PATH", str(other.parent))
    assert capture.find_usbpcap_exe() == str(pf_exe)


def test_windows_lookup_uses_absolute_path_entries_only(tmp_path, monkeypatch):
    real = _touch_exe(tmp_path / "tools")
    _no_default_install(monkeypatch, tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "rel", str(real.parent)]))
    found = capture.find_usbpcap_exe()
    assert found == str(real)
    assert capture.Path(found).is_absolute()


def test_windows_lookup_does_not_call_shutil_which(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("shutil.which must not be used for USBPcapCMD.exe")
    monkeypatch.setattr(capture.shutil, "which", boom)
    capture.find_usbpcap_exe()


# --- Windows capture stop checks the process identity ------------------------

def _windows_stop_setup(monkeypatch, info):
    monkeypatch.setattr(capture.sys, "platform", "win32")
    monkeypatch.setattr(capture.signal, "CTRL_BREAK_EVENT", 1, raising=False)
    monkeypatch.setattr(capture, "_windows_process_info", lambda pid: info)


def test_windows_stop_signals_matching_usbpcap(tmp_path, private_runtime, monkeypatch):
    _windows_stop_setup(monkeypatch, ("usbpcapcmd.exe", "12345"))
    write_state(tmp_path, pid=4242, tool="usbpcapcmd.exe", start_time="12345")
    assert capture.stop(str(tmp_path)) is True
    assert private_runtime == [(4242, 1)]


@pytest.mark.parametrize("info,start", [
    (("notepad.exe", "12345"), "12345"),   # PID reused by another program
    (("usbpcapcmd.exe", "99999"), "12345"),  # same name, different start time
    (("usbpcapcmd.exe", "12345"), None),    # no stored start time
])
def test_windows_stop_refuses_when_pid_is_not_the_capture(tmp_path, private_runtime, monkeypatch, info, start):
    _windows_stop_setup(monkeypatch, info)
    write_state(tmp_path, pid=4242, tool="usbpcapcmd.exe", start_time=start)
    with pytest.raises(ValueError, match="refusing to stop the capture"):
        capture.stop(str(tmp_path))
    assert private_runtime == []


def test_windows_stop_of_exited_process_is_quiet(tmp_path, private_runtime, monkeypatch):
    _windows_stop_setup(monkeypatch, None)
    write_state(tmp_path, pid=4242, tool="usbpcapcmd.exe", start_time="12345")
    assert capture.stop(str(tmp_path)) is True
    assert private_runtime == []
