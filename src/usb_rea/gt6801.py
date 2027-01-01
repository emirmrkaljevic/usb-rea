"""Isolated SANE GT6801 compatibility for scanners whose scan sequence needs it.

Reference: SANE sane-backends, backend/gt68xx_gt6801.c, gt68xx_generic.c,
gt68xx_low.c and gt68xx_devices.c.
"""
from __future__ import annotations

import difflib

_CMD = bytes.fromhex("40011020403f")

FIRMWARE_SOURCE = '''
import os

# ---- GT6801 compatibility quirk -------------------------------------------
# The firmware upload was not present in this capture. This uses the GT6801
# download procedure documented by SANE (backend/gt68xx_gt6801.c):
# 64-byte vendor writes to memory (wValue 0x2009), a status read after each
# block (wValue 0x200a), followed by the boot command 69 01 c0 1c.
FIRMWARE_FILE = None  # defaults to firmware.bin next to this script


def upload_firmware(dev, path=FIRMWARE_FILE, chunk=64):
    """Download firmware to a GT6801 scanner and start it."""
    if not path:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'firmware.bin')
    if not os.path.isfile(path):
        raise RuntimeError(f'Firmware file not found: {path!r}. Put firmware.bin next to this script or pass --firmware.')
    with open(path, 'rb') as fh:
        data = fh.read()
    if not data or len(data) > 65536:
        raise RuntimeError('Invalid GT6801 firmware size.')
    for addr in range(0, len(data), 64):
        block = data[addr:addr + 64]
        block = block + bytes(64 - len(block))
        dev.ctrl_transfer(0x40, 0x01, 0x2009, addr, block)
        check = bytes(dev.ctrl_transfer(0xc0, 0x01, 0x200a, 0x3f00, 64))
        if len(check) < 2 or (check[0] != 0 and check[1] != 0x40):
            raise RuntimeError(f'The scanner rejected firmware at offset 0x{addr:04x}.')
    boot = bytes([0x69, 0x01, 0xc0, 0x1c]) + bytes(60)
    dev.ctrl_transfer(0x40, 0x01, 0x2010, 0x3f40, boot)
    dev.ctrl_transfer(0xc0, 0x01, 0x2011, 0x3f00, 64)

'''

REPLAY_SOURCE = r'''
    def _gt6801_scan(self, value, timeout=5000):
        # GT6801 compatibility: calibration can contain several short scans before
        # the final image. Replay every recorded start, read and stop in order.
        timelines = DATA_STREAM["gt6801_timelines"]
        nearest = min(timelines, key=lambda k: (abs(k - float(value)), k))
        timeline = timelines[nearest]
        spec = globals()[DATA_STREAM["gt6801_spec"]]
        steps = [{k: v for k, v in spec.items() if k != "then"}, *spec.get("then", [])]
        ep = DATA_STREAM["endpoint"]
        setup = None
        image = bytearray()
        width = height = 0
        channels = 1
        last_read = max(i for i, event in enumerate(timeline) if event[0] == "read")

        def command(payload):
            self.dev.ctrl_transfer(0x40, 0x01, 0x2010, 0x3f40, payload)
            return bytes(self.dev.ctrl_transfer(0xc0, 0x01, 0x2011, 0x3f00, 64, 2000))

        self.sent = []
        for i, event in enumerate(timeline):
            kind = event[0]
            if kind == "step":
                step = steps[event[1]]
                if step.get("skip_zero") and value == 0:
                    continue
                if step.get("wait"):
                    time.sleep(step["wait"])
                self.seq += 1
                payload = encode(step, (value,), self.seq, self.sent, self.session)
                self.sent.append(payload)
                command(payload)
            elif kind == "cmd":
                payload = bytes.fromhex(event[1])
                command(payload)
            elif kind == "poll":
                payload = bytes.fromhex(event[1])
                for attempt in range(3000):
                    reply = command(payload)
                    if reply and reply[0] == 0:
                        break
                    time.sleep(0.01)
                else:
                    raise RuntimeError("The scanner did not become ready. Check that it is connected and try again.")
            elif kind == "read":
                total = (int.from_bytes(setup[16:18], "little") * int.from_bytes(setup[18:20], "little")
                         if setup is not None else 0)
                if total <= 0:
                    total = event[1]
                data = bytearray()
                while len(data) < total:
                    want = min(16384, total - len(data))
                    # SANE reads whole 64-byte USB packets.
                    request = (want + 63) & ~63
                    part = bytes(self.dev.read(ep, request, max(timeout, 15000)))
                    if not part:
                        break
                    data.extend(part[:total - len(data)])
                if len(data) < total:
                    try:
                        command(bytes([0x42, 0x01]) + bytes(62))
                    except usb.core.USBError:
                        pass
                    raise RuntimeError(f"The scanner sent incomplete image data ({len(data)} of {total} bytes).")
                if i == last_read:
                    image = data
                    if setup is not None:
                        bpl = int.from_bytes(setup[16:18], "little")
                        lines = int.from_bytes(setup[18:20], "little")
                        mode = setup[10]
                        height = lines
                        width = bpl
                        depth8 = not (mode & 0x30)
                        if depth8 and mode & 0x04:
                            channels = 3
                            if event[2] == "line":
                                width = bpl
                                height = lines // 3
                                out = bytearray()
                                for y in range(height):
                                    base = y * 3 * bpl
                                    r = image[base:base + bpl]
                                    g = image[base + bpl:base + 2 * bpl]
                                    b = image[base + 2 * bpl:base + 3 * bpl]
                                    line = bytearray(3 * bpl)
                                    line[0::3] = r
                                    line[1::3] = g
                                    line[2::3] = b
                                    out.extend(line)
                                image = out
                            else:
                                width = bpl // 3
                                out = bytearray()
                                for y in range(height):
                                    out.extend(image[y * bpl:y * bpl + width * 3])
                                image = out
                            if len(event) > 3 and event[3] == "BGR":
                                red = image[0::3]
                                image[0::3] = image[2::3]
                                image[2::3] = red
                        elif not depth8:
                            width = height = 0
                continue
            if kind in ("step", "cmd") and payload[:2] == bytes([0x20, 0x01]) and len(payload) >= 24:
                setup = payload
        return bytes(image), width, height, channels

'''


# Layout and color order from SANE gt68xx_devices.c for each model: (line or pixel mode, color order).
GT6801_IMAGE_FORMATS = {
    "055f:0218": ("pixel", "RGB"),
    "055f:0219": ("pixel", "RGB"),
    "055f:021c": ("line", "BGR"),
    "055f:021b": ("line", "BGR"),
    "055f:021d": ("line", "BGR"),
    "055f:021e": ("pixel", "RGB"),
    "055f:021f": ("line", "BGR"),
    "05d8:4002": ("line", "BGR"),
    "055f:0210": ("line", "RGB"),
    "055f:021a": ("pixel", "RGB"),
    "043d:002d": ("pixel", "RGB"),
    "07b3:0400": ("line", "BGR"),
    "07b3:0401": ("line", "BGR"),
    "07b3:0402": ("pixel", "BGR"),
    "07b3:0403": ("pixel", "BGR"),
    "07b3:040b": ("line", "RGB"),
    "07b3:040e": ("line", "RGB"),
    "07b3:0412": ("line", "BGR"),
    "07b3:046e": ("line", "RGB"),
    "07b3:0413": ("line", "RGB"),
    "07b3:0422": ("line", "RGB"),
    "07b3:045f": ("line", "BGR"),
    "0458:2011": ("line", "BGR"),
    "0458:2014": ("pixel", "BGR"),
    "0458:2017": ("line", "BGR"),
    "0458:201a": ("line", "RGB"),
    "0458:201b": ("line", "RGB"),
    "0458:201d": ("line", "RGB"),
    "0458:201f": ("line", "RGB"),
    "0458:2021": ("line", "BGR"),
    "04a7:0444": ("line", "RGB"),
    "0458:201e": ("line", "RGB"),
}

def build_timelines(proto, original, acts, background) -> dict | None:
    """Recover GT6801 multi-pass scans, including start/stop commands filtered as background."""
    from .sane_firmware import uses_gt6801
    if not uses_gt6801(proto):
        return None
    ds = proto.data_stream
    cmd = next(c for c in proto.commands if c.name == ds["command"])
    steps = [cmd, *cmd.steps]
    bg_ids = {x for b in background for x in b.get("ids", ())}
    ep = ds["endpoint"]

    def cmd_bytes(op):
        return bytes([op, 1]) + bytes(62)

    start, ready, stop = cmd_bytes(0x43), cmd_bytes(0x35), cmd_bytes(0x42)
    result = {}
    needed = False
    ordered = sorted(original, key=lambda t: (t.ts, t.frame))
    for a in acts:
        if a.value is None:
            continue
        window = [t for t in ordered if a.start <= t.ts <= a.end]
        outs = [
            t for t in window
            if t.is_out and t.xfer_type == 2 and t.setup is not None
            and bytes(t.setup[:6]) == _CMD and len(t.data) == 64
        ]
        if not any(t.data == start for t in outs):
            continue

        mapping: dict[int, int] = {}
        for idx, st in enumerate(steps):
            for label, _hx, frame in st.samples:
                if label == a.label:
                    mapping.setdefault(frame, idx)

        retained = {id(t) for t in a.transfers}
        candidates = [t for t in outs if id(t) not in bg_ids and id(t) in retained]
        expected = []
        for st in steps:
            sample = next((hx for label, hx, _ in st.samples if label == a.label), None)
            try:
                expected.append(bytes.fromhex(sample.replace(" ", "")) if sample else st.encode(a.value))
            except Exception:
                expected.append(st.template())

        # Positional alignment is exact when every inferred step is present.
        if len(candidates) == len(steps):
            mapping = {t.frame: i for i, t in enumerate(candidates)}
        else:
            matcher = difflib.SequenceMatcher(
                None, [t.data for t in candidates], expected, autojunk=False
            )
            for block in matcher.get_matching_blocks():
                for j in range(block.size):
                    mapping.setdefault(candidates[block.a + j].frame, block.b + j)

        timeline = []
        setup = None
        image_format = GT6801_IMAGE_FORMATS.get(
            f"{proto.vid:04x}:{proto.pid:04x}" if proto.vid is not None and proto.pid is not None else "",
            ("pixel", "RGB"),
        )
        reads = 0
        for t in window:
            if t.is_out and t.xfer_type == 2 and t.setup is not None and bytes(t.setup[:6]) == _CMD and len(t.data) == 64:
                # Never copy a firmware upload or its boot command into generated source.
                if t.data[:2] == bytes([0x69, 0x01]):
                    continue
                if t.data[:2] == bytes([0x20, 0x01]):
                    setup = t.data
                if t.data == ready:
                    if not timeline or timeline[-1][0] != "poll":
                        timeline.append(["poll", t.data.hex()])
                elif t.frame in mapping:
                    timeline.append(["step", mapping[t.frame]])
                else:
                    timeline.append(["cmd", t.data.hex()])
                if id(t) in bg_ids and t.data in (start, stop):
                    needed = True
            elif t.is_in and t.xfer_type == 3 and t.endpoint == ep and t.data:
                if timeline and timeline[-1][0] == "read":
                    timeline[-1][1] += len(t.data)
                else:
                    known_format = (
                        proto.vid is not None and f"{proto.vid:04x}:{proto.pid or 0:04x}" in GT6801_IMAGE_FORMATS
                    )
                    layout = image_format[0] if known_format else (
                        "line" if setup is not None and setup[11] == 0x60 else "pixel"
                    )
                    timeline.append(["read", len(t.data), layout, image_format[1]])
                    reads += 1

        if reads > 1:
            needed = True
        if reads:
            # Prefer a single recording per value.
            result.setdefault(float(a.value), {
                "timeline": [tuple(e) for e in timeline],
                "setup": setup,
            })

    if not needed or not result:
        return None

    # Image layout and color order were recorded with each read event.
    return {value: info["timeline"] for value, info in result.items()}
