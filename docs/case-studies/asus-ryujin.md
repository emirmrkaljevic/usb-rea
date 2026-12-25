# ASUS ROG Ryujin II / III (0b05:1988, 1bcb, 1aa2, 1ade, 1ada)

Packets were written from liquidctl's
[`asus_ryujin.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/asus_ryujin.py)
(`AsusRyujin`) driver (GPL-3.0-or-later). They are synthetic 65-byte HID interrupt OUT/IN frames
(report id `0xec`), not a hardware capture. The capture models the Ryujin II 360 (`0b05:1988`),
which exposes both the cooler pump/embedded fan and the 4-fan external AIO controller; Ryujin III
variants (`1bcb`, `1aa2`, `1ade`, `1ada`) use the same report structure with shifted offsets and
`duty_channel = 1`.

## What the wire traffic looks like

- **Initialization handshake:** firmware query `ec 82 ...` -> 65-byte reply `ec 02 00 <ASCII version>...`.
- **Periodic status sweep (4 request/reply pairs):**
  - `ec 9a` -> `ec 1a 00 00 <pump_duty> <pump_fan_duty>` (direct 0-100%).
  - `ec 99` -> `ec 19 00 <temp_int> <temp_tenths> <pump_rpm u16le> <pump_fan_rpm u16le>`.
  - `ec a1` -> `ec 21 00 00 <duty_byte>` where `duty_byte = round(pct * 255 / 100)`.
  - `ec a0` -> `ec 20 00 <fan4 u16le> <fan1 u16le> <fan2 u16le> <fan3 u16le>` (fan 4 comes first).
- **Commands:**
  - `pump <duty>` and `pump_fan <duty>` perform a read-modify-write: they query `ec 9a` first to
    read the current duties, then write `ec 1a <duty_channel> <pump_duty> <pump_fan_duty>`.
  - `external_fans <duty>` writes `ec 21 00 00 <round(duty * 255 / 100)>`.

## What usb-rea recovered

- The `ec 82` -> `ec 02` firmware query handshake.
- All four periodic status polls (`ec 9a`, `ec 99`, `ec a1`, `ec a0`) and all ten sensor
  readings, including split-decimal `liquid_temp` (`byte 3 + byte 4 / 10`), `0..255` scaled
  `external_fan_duty`, and out-of-order `external_fan4_speed` at bytes 3-4 before fans 1-3.
- `pump` and `pump_fan` as 2-packet commands (`ec 9a` followed by `ec 1a`) with the duty byte
  at offset 3 and offset 4, and `external_fans` with `2.55 * duty` at offset 4.

## Fix that came out of it

- **Background polls reused inside read-modify-write commands (`actions.py`):** because `pump` and
  `pump_fan` send `ec 9a` right before `ec 1a`, those extra in-action copies disturbed `ec 9a`'s
  overall interval rhythm. That kept `ec 9a` out of the poll cycle and made every 4-poll burst
  (`ec 9a, ec 99, ec a1, ec a0`) look attached to an unrelated packet, dropping all four polls.
  `find_background()` now falls back to outside-action copies when a group's full rhythm fails,
  claiming only the outside-action copies as background while leaving the in-action `ec 9a` inside
  `pump` and `pump_fan`.

## Limits

- `pump` and `pump_fan` are recovered with the other channel's byte held at whatever value it had
  during that part of the capture; usb-rea does not yet synthesize a dynamic read-modify-write that
  copies byte 4 or 5 from the `ec 9a` reply into the `ec 1a` write.
