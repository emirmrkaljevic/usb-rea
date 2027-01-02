"""Plain-language summary at the beginning of a report."""
import json
from pathlib import Path

from usb_rea.infer import Protocol
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.synth import UsbmonWriter, make_capture


def summary(text):
    assert "## Summary" in text
    return text.split("## Summary", 1)[1].split("Frame numbers", 1)[0]


def capture(tmp_path, commands, extra=()):
    w = UsbmonWriter(bus=1, dev=4)
    marks = []
    for i, (label, data) in enumerate(commands):
        ts = 1_700_000_000.0 + i * 5
        w.out(ts, 1, data)
        marks.append({"label": label, "start": ts - 0.1, "end": ts + 1})
    for j, label in enumerate(extra):
        ts = 1_700_000_000.0 + (len(commands) + j) * 5
        marks.append({"label": label, "start": ts - 0.1, "end": ts + 1})
    path = tmp_path / "capture.pcap"
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return analyze(path)


def test_summary_explains_fan_settings_before_technical_details(tmp_path):
    cap, _ = make_capture(tmp_path / "fan.pcap", device="fan")
    text = render(analyze(cap))
    top = summary(text)
    assert "**fan**" in top
    assert "**color**" in top
    assert "The driver can change this setting." in top
    assert "Export driver" in top
    assert "EP 0x" not in top
    assert "## Firmware" not in top


def test_summary_warns_about_missing_action_and_few_values(tmp_path):
    p = capture(tmp_path, [
        ("brightness 10", bytes([0xA1, 10, 0])),
        ("brightness 20", bytes([0xA1, 20, 0])),
    ], extra=["brightness 30"])
    p.capture_warning = "The recording ended early."
    text = render(p)
    top = summary(text)
    assert "Nothing sent to the device was recorded for: brightness 30." in top
    assert "Record at least three different values" in top
    assert text.index("Warning: The recording ended early.") < text.index("## Summary")


def test_summary_limits_long_lists_and_escapes_labels(tmp_path):
    commands = []
    for i in range(8):
        for j, v in enumerate((10, 20, 30)):
            commands.append((f"setting{chr(97+i)} {v}", bytes([0x40 + i, 0xA0 + i, v, i])))
    p = capture(tmp_path, commands)
    p.commands[0].name = "<script>|*bad*"
    p.unmatched = ["<img src=x>"]
    top = summary(render(p))
    assert "more actions are described below." in top
    bs = chr(92)
    assert bs + "<script" + bs + ">" in top
    assert bs + "<img src=x" + bs + ">" in top
    assert sum(line.startswith("- **") for line in top.splitlines()) == 6


def test_empty_report_says_what_to_do():
    top = summary(render(Protocol(None, None, [])))
    assert "No actions to control the device were found." in top
    assert "Give each action a label" in top
    assert "Export driver" not in top
