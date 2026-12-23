# Asetek 690LC / EVGA CLC (2433:b200)

Packets were written from what liquidctl's
[`asetek.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/asetek.py)
(`Modern690Lc`) driver sends and receives over USBXpress vendor control transfers (`EP0`) and
bulk endpoints (`EP 0x02` OUT, `EP 0x82` IN, 32-byte replies). The same protocol covers EVGA CLC
120/240/280/360 and Corsair Hydro H80i/H100i/H110i/H115i coolers that share the Asetek 690LC
controller.

## What the wire traffic looks like

- **Connection handshake:** zero-length USBXpress vendor control OUT `ctrl_transfer(0x40, 0x02, 0x02, 0, b"")`
  (clear to send).
- **Transaction prefix:** every command and poll begins with a zero-length USBXpress vendor control
  OUT `ctrl_transfer(0x40, 0x02, 0x01, 0, b"")` (flush buffers), followed by one or two bulk OUT
  writes on `EP 0x02` and a 32-byte bulk IN reply on `EP 0x82`.
- **Status poll:** `[0x14, 0x00, 0x00, 0x00]` -> 32-byte reply with:
  - `fan_rpm`: `u16be` at bytes 0-1
  - `pump_rpm`: `u16be` at bytes 8-9
  - `liquid_temp`: whole degrees at byte 10 plus tenths at byte 14 (`byte 10 + byte 14 / 10`)
  - firmware version at bytes 23-26
- **Commands:**
  - Pump fixed speed (50..100%): `[0x13, 0x32 + round((duty - 50) / 50 * 16)]`
  - Fan fixed speed (flat 6-point profile): `[0x11, 0x00, 0, 59, 60, 60, 60, 60, duty, duty, 100, 100, 100, 100]`
  - LED fixed color (2 bulk writes): `0x10 <r> <g> <b> ...` followed by `[0x23, 0x00]`
  - LED rainbow speed (1..6, 2 bulk writes): `[0x23, speed]` followed by `0x10 ...`
  - LED blackout: `0x10 ...` with byte 13 cleared (`0x00`).

## What usb-rea recovered

Running the capture with `seen` markers and action labels (`pump_duty`, `fan_duty`, `led_color`,
`led_rainbow`, `led_blackout`) recovered:

- The USBXpress `clear_to_send` vendor control OUT handshake (`40 02 02 00 00 00 00 00`).
- The USBXpress `flush_buffers` vendor control OUT prefix (`40 02 01 00 00 00 00 00`) as packet 1
  of every command transaction.
- `pump_duty` linear mapping across 50..100%, `fan_duty` with the duplicated duty byte at offsets
  8 and 9 of the 14-byte profile packet, 3-packet `led_color` and `led_rainbow` transactions, and
  single-sample `led_blackout`.
- All three sensors from the 32-byte status reply: `fan_rpm` (`u16be`), `pump_rpm` (`u16be`), and
  `liquid_temp` as the non-adjacent split decimal `byte 10 + byte 14 / 10`.
- A generated `driver.py` that replays the USBXpress handshake, prefixes each command with
  `ctrl_transfer(0x40, 0x02, 0x01, 0, b"")`, encodes unseen fan/pump/RGB/rainbow values, and
  decodes unseen status replies.

## Two fixes that came out of it

1. **Non-adjacent split-decimal readings (`responses.py`, `infer.py`, `report.py`, `scaffold.py`):**
   `name_readings()` previously only paired adjacent bytes `(offset, offset + 1)` for
   whole-plus-tenths readings. On Asetek 690LC, whole degrees sit at byte 10 and tenths at byte 14.
   `Field` now carries `frac_offset` when the fractional byte is not adjacent, and `name_readings()`
   checks both adjacent and non-adjacent whole/fractional byte pairs (including when the whole byte
   stayed constant during a short capture), preferring adjacent pairs on a tie.
2. **Zero-length vendor control OUT transfers (`model.py`, `actions.py`, `handshake.py`, `infer.py`):**
   `usb-rea` previously ignored host->device transfers with empty payloads (`len(data) == 0`),
   dropping USBXpress `clear_to_send` and `flush_buffers` requests from handshakes and command
   transactions. Zero-length vendor control OUT requests (`(bmRequestType >> 5) & 3 == 2`) are now
   kept in handshakes and rescued by `_leaders()` when they directly precede every command packet,
   while standard/class enumeration requests and bulk keepalive chatter stay filtered out.

## Limits

- Arbitrary 6-point temperature/duty fan curves (`set_speed_profile`) and non-volatile persistence
  (`0x21`) were not exercised in this capture.

## Run it yourself

```bash
pytest tests/test_case_asetek_690lc.py
```
