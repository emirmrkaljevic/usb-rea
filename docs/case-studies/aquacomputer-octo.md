# Aquacomputer Octo (0c70:f011)

Packets were written from liquidctl's
[`aquacomputer.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/aquacomputer.py)
(`Aquacomputer`, Octo entry) driver (GPL-3.0-or-later). They are synthetic HID reports, not a
hardware capture.

## What the wire traffic looks like

- **Unsolicited 327-byte (`0x147`) HID interrupt IN status reports** every second on endpoint
  `0x81`, with big-endian `u16` readings:
  - temperature sensors 1-4 at `0x3d`, `0x3f`, `0x41`, `0x43` (`* 0.01 C`).
  - fan sensor groups at `0x7d`, `0x8a`, `0x97`, `0xa4`, `0xb1`, `0xbe`, `0xcb`, `0xd8`:
    voltage at `+0x02` (`* 0.01 V`), current at `+0x04` (`* 0.001 A`), power at `+0x06`
    (`* 0.01 W`), speed at `+0x08` (rpm).
- **Fixed fan speed:** a read-modify-write of the 1631-byte (`0x65f`) HID Feature report `0x03`.
  liquidctl reads it with `GET_REPORT`, sets the fan's mode byte to `0` (direct percent) and
  `duty * 100` as `u16be`, updates the trailing `CRC-16/USB`, and writes it back with
  `SET_REPORT`. The eight fan control blocks start at `0x5a`, `0xaf`, `0x104`, `0x159`,
  `0x1ae`, `0x203`, `0x258` and `0x2ad`, so the duties sit one byte later. The CRC covers
  bytes `1..1628`.

## What usb-rea recovered

- `fan1`..`fan8`, each a 1631-byte Feature `SET_REPORT`, with `duty * 100` as `u16be` at
  `0x5b`, `0xb0`, `0x105`, `0x15a`, `0x1af`, `0x204`, `0x259` and `0x2ae`, and
  `crc16_usb` in the last two bytes. Six of the eight fans were captured without duty 0 and only
  at multiples of 5, the case that needed the Quadro fix in `infer.py`.
- The 327-byte status report (1000 ms period) with all 36 labelled sensors named: four
  temperatures, and voltage, current, power and speed for each of the eight fans.
- A generated driver that writes byte-identical reports, CRC included, for duties that were never
  captured (15, 25, 45, 55, 60, 70, 80, 90), and decodes an unseen status report.

## Limits

- The generated driver writes the captured 1631-byte template with the requested duty and a
  recalculated CRC. The other fans keep the duties they had while that fan was changed in the
  capture.
- As on the Quadro, fan currents below 0.256 A leave the high byte of the current at `0x00`, and
  the currents here were kept above that.
- Disconnected temperature sensors report `0x7fff`; checking for that sentinel is left to callers.
- RGB control is not reverse engineered in liquidctl, so it is not part of this capture.

## Run it yourself

```bash
pytest tests/test_case_aquacomputer_octo.py
```
