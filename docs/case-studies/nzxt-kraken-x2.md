# NZXT Kraken X42 / X52 / X62 / X72 (1e71:170e)

Packets were written from what liquidctl's
[`kraken2.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/kraken2.py)
(`Kraken2`) driver sends and receives over HID interrupt endpoints `0x01` (65-byte OUT reports)
and `0x81` (64-byte IN reports).

## What the wire traffic looks like

- **Unsolicited status reports** (64-byte interrupt IN every ~500 ms, no host query):
  - Byte 0: `0x04`.
  - Bytes 1-2: `liquid_temp = byte 1 + byte 2 / 10`.
  - Bytes 3-4: `fan_rpm` as `u16be`.
  - Bytes 5-6: `pump_rpm` as `u16be`.
  - Bytes 11-14: firmware version.
- **Instantaneous duty** (65-byte zero-padded interrupt OUT):
  - Fan: `02 4d 00 00 <duty>`.
  - Pump: `02 4d 40 00 <duty>`.
- **Lighting** (65-byte zero-padded interrupt OUT):
  - `02 4c <channel> <mode> <byte4> <logo: G R B> <ring: 8 x R G B>`.
  - Channels: `0x00` sync, `0x01` logo, `0x02` ring.
  - Note the mixed byte order in the same report: the logo LED at bytes 5-7 is **GRB**, while
    the 8 ring LEDs at bytes 8-31 are **RGB**.
  - Multi-color modes such as `fading` (`mode = 0x01`) send one packet per color step with
    `byte4 = speed | (step << 5)` (`0x02`, `0x22`, ...).
  - `spectrum_wave` (`mode = 0x02`) carries the animation speed `0..4` in byte 4.

## What usb-rea recovered

Running the capture with `fan`, `pump`, `color`, `logo #<rrggbb>`, `ring`,
`spectrum_wave`, 2-color `fading #<rrggbb> #<rrggbb>`, `off` and `seen` observations
recovered:

- The unsolicited 500 ms status report stream and all three sensors: split-decimal `liquid_temp`,
  `u16be` `fan_rpm` and `u16be` `pump_rpm`.
- `fan` and `pump` instantaneous duty commands at byte 4.
- `color`, `logo` and `ring` with all 27 color bytes mapped to the three RGB inputs,
  preserving the swapped **GRB** order at bytes 5-7 alongside the 8 repeated **RGB** triplets at
  bytes 8-31.
- The 2-packet `fading` transaction (`0x02` and `0x22` step headers) with all 54 color bytes
  mapped to the six RGB inputs.
- `spectrum_wave` speed (`0..4`) and fixed `off`.
- A generated `driver.py` that emits exact 65-byte wire reports for unseen duties and colors and
  decodes unseen status reports via `read_status_report_1()`.

## Limits

- Multi-point temperature/duty fan and pump curves (`0x80 + i` / `0xc0 + i`, 36 packets) and
  per-LED `super-*` modes were not exercised.
- The direction bit (`0x10` in byte 2) and marquee size modifier (`byte 4` bits 3-4) were not
  varied in this capture.

## Run it yourself

```bash
pytest tests/test_case_nzxt_kraken_x2.py
```
