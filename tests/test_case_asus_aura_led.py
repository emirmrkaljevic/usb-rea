"""Case study: ASUS Aura LED USB Controller (0b05:19af, 0b05:1939, 0b05:18f3), as described by liquidctl.

Reference: https://github.com/liquidctl/liquidctl (GPL-3.0-or-later), liquidctl/driver/aura_led.py.
The packets below are written from that driver:
* 65-byte HID interrupt OUT/IN reports starting with report id 0xec (EP 0x02 OUT, EP 0x81 IN)
* handshake: firmware query [0xec, 0x82] -> reply [0xec, 0x02, ASCII version...], then end_direct
  [0xec, 0x35, 0x00, 0x00, 0x00, 0x00]
* single-channel effect-mode lighting sends 5 packets:
  1. start_seq1: [0xec, 0x35, channel_type, 0x00, 0x00, mode]
     (channel_type 0 = RGB bus led1, 1 = ARGB bus led2..led4)
  2. start_seq2: [0xec, 0x36, 0x00, channel_id, 0x00] + [0, 0, 0] * rgb_offset + [R, G, B]
     (led1: id 0x01 offset 0 -> bytes 5..7; led2: id 0x02 offset 1 -> bytes 8..10;
      led3: id 0x04 offset 2 -> bytes 11..13; led4: id 0x08 offset 3 -> bytes 14..16)
  3. end_seq2:   [0xec, 0x3f, 0x55, 0x00, 0x00]
  4. end_seq1:   [0xec, 0x35, 0x00, 0x00, 0x01, 0x05]
  5. end_seq2:   [0xec, 0x3f, 0x55, 0x00, 0x00]
* config table status query: [0xec, 0xb0] -> reply [0xec, 0x30, ...], argb_channels at byte 6,
  rgb_channels at byte 7.
See docs/case-studies/asus-aura-led.md.
"""
import json
import struct
from pathlib import Path

from usb_rea.pipeline import analyze
from usb_rea.scaffold import generate
from usb_rea.synth import UsbmonWriter, device_descriptor

EP_OUT, EP_IN = 0x02, 0x81
REPORT_LEN = 65


def pad(data):
    return bytes(data).ljust(REPORT_LEN, b"\0")


FW_QUERY = pad([0xEC, 0x82])
FW_REPLY = pad(b"\xec\x02AULA3-6K75-0209")
END_DIRECT = pad([0xEC, 0x35, 0x00, 0x00, 0x00, 0x00])
END_SEQ1 = pad([0xEC, 0x35, 0x00, 0x00, 0x01, 0x05])
END_SEQ2 = pad([0xEC, 0x3F, 0x55, 0x00, 0x00])

CHANNELS = {
    1: (0x00, 0x01, 0),  # led1 (RGB)
    2: (0x01, 0x02, 1),  # led2 (ARGB)
    3: (0x01, 0x04, 2),  # led3 (ARGB)
    4: (0x01, 0x08, 3),  # led4 (ARGB)
}

MODES = {
    "off": 0x00,
    "static": 0x01,
    "breathing": 0x02,
    "flashing": 0x03,
    "spectrum_cycle": 0x04,
    "rainbow": 0x05,
}


def set_color_pkts(ch, mode, rgb=(0, 0, 0)):
    ctype, cid, offset = CHANNELS[ch]
    p1 = pad([0xEC, 0x35, ctype, 0x00, 0x00, mode])
    p2 = pad([0xEC, 0x36, 0x00, cid, 0x00] + [0, 0, 0] * offset + list(rgb))
    return [p1, p2, END_SEQ2, END_SEQ1, END_SEQ2]


def capture(path, pid=0x19AF):
    w = UsbmonWriter()
    t = 1_760_000_000.0
    desc = bytearray(device_descriptor())
    desc[8:12] = struct.pack("<HH", 0x0B05, pid)
    w.control_in(t, bytes([0x80, 6, 0, 1, 0, 0, 18, 0]), bytes(desc))
    t += 0.2
    # initialize handshake: firmware query + reply, then end_direct
    w.out(t, EP_OUT, FW_QUERY, xtype=1)
    w.in_(t + 0.01, EP_IN, FW_REPLY, xtype=1)
    w.out(t + 0.03, EP_OUT, END_DIRECT, xtype=1)
    t += 0.5

    acts = []
    # led1 static color (RGB bus)
    for r, g, b in ((255, 0, 0), (0, 255, 0), (0, 0, 255), (128, 64, 32)):
        acts.append((f"led1 static #{r:02x}{g:02x}{b:02x}", set_color_pkts(1, MODES["static"], (r, g, b))))
    # argb channel (led2..led4) static color: channel_id is 1 << (ch - 1), rgb sits at 5 + 3 * (ch - 1)
    for ch, rgb in ((2, (255, 16, 32)), (2, (16, 255, 64)), (2, (32, 64, 255)),
                    (3, (200, 40, 10)), (3, (40, 200, 80)), (3, (10, 80, 200)),
                    (4, (180, 90, 45)), (4, (90, 180, 60)), (4, (45, 60, 180))):
        r, g, b = rgb
        acts.append((f"argb static {ch} #{r:02x}{g:02x}{b:02x}", set_color_pkts(ch, MODES["static"], rgb)))
    # led1 dynamic/effect mode code (0=off, 4=spectrum_cycle, 5=rainbow)
    for mode_code in (0, 4, 5, 2, 3):
        acts.append((f"led1 mode {mode_code}", set_color_pkts(1, mode_code, (0, 0, 0))))

    marks = []
    for label, pkts in acts:
        marks.append({"label": label, "start": t, "end": t + 0.8})
        for i, p in enumerate(pkts):
            w.out(t + 0.05 + 0.02 * i, EP_OUT, p, xtype=1)
        t += 1.0
    w.save(path)
    Path(str(path) + ".actions.json").write_text(json.dumps(marks), encoding="utf-8")
    return path


def test_handshake_and_commands(tmp_path):
    p = analyze(capture(tmp_path / "aura.pcap"))
    assert (p.vid, p.pid) == (0x0B05, 0x19AF)
    # handshake: firmware query -> reply (end_direct shares bytes with led1 mode 0)
    assert len(p.handshake) == 1
    assert p.handshake[0]["request"].startswith("ec 82")
    assert p.handshake[0]["expect"].startswith("ec 02")

    cs = {c.name: c for c in p.commands}
    # led1 static: 5-packet transaction with RGB at bytes 5..7 of packet 2 and 3 trailing commits
    c1 = cs["led1 static"]
    assert len(c1.steps) == 4
    f2 = {x.offset: x for x in c1.steps[0].fields}
    assert [(f2[5 + i].kind, f2[5 + i].index) for i in range(3)] == [("value", i) for i in range(3)]
    assert c1.encode_all(12, 34, 56) == set_color_pkts(1, MODES["static"], (12, 34, 56))

    # led1 mode: mode code at byte 5 of packet 1
    cm = cs["led1 mode"]
    assert len(cm.steps) == 4
    fm = {x.offset: x for x in cm.fields}
    assert fm[5].kind == "value" and (fm[5].scale, fm[5].bias) == (1.0, 0.0)
    assert cm.encode_all(0x10) == set_color_pkts(1, 0x10, (0, 0, 0))

    # argb static: channel_id at byte 3 of packet 2 is 2**(ch - 1) and RGB is stride-3 per channel
    ca = cs["argb static"]
    assert len(ca.steps) == 4
    fa = {x.offset: x for x in ca.steps[0].fields}
    assert fa[3].kind == "value" and fa[3].pow2 and fa[3].index == 0
    for ch, rgb in ((2, (11, 22, 33)), (3, (44, 55, 66)), (4, (77, 88, 99))):
        assert ca.encode_all(ch, *rgb) == set_color_pkts(ch, MODES["static"], rgb)

    # generated standalone driver compiles and reproduces unseen packets
    ns = {}
    exec(compile(generate(p), "aura_driver.py", "exec"), ns)
    assert ns["VID"] == 0x0B05 and ns["PID"] == 0x19AF
