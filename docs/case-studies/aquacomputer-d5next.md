# Case study: Aquacomputer D5 Next (0c70:f00e)

A ground-truth check against liquidctl's
[`aquacomputer.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/aquacomputer.py)
(GPL-3.0-or-later). I do not own the pump: I wrote a synthetic usbmon capture from what that file
describes, ran `usb-rea` on it and compared the generated driver against liquidctl.

## The protocol

The Aquacomputer D5 Next (`0c70:f00e`) uses two HID channels:

* **Unsolicited 158-byte (`0x9E`) HID interrupt IN status reports** sent every second on endpoint
  `0x81` with no query:
  * `+12V` rail at `0x37` and `+5V` rail at `0x39` (`u16be * 0.01 V`).
  * Liquid temperature at `0x57` (`u16be * 0.01 C`).
  * Fan RPM at `0x67` (`u16be`) and pump sensors at `0x6C`: voltage at `0x6E` (`* 0.01 V`),
    current at `0x70` (`* 0.001 A`), power at `0x72` (`* 0.01 W`), RPM at `0x74` (`u16be`).
* **809-byte (`0x329`) HID Feature `SET_REPORT` `0x03`** (`wValue=0x0303`) for fixed pump and
  fan speed:
  * Pump direct-percent mode at `0x96` (`0x00`) and `duty * 100` (`u16be`) at `0x97..0x98`.
  * Fan direct-percent mode at `0x41` (`0x00`) and `duty * 100` (`u16be`) at `0x42..0x43`.
  * Trailing `CRC-16/USB` (`u16be` at bytes `807..808`) covering bytes `1..807` (everything after
    the leading report ID byte).

The capture (`tests/test_case_aquacomputer_d5next.py`) records ten unsolicited 158-byte status
reports at 1.0 s intervals (with `seen` observations on the first six reports), five pump-duty
changes (`0..100%`) and four fan-duty changes (`0..100%`).

## What usb-rea recovered

* **Pump** (809-byte Feature `SET_REPORT 0x03`): bytes `0x97..0x98` inferred as `u16be`
  `round(duty * 100)`, bytes `807..808` inferred as `crc16_usb` (`u16be`) covering bytes `1..807`.
* **Fan** (809-byte Feature `SET_REPORT 0x03`): bytes `0x42..0x43` inferred as `u16be`
  `round(duty * 100)`, bytes `807..808` inferred as `crc16_usb` (`u16be`) covering bytes `1..807`.
* **Status report 1** (158-byte interrupt IN, 1000 ms period): all 48 observations matched, naming
  `v12` (`0x37`, `* 0.01`), `v5` (`0x39`, `* 0.01`), `liquid_temp` (`0x57`, `* 0.01`),
  `fan_rpm` (`0x67`), `pump_voltage` (`0x6E`, `* 0.01`), `pump_current` (`0x70`, `* 0.001`),
  `pump_power` (`0x72`, `* 0.01`) and `pump_rpm` (`0x74`), all as zero-bias `u16be` readings.

The generated driver produces byte-identical 809-byte `SET_REPORT` packets (including valid
`crc16_usb` checksums) for unseen pump and fan duties, and decodes an unseen status report where
`v12`, `v5` and `pump_voltage` cross into new high-byte bands (`12.85 V`, `5.15 V`, `12.80 V`).

## What it showed

Two fixes came out of this device:

1. **CRC-16/USB support.** `checksums.py` (and the Lua dissector generator in `dissector.py`)
   previously had `crc16_modbus` (`xorout=0x0000`) but not `crc16_usb` (`xorout=0xFFFF`), so
   bytes `807..808` were left as unknown bytes instead of a checksum. Adding `crc16_usb` lets
   `usb-rea` infer the checksum over `bytes[1:807]` and emit it verbatim in generated drivers and
   Wireshark dissectors.
2. **16-bit readings whose high byte stayed constant in the capture.** During a short capture,
   voltage rails such as `+12V` (`11.95..12.10 V`, raw `0x04AB..0x04BA`) and `+5V`
   (`4.95..5.03 V`, raw `0x01EF..0x01F7`) stay inside one 256-step band, so their high bytes
   (`0x04`, `0x01`) never change and were marked `const`. `responses.py` previously only tried
   2-byte candidates where both bytes varied, falling back to a 1-byte field with a hardcoded
   `-1024` or `-256` bias that broke as soon as the high byte rolled over. `match_observations()`
   now pairs a varying reading byte with an adjacent non-zero `const` high byte for exact
   (zero-bias) matches.

## Limits

* In live use, liquidctl performs a read-modify-write (`GET_REPORT` Feature `0x03`, update the
  channel bytes and CRC, then `SET_REPORT` Feature `0x03`) so changing pump speed preserves other
  settings in the 809-byte struct. The generated driver writes the captured 809-byte template with
  the requested channel duty and recalculated `crc16_usb`.
* Disconnected temperature sensors report `0x7FFF`; checking for that sentinel is left to callers.
