# Redragon M693-RGB (25a7:fa7b wired, 25a7:fa7c receiver)

Packets were written from
[`PROTOCOL.md`](https://github.com/rajchauhan28/redragon-mouse-linux/blob/master/PROTOCOL.md) of
[redragon-mouse-linux](https://github.com/rajchauhan28/redragon-mouse-linux) (MIT) and the write
helpers in `m693/device.py` and `m693/profile.py`. They are synthetic frames in the documented
format, sent as HID feature reports.

## What the wire traffic looks like

Configuration uses 17-byte feature report `0x08`:

`08 <command> 00 <addr hi> <addr lo> <len> <data, up to 10 bytes> ... <checksum>`

- The address is big-endian.
- The checksum makes the whole frame sum to `0x55`: `(0x55 - sum(bytes 0..15)) & 0xff`.
- `0x07` is WriteEEPROM. Writes take effect immediately; there is no commit packet.

Configuration memory:

| Address | Content |
|---|---|
| `0x00` | polling rate divisor: 1 = 1000 Hz, 2 = 500, 4 = 250, 8 = 125 |
| `0x02` | DPI stage count |
| `0x04` | active DPI stage, 0-based |
| `0x0c` | DPI table, 8 x (x register, y register, multiplier, crc) |
| `0x60` | button map, 16 x (type, p1, p2, crc) |
| `0xa0` | main RGB, (mode, R, G, B, speed, brightness, crc) |

Scalars are stored as `(value, 0x55 - value)`, records as three bytes plus a checksum that makes
the group sum to `0x55`. The DPI table is written in four packets (10, 10, 10 and 2 bytes) and
followed by the stage count.

## What usb-rea recovered

- `polling rate <hz>`: the divisor at byte 6 and its stored complement at byte 7, both as lookups.
- `active stage <n>`: byte 6 holds stage - 1; the generated packets match for stages 1, 3 and 5.
- `dpi <stage> <dpi>`: one command with 5 packets, writing `0x0c`, `0x16`, `0x20`, `0x2a` and the
  stage count at `0x02`. The sensor register bytes are left unexplained, because they come from a
  lookup table.
- `lighting #<rrggbb> <mode>`: mode at byte 6, R, G, B at bytes 7-9, and the group checksum at
  byte 12 as `sub55_sum8(bytes[6:12])`; generated packets for unseen colors and modes match in full.
- `button <slot> <type> <p1>`: the slot moves the address byte 4 (`4 * slot + 92`), type and p1
  are at bytes 6 and 7, the group checksum at byte 9 is `sub55_sum8(bytes[6:9])`, and the frame
  checksum at byte 16 is `sub55_sum8(bytes[0:16])`.
- The writes get the note `register-block write (M693-RGB layout): big-endian address at bytes
  3-4 = ..., length at byte 5 = ..., payload at bytes 6-...`.

## Limits

- The DPI table's sensor register bytes come from a sensor lookup table and stay unexplained,
  though each 4-byte stage record's `sub55_sum8` checksum is recognised.
- The button remap `p2` byte stays unexplained where it depends on the action.

## Run it yourself

```bash
pytest tests/test_case_redragon_m693.py
```
