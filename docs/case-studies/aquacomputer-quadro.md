# Aquacomputer Quadro (0c70:f00d)

Packets were written from liquidctl's
[`aquacomputer.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/aquacomputer.py)
(`Aquacomputer`, Quadro entry) driver (GPL-3.0-or-later). They are synthetic HID reports, not a
hardware capture.

## What the wire traffic looks like

- **Unsolicited 220-byte (`0xdc`) HID interrupt IN status reports** every second on endpoint
  `0x81`, with big-endian `u16` readings:
  - temperature sensors 1-4 at `0x34`, `0x36`, `0x38`, `0x3a` (`* 0.01 C`).
  - flow sensor at `0x6e` (dL/h).
  - fan sensor groups at `0x70`, `0x7d`, `0x8a`, `0x97`: voltage at `+0x02` (`* 0.01 V`),
    current at `+0x04` (`* 0.001 A`), power at `+0x06` (`* 0.01 W`), speed at `+0x08` (rpm).
- **Fixed fan speed:** a read-modify-write of the 961-byte (`0x3c1`) HID Feature report `0x03`.
  liquidctl reads it with `GET_REPORT`, sets the fan's mode byte to `0` (direct percent) and
  `duty * 100` as `u16be`, updates the trailing `CRC-16/USB`, and writes it back with
  `SET_REPORT`. The fan control blocks start at `0x36`, `0x8b`, `0xe0` and `0x135`, so the duty
  sits at `0x37`, `0x8c`, `0xe1` and `0x136`. The CRC covers bytes `1..958`.

## What usb-rea recovered

- `fan1`..`fan4`, each a 961-byte Feature `SET_REPORT`, with `duty * 100` as `u16be` at the
  offsets above and `crc16_usb` in the last two bytes. `fan2`, `fan3` and `fan4` were captured
  without duty 0 and only at multiples of 5.
- The 220-byte status report (1000 ms period) with all 21 labelled sensors named: four
  temperatures, the flow sensor, and voltage, current, power and speed for each of the four fans.
- A generated driver that writes byte-identical reports, CRC included, for duties that were never
  captured (15, 45, 55, 80), and decodes an unseen status report.

## Fix that came out of it

- **A byte of a 16-bit value taken for a bitfield (`infer.py`):** for duties 10, 30, 60 and 90,
  `duty * 100` is `0x03e8`..`0x2328`, so the high byte `0x03`..`0x23` always has bits 0 and 1
  set. Bitfields are tried before 16-bit values, so that high byte became a 4-bit field beside
  constant bits and the low byte a separate value, and the generated `fan2`..`fan4` were wrong.
  A one-byte bitfield candidate that is one half of a 16-bit number following the value exactly
  is now left for the 16-bit pass.
- **Both byte orders fitting exactly:** for duties that are multiples of 5 (except 0), the
  byte-swapped `duty * 100` is exactly `65535 - 614 * duty`. With the bitfield out of the way,
  the 16-bit pass took little-endian first. When both orders fit exactly, it now picks the order
  whose high byte moves less.

## Limits

- As on the D5 Next, the generated driver writes the captured 961-byte template with the requested
  duty and a recalculated CRC. The other fans keep the duties they had while that fan was changed
  in the capture.
- Fan currents below 0.256 A leave the high byte of the current at `0x00`. With the currents in
  this capture above that, all four were named; with smaller currents they were left unnamed
  because several bytes fit them.
- Disconnected temperature sensors report `0x7fff`; checking for that sentinel is left to callers.
- RGB control is not reverse engineered in liquidctl, so it is not part of this capture.

## Run it yourself

```bash
pytest tests/test_case_aquacomputer_quadro.py
```
