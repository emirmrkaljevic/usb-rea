"""Labels and file names with quotes, line breaks or markup stay text in generated output."""
import ast
import json

from usb_rea.dissector import generate as dissector
from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate as driver
from usb_rea.synth import make_capture

QUOTE = chr(34)
TRIPLE = QUOTE * 3


def _labelled(tmp_path, edit):
    cap, markers = make_capture(tmp_path / "lamp.pcap")
    marks = json.loads(markers.read_text(encoding="utf-8"))
    for m in marks:
        m["label"] = edit(m["label"])
    markers.write_text(json.dumps(marks), encoding="utf-8")
    return analyze(cap), cap


def _odd(label):
    # a label with quotes and line breaks, as a hand-edited markers file could contain
    if label.startswith("power"):
        return "power " + TRIPLE + "\nsecond line\n" + TRIPLE + " end"
    return label


def test_driver_docstrings_keep_labels_as_text(tmp_path):
    proto, _ = _labelled(tmp_path, _odd)
    src = driver(proto)
    ast.parse(src)  # the generated driver is still valid Python
    assert "\nsecond line" not in src
    assert TRIPLE + "second" not in src
    compile(src, "driver.py", "exec")


def test_dissector_comments_stay_on_one_line(tmp_path):
    proto, _ = _labelled(tmp_path, lambda l: "power\nsecond line" if l.startswith("power") else l)
    lua = dissector(proto)
    for line in lua.splitlines():
        assert not line.startswith("second line"), line


def test_report_escapes_label_markup(tmp_path):
    proto, cap = _labelled(tmp_path, lambda l: "power <b>bold</b> [x](y)" if l.startswith("power") else l)
    md = render(proto, str(cap), "")
    rows = [l for l in md.splitlines() if l.startswith("| power")]
    assert rows
    for row in rows:
        assert "<b>bold</b>" not in row
        assert "[x](y)" not in row
