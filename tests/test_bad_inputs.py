"""Broken or unusual inputs get a short error (or just work) instead of a traceback."""
import gzip
import json
import random

import pytest

from usb_rea.actions import load_markers
from usb_rea.cli import main
from usb_rea.pcap import read_transfers
from usb_rea.synth import make_capture


@pytest.fixture
def fan(tmp_path):
    cap, marks = make_capture(tmp_path / "lamp.pcap")
    return cap, marks


def test_gzipped_capture_reads_like_the_plain_one(fan, tmp_path):
    cap, _ = fan
    gz = tmp_path / "lamp.pcap.gz"
    gz.write_bytes(gzip.compress(cap.read_bytes()))
    assert [t.data for t in read_transfers(gz)] == [t.data for t in read_transfers(cap)]


def test_damaged_gzip_is_a_clean_error(tmp_path, capsys):
    bad = tmp_path / "cut.pcap.gz"
    bad.write_bytes(gzip.compress(b"\x0a\x0d\x0d\x0a" + random.Random(1).randbytes(4000))[:300])
    assert main(["transfers", str(bad)]) == 2
    assert "damaged gzip" in capsys.readouterr().err


@pytest.mark.parametrize("content, words", [
    ({"label": "fan 50", "start": 1}, "JSON list"),
    (["fan 50"], "marker 1 is not an object"),
    ([{"label": "fan 50", "start": "soon"}], "start must be a number"),
    ([{"label": 5, "start": 1}], "text label"),
    ([{"label": "fan 50", "start": 1, "end": "later"}], "end must be a number"),
])
def test_bad_markers_say_what_is_wrong(tmp_path, content, words):
    m = tmp_path / "m.json"
    m.write_text(json.dumps(content), encoding="utf-8")
    with pytest.raises(ValueError, match=words):
        load_markers(m)


def test_deeply_nested_markers_do_not_crash_the_cli(fan, tmp_path, capsys):
    cap, _ = fan
    m = tmp_path / "deep.json"
    m.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
    assert main(["infer", str(cap), "-m", str(m)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("usb-rea: ") and "Traceback" not in err


def test_missing_capture_is_one_line(tmp_path, capsys):
    assert main(["infer", str(tmp_path / "nope.pcapng"), "-l", "a;b"]) == 2
    err = capsys.readouterr().err.strip()
    assert err.startswith("usb-rea: ") and "\n" not in err


def test_valid_markers_still_work(fan, capsys):
    cap, marks = fan
    assert main(["infer", str(cap), "-m", str(marks)]) == 0
    assert json.loads(capsys.readouterr().out)["commands"]
