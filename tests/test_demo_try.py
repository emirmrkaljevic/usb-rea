"""usb-rea demo --try: the generated fan driver drives a simulated fan that follows the real protocol."""
import pytest

from usb_rea.cli import main
from usb_rea.simfan import SimFan
from usb_rea.synth import encode_fan


def test_demo_try_drives_the_simulated_fan(tmp_path, capsys):
    assert main(["demo", "--device", "fan", "-o", str(tmp_path / "fan"), "--try"]) == 0
    out = capsys.readouterr().out
    assert "query_poll_1()  -> rpm 2400" in out
    assert "fan state: fan 2400 rpm (target 2400), mode turbo, color #ff4000" in out


def test_simulated_fan_rejects_bad_packets():
    fan = SimFan(seed=1)
    with pytest.raises(IOError, match="no session"):
        fan.write(1, encode_fan("fan", [1200], 1))
    bad = bytearray(encode_fan("fan", [1200], 1))
    bad[-1] ^= 1
    with pytest.raises(IOError, match="bad CRC16"):
        fan.write(1, bytes(bad))


def test_try_needs_the_fan():
    with pytest.raises(SystemExit):
        main(["demo", "--device", "lamp", "--try"])
