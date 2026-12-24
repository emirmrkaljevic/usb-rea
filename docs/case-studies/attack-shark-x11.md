# Attack Shark X11 (1d57:fa55 wired, 1d57:fa60 receiver)

Packets were written from
[`docs/PROTOCOL.md`](https://github.com/MiguelSanzBr/attackshark-x11-linux/blob/main/docs/PROTOCOL.md)
of [attackshark-x11-linux](https://github.com/MiguelSanzBr/attackshark-x11-linux) (MIT), including
the factory DPI block listed in its web tests. They are synthetic frames in the documented format,
sent as HID feature reports, each followed by the receiver acknowledgement `03 55 50 00` as an
interrupt IN report. [ATKsoft](https://github.com/grivia0/ATKsoft) and
[OpenMouse HUB](https://github.com/N1xUser/attack-shark-ajazz-mouse-hub) also support the X11.

## What the wire traffic looks like

Configuration uses feature reports on the usage page `0x0b` collection. A write is
`<id> <total length> 01 <payload...>`; multi-byte blocks carry a 16-bit big-endian checksum, the
sum of bytes 3..k-1. There is no commit command: each write is applied immediately.

- **Report `0x04`, 56 bytes, DPI:** byte 5 stage-enable mask, bytes 6 and 7 high-range mask,
  bytes 8-15 stage codes, bytes 16-23 stage flags, byte 24 active stage (1-based), bytes 25-48
  eight RGB stage colours, byte 49 `02`, checksum at bytes 50-51.
- **Report `0x05`, 15 bytes, lighting:** byte 3 mode << 4, byte 5 low nibble brightness,
  bytes 6-8 RGB, checksum at bytes 11-12.
- **Report `0x06`, 9 bytes, polling rate:** `06 09 01 <rate> <~rate> 00 00 00 00`, with
  125 Hz = `08`, 250 = `04`, 500 = `02`, 1000 = `01`.
- **Report `0x08`, 59 bytes, buttons:** 18 entries of 3 bytes from byte 3, checksum at bytes
  57-58.

## What usb-rea recovered

- `polling rate <hz>`: the rate code at byte 3 and its complement at byte 4, both as lookups, and
  packets that match for every rate.
- `active stage <n>`: byte 24 as the stage number, and bytes 50-51 as a `u16be` `sum16` checksum
  over bytes 3-49.
- `lighting #<rrggbb>`: R, G, B at bytes 6-8 and the checksum at bytes 11-12; generated packets
  match for colours that were not captured.
- `lighting brightness <n>`: brightness in the low nibble of byte 5, checksum at bytes 11-12.
- `stage <n> color r g b` is grouped as one command and its checksum is found, but the colour
  bytes of the chosen stage stay unexplained.
- `button <slot> <code>` is grouped as one command with the checksum found, but the entry bytes
  stay partly unexplained.

## Fixes that came out of it

- **Complement bytes taken for checksums (`infer.py`):** byte 3 of the polling report is the
  complement of byte 4, and with the remaining bytes zero it also equals `inv_sum8` over the
  bytes after it, so the rate itself was reported as a checksum. A byte that is the bitwise
  complement of another varying byte is no longer taken for a checksum.
- **16-bit checksum with a constant high byte (`infer.py`):** for active stages 1-6 the high
  checksum byte stays `0x0f`, so the pair was not considered and the low byte was fitted as a
  value. A big-endian `sum16` whose nonzero high byte is constant is now recognized.

## Limits

- Stage sensor codes come from a table in the vendor app; the test keeps the factory codes and
  changes only the active stage and the stage colours.
- Per-stage colours and button entries selected by a stage or slot number are not decoded yet.
- The acknowledgement `03 55 50 00` is not linked to the writes.

## Run it yourself

```bash
pytest tests/test_case_attack_shark_x11.py
```
