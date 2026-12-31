"""Case study: Sony INZONE H5 (054c:0ebf), as described by HeadsetControl.

Reference: https://github.com/Sapd/HeadsetControl/blob/7821938/lib/devices/sony_inzone_h5.hpp
with SonyINZONEProtocol in lib/devices/protocols/sony_inzone_protocol.hpp (GPL-3.0). The
packets below are written from what those files describe, not copied from them:
* 64-byte HID reports with report id 0x02, zero padded; each report wraps a Sony vendor
  Bluetooth HCI frame (command opcode 0xFC00 on OUT, event code 0xFF on IN)
* Command layout: [0]=0x02, [1]=12+len(payload), [2]=0x01, [3..4]=0x00 0xfc, [5]=8+len(payload),
  [6..7]=0x96 0xc3, [8]=0x41 (PC->RX), [9]=event_id, [10]=event_type (0x01 GET, 0x02 SET),
  [11..12]=transaction_id (u16le, incremented per message), [13..]=payload,
  [13+len(payload)]=sum(buf[6..12+len(payload)]) & 0xff
* Event reply layout: [0]=0x02, [1]=12+len(payload), [2]=0x04, [3]=0xff, [4]=9+len(payload),
  [5]=0x00, [6..7]=0x96 0xc3, [8]=0x14 (RX->PC), [9]=event_id, [10]=event_type (0x10 RET,
  0x20 NTFY), [11..12]=echoed transaction_id, [13..]=payload,
  [13+len(payload)]=sum(buf[5..12+len(payload)]) & 0xff
* Sidetone (event_id 0x23, SET): payload [dev_level, 0xff], dev_level = map(level, 0..128, 0..50)
* Mic volume (event_id 0x24, SET): payload [0x00, dev_level, 0xff], dev_level = map(vol, 0..128, 0..50)
* Battery poll (event_id 0x04, GET): reply payload [charger (0/1), percent (0..100 or 0xff offline)]
* Chatmix poll (event_id 0x22, GET): reply payload [balance (0..90 in steps of 10, or 0xff offline)]
Not in the reference, and my assumption: interrupt OUT EP 0x02 and interrupt IN EP 0x82, and
charger byte is 0x00 while the headset is offline.
See docs/case-studies/sony-inzone-h5.md.
"""
import importlib.util
import json
import struct
import sys
from pathlib import Path
from unittest import mock

import pytest

from usb_rea.pipeline import analyze
from usb_rea.report import render
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

VID, PID = 0x054C, 0x0EBF
OUT, IN = 0x02, 0x82


def _map_0_128_to_50(v: int) -> int:
    return (v * 50) // 128


def sony_cmd(event_id: int, event_type: int, tid: int, payload: bytes = b"") -> bytes:
    buf = bytearray(64)
    plen = len(payload)
    buf[0] = 0x02
    buf[1] = 12 + plen
    buf[2] = 0x01
    buf[3] = 0x00
    buf[4] = 0xFC
    buf[5] = 8 + plen
    buf[6] = 0x96
    buf[7] = 0xC3
    buf[8] = 0x41
    buf[9] = event_id
    buf[10] = event_type
    buf[11] = tid & 0xFF
    buf[12] = (tid >> 8) & 0xFF
    for i, b in enumerate(payload):
        buf[13 + i] = b
    buf[13 + plen] = sum(buf[6:13 + plen]) & 0xFF
    return bytes(buf)


def sony_evt(event_id: int, event_type: int, tid: int, payload: bytes = b"") -> bytes:
    buf = bytearray(64)
    plen = len(payload)
    hid_len = 12 + plen
    buf[0] = 0x02
    buf[1] = hid_len
    buf[2] = 0x04
    buf[3] = 0xFF
    buf[4] = 9 + plen
    buf[5] = 0x00
    buf[6] = 0x96
    buf[7] = 0xC3
    buf[8] = 0x14
    buf[9] = event_id
    buf[10] = event_type
    buf[11] = tid & 0xFF
    buf[12] = (tid >> 8) & 0xFF
    for i, b in enumerate(payload):
        buf[13 + i] = b
    buf[hid_len + 1] = sum(buf[5:hid_len + 1]) & 0xFF
    return bytes(buf)


BAT_POLLS = [
    (100, 0), (85, 0), (60, 0), (40, 1), (20, 1), (5, 0),
    (0xFF, 0), (0xFF, 0), (75, 0), (50, 1), (30, 0), (90, 1),
]
CHATMIX_POLLS = [0, 10, 20, 30, 40, 50, 0xFF, 0xFF, 60, 70, 80, 90]

# Irregularly interleaved with the 1-second poll cycles so neither stream steps by a constant alone
CMDS_AT = {
    0: [("sidetone", 0, 0x23, bytes([_map_0_128_to_50(0), 0xFF]))],
    1: [
        ("sidetone", 16, 0x23, bytes([_map_0_128_to_50(16), 0xFF])),
        ("sidetone", 32, 0x23, bytes([_map_0_128_to_50(32), 0xFF])),
    ],
    3: [("sidetone", 64, 0x23, bytes([_map_0_128_to_50(64), 0xFF]))],
    5: [("sidetone", 96, 0x23, bytes([_map_0_128_to_50(96), 0xFF]))],
    6: [("sidetone", 128, 0x23, bytes([_map_0_128_to_50(128), 0xFF]))],
    8: [
        ("mic volume", 0, 0x24, bytes([0x00, _map_0_128_to_50(0), 0xFF])),
        ("mic volume", 16, 0x24, bytes([0x00, _map_0_128_to_50(16), 0xFF])),
    ],
    9: [("mic volume", 32, 0x24, bytes([0x00, _map_0_128_to_50(32), 0xFF]))],
    10: [("mic volume", 64, 0x24, bytes([0x00, _map_0_128_to_50(64), 0xFF]))],
    11: [
        ("mic volume", 96, 0x24, bytes([0x00, _map_0_128_to_50(96), 0xFF])),
        ("mic volume", 128, 0x24, bytes([0x00, _map_0_128_to_50(128), 0xFF])),
    ],
}


def capture(path: Path) -> Path:
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", VID, PID)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.5
    tid = 2
    marks = []
    for k in range(12):
        for j, (name, lv, eid, pl) in enumerate(CMDS_AT.get(k, [])):
            ct = t + 0.2 * j
            marks.append({"label": f"{name} {lv}", "start": ct, "end": ct + 0.15})
            w.out(ct + 0.05, OUT, sony_cmd(eid, 0x02, tid, pl), xtype=1)
            w.in_(ct + 0.07, IN, sony_evt(eid, 0x20, tid, pl))
            tid += 1

        pt = t + 0.6
        pct, chg = BAT_POLLS[k]
        w.out(pt, OUT, sony_cmd(0x04, 0x01, tid), xtype=1)
        w.in_(pt + 0.01, IN, sony_evt(0x04, 0x10, tid, bytes([chg, pct])))
        tid += 1

        bal = CHATMIX_POLLS[k]
        w.out(pt + 0.03, OUT, sony_cmd(0x22, 0x01, tid), xtype=1)
        w.in_(pt + 0.04, IN, sony_evt(0x22, 0x10, tid, bytes([bal])))
        tid += 1

        at = {"start": pt + 0.1, "end": pt + 0.1}
        if pct == 0xFF:
            marks.append({"label": "seen battery unavailable", **at})
        else:
            marks.append({"label": f"seen battery {pct}", **at})
            marks.append({"label": "seen charging on" if chg else "seen charging off", **at})
        if bal == 0xFF:
            marks.append({"label": "seen chatmix unavailable", **at})
        else:
            marks.append({"label": f"seen chatmix {bal}", **at})
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(sorted(marks, key=lambda m: m["start"])), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def proto(tmp_path_factory):
    return analyze(capture(tmp_path_factory.mktemp("inzone_h5") / "inzone_h5.pcap"))


def test_inzone_h5_commands(proto):
    assert (proto.vid, proto.pid) == (VID, PID)
    c = {x.name: x for x in proto.commands}
    assert sorted(c) == ["mic volume", "sidetone"]

    st = {f.offset: f for f in c["sidetone"].fields}
    assert st[11].kind == "counter" and st[11].step == 1
    assert st[13].kind == "value"
    assert st[15].kind == "checksum" and st[15].algo == "sum8" and st[15].covers == (6, 15)

    mv = {f.offset: f for f in c["mic volume"].fields}
    assert mv[11].kind == "counter" and mv[11].step == 1
    assert mv[14].kind == "value"
    assert mv[16].kind == "checksum" and mv[16].algo == "sum8" and mv[16].covers == (6, 16)


def test_inzone_h5_polls_and_readings(proto):
    assert len(proto.background) == 2
    assert all(o["matched"] for o in proto.observations)

    polls = {r.query_payload.split()[9]: r for r in proto.responses if r.source == "background"}
    assert set(polls) == {"04", "22"}

    bat = polls["04"]
    breq = {f.offset: f for f in bat.request.fields}
    assert breq[11].kind == "counter" and breq[11].step == 1
    assert breq[13].kind == "checksum" and breq[13].algo == "sum8" and breq[13].covers == (6, 13)
    bf = {f.offset: f for f in bat.fields}
    assert bf[11].kind == "echo" and bf[11].echo == 11
    assert bf[13].name == "charging" and bf[13].bit_width == 1
    assert bf[14].name == "battery" and bf[14].blank == (None, 100, "unavailable")
    assert bf[15].kind == "checksum" and bf[15].algo == "sum8" and bf[15].covers == (5, 15)

    cm = polls["22"]
    creq = {f.offset: f for f in cm.request.fields}
    assert creq[11].kind == "counter" and creq[11].step == 1
    assert creq[13].kind == "checksum" and creq[13].algo == "sum8" and creq[13].covers == (6, 13)
    cf = {f.offset: f for f in cm.fields}
    assert cf[11].kind == "echo" and cf[11].echo == 11
    assert cf[13].name == "chatmix" and cf[13].blank == (None, 90, "unavailable")
    assert cf[14].kind == "checksum" and cf[14].algo == "sum8" and cf[14].covers == (5, 14)


def test_inzone_h5_generated_driver(proto, tmp_path):
    (tmp_path / "driver.py").write_text(generate(proto), encoding="utf-8")
    fake_usb = mock.MagicMock()
    with mock.patch.dict(sys.modules, {"usb": fake_usb, "usb.core": fake_usb.core}):
        spec = importlib.util.spec_from_file_location("inzone_h5_driver", tmp_path / "driver.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

    sent = []
    replies = []

    class FakeDev:
        def __iter__(self):
            return iter([])

        def write(self, ep, data, timeout=1000):
            sent.append((ep, bytes(data)))
            return len(data)

        def read(self, ep, n, timeout=1000):
            return replies.pop(0)

    drv = mod.Device(FakeDev(), handshake=False)

    # Send commands and verify shared counter + sum8 checksum match HeadsetControl byte for byte
    drv.set_sidetone(64)
    assert sent[-1] == (OUT, sony_cmd(0x23, 0x02, 1, bytes([_map_0_128_to_50(64), 0xFF])))
    drv.set_mic_volume(96)
    assert sent[-1] == (OUT, sony_cmd(0x24, 0x02, 2, bytes([0x00, _map_0_128_to_50(96), 0xFF])))

    # Poll battery: online, charging, and offline (0xFF -> None)
    polls = sorted(
        (r for r in proto.responses if r.source == "background"),
        key=lambda r: int(r.query.split()[1]),
    )
    bat_idx = next(int(r.query.split()[1]) for r in polls if r.query_payload.split()[9] == "04")
    cm_idx = next(int(r.query.split()[1]) for r in polls if r.query_payload.split()[9] == "22")
    query_bat = getattr(drv, f"query_poll_{bat_idx}")
    query_cm = getattr(drv, f"query_poll_{cm_idx}")

    replies.append(sony_evt(0x04, 0x10, 3, bytes([1, 72])))
    out = query_bat()
    assert sent[-1] == (OUT, sony_cmd(0x04, 0x01, 3))
    assert out["ok"] and out["checksum_ok"] and out["battery"] == 72 and out["charging"] is True

    replies.append(sony_evt(0x04, 0x10, 4, bytes([0, 0xFF])))
    out = query_bat()
    assert out["ok"] and out["checksum_ok"] and out["battery"] is None

    # Poll chatmix: normal and offline (0xFF -> None)
    replies.append(sony_evt(0x22, 0x10, 5, bytes([40])))
    out = query_cm()
    assert sent[-1] == (OUT, sony_cmd(0x22, 0x01, 5))
    assert out["ok"] and out["checksum_ok"] and out["chatmix"] == 40

    replies.append(sony_evt(0x22, 0x10, 6, bytes([0xFF])))
    out = query_cm()
    assert out["ok"] and out["checksum_ok"] and out["chatmix"] is None

    md = render(proto)
    assert "sum8(bytes[6:15])" in md and "sum8(bytes[6:16])" in md
    assert "unavailable above 100" in md and "unavailable above 90" in md


def test_inzone_h5_lookup():
    from usb_rea import lookup
    a = lookup.lookup(VID, PID)
    assert a["status"] == "documented" and a["vendor"] == "Sony Corp."
    assert a["projects"][0]["project"] == "HeadsetControl"
    assert a["projects"][-1]["url"].endswith("case-studies/sony-inzone-h5.md")
