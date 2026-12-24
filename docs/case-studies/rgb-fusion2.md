# Gigabyte RGB Fusion 2.0 (048d:5702, 048d:8297)

Packets were written from what liquidctl's
[`rgb_fusion2.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/rgb_fusion2.py)
driver sends and receives with 64-byte HID Feature reports (report ID `0xCC`) on control endpoint 0:
`SET_REPORT` `21 09 cc 03 00 00 40 00` and `GET_REPORT` `a1 01 cc 03 00 00 40 00`. The driver covers
the ITE 5702 controller (Gigabyte Z490 Vision D) and the ITE 8297 controller (Gigabyte X570 Aorus
Elite).

## What the wire traffic looks like

- **Initialization:** `SET_REPORT` `cc 60`, then `GET_REPORT 0xCC`, whose 64-byte reply starts with
  `cc 01`, carries the firmware version at bytes 4-7 and the controller name as ASCII from byte 12.
- **Fixed color** (2 reports): `cc <0x20 + ch - 1> <1 << (ch - 1)> ... 01 5a 00 <b> <g> <r> ...` for
  LED channel `ch` (1-8), then the apply report `cc 28 ff`. Byte 11 is the mode (`0x01` fixed),
  byte 12 the brightness (`0x5a`, 90), and the color is stored blue, green, red at bytes 14-16.
- **Pulse** (2 reports): the same layout with mode `0x02`, the six speed bytes at 22-27 (`b0 04 b0
  04 f4 01` for normal speed) and `0x01` at byte 31, then `cc 28 ff`.
- **Reset** (9 reports): `cc 20 00`, `cc 21 00`, ... `cc 27 00`, one per LED channel, then `cc 28 ff`.

## What usb-rea recovered

Running the capture with action labels (`led <ch> color <r> <g> <b>`, `reset`, `pulse <ch>`)
recovered:

- The initialization handshake: the `cc 60` feature write and the `GET_REPORT` reply.
- `led color` as a 2-report transaction: channel as `0x20 + ch - 1` at byte 1 and as the bit mask
  `1 << (ch - 1)` at byte 2, the BGR color at bytes 14-16, and the `cc 28 ff` apply report second.
- `reset` as the full 9-report transaction, all eight channel clears in order plus `cc 28 ff`.
- `pulse` as a 2-report transaction with the channel at bytes 1-2 and the mode bytes of pulse.
- A generated `driver.py` that replays the handshake, sends unseen channels and colors (channels 4
  and 8 were never captured) followed by the apply report, and sends all nine reset reports.

## Fix that came out of it

**A repeated run of channel writes taken for a counter poll (`actions.py`):** the eight reset
reports differ only in byte 1, which goes `0x20`, `0x21`, ... `0x27`, so the counter-poll detector
read them as one background poll with a sequence number. It also pulled the unrelated `cc 60`
initialization write into that group. The reset action then had no packets left, and the apply
report `cc 28 ff`, which follows every lighting change, was dropped as traffic common to all
actions. With the reset reports gone, its predecessor in a reset was missing, so it was no longer
recognized as an apply trailer. A counter-candidate group is now kept as command traffic when two
or more actions of one name each hold the same run of two or more values of the varying byte: a
poll's counter keeps counting up from one action to the next, while a fixed command run repeats.

## Limits

- The `sync` channel (the same settings written to all eight channels before one apply report),
  flash, double-flash and color-cycle modes, and the other speeds were not exercised.
- Pulse was labelled with the channel only, so its color bytes are lookup tables of the captured
  colors, not a formula.

## Run it yourself

```bash
pytest tests/test_case_rgb_fusion2.py
```
