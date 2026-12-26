# NZXT E-series PSU (7793:5911, 5912, 2500)

Packets were written from liquidctl's
[`nzxt_epsu.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/nzxt_epsu.py)
(`NzxtEPsu`, E500 / E650 / E850) driver (GPL-3.0-or-later). They are synthetic 64-byte HID
interrupt OUT/IN frames over the PIC16F1455 PMBus/HID bridge, not a hardware capture.

## What the wire traffic looks like

- **Direct PMBus reads:** `ad 00 <len+1> 01 60 <cmd>` -> `aa <len+1> <data...> <pec>`.
  - `0xfc` (`MFR_SPECIFIC_FC`): 2-byte firmware version (minor, major ASCII).
  - `0x8e` (`READ_TEMPERATURE_2`) and `0x90` (`READ_FAN_SPEED_1`): 16-bit PMBus LINEAR11 at
    bytes 2-3.
- **Per-rail `PAGE_PLUS_READ` (rails 0..4: +12V peripherals, +12V EPS/ATX12V, +12V
  motherboard/PCI-e, +5V combined, +3.3V combined):**
  `ad 00 <len+2> 04 60 d4 02 <page> <cmd>` -> `aa <len+2> <len> <data...> <pec>`.
  - `0x20` (`VOUT_MODE`): 1-byte exponent (`0x14` = -12).
  - `0x8b` (`READ_VOUT`): 16-bit PMBus ULINEAR16 at bytes 3-4 (`raw / 4096` at exponent -12).
  - `0x8c` (`READ_IOUT`) and `0x96` (`READ_POUT`): 16-bit PMBus LINEAR11 at bytes 3-4.

## What usb-rea recovered

- All 23 periodic status polls (3 direct reads plus 4 `PAGE_PLUS_READ` queries per rail across all
  5 rails) and all 17 named sensor readings:
  - `temp`, `fan_rpm`, and all 5 rails' `amps` and `watts` as 16-bit PMBus LINEAR11.
  - All 5 rails' `volts` as 16-bit little-endian ULINEAR16 with exact scale `4096.0` and bias
    `0.0`, including the +3.3V rail whose high byte stays constant at `0x34` across the capture.
- A runnable Python driver that decodes both ULINEAR16 and LINEAR11 replies.

## Fix that came out of it

- **16-bit power-of-two fixed-point / PMBus ULINEAR16 scales (`responses.py`):** previously
  `name_readings()` only tried decimal zero-bias scales (`1, 10, 100, 1000`), so ULINEAR16
  voltages (`raw = volts * 4096`) fell through to approximate linear fits (e.g. `4100 * x - 20`),
  and rails whose high byte stayed constant (like +3.3V at `0x34`) could not claim their constant
  high byte in the exact pass. Adding tight-tolerance `2^4..2^14` scales for 16-bit decimal
  readings recovers all five rails cleanly with zero bias.

## Limits

- The PMBus PEC byte is not yet verified against SMBus CRC-8 in the generated parser; the driver
  reads the payload bytes directly as liquidctl's `nzxt_epsu.py` does.
- `VOUT_MODE` (`0x20`) is recorded as a constant poll rather than dynamically choosing the
  ULINEAR16 shift at runtime, so a rail whose exponent changes from -12 would need that byte
  wired in by hand.
