# SteelSeries Rival 600 (1038:1724, 172e)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Rival 600 profile in [rivalcfg](https://github.com/flozz/rivalcfg) (WTFPL, by Fabien Loison and
contributors) at commit
[`189ff05`](https://github.com/flozz/rivalcfg/tree/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f), in
[`rivalcfg/devices/rival600.py`](https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival600.py)
and its `range`, `choice` and `rgbgradient` handlers. Output settings are sent as HID `SET_REPORT`
output control transfers (`wValue 0x0200`) and LED settings as HID `SET_REPORT` feature control
transfers (`wValue 0x0300`) on interface 0, the endpoint named in the profile.

rivalcfg uses the same profile for the Dota 2 Edition (`1038:172e`). The whole run is a test in
CI: [`tests/test_case_steelseries_rival_600.py`](../../tests/test_case_steelseries_rival_600.py).

## The protocol, per the reference

* Sensitivity preset 1: `03 00 01 <byte> 00 42`. Preset 2: `03 00 02 <byte> 00 42`. 100 to 12000
  DPI in steps of 100 map to `0x00`..`0x77`, so the byte is `dpi / 100 - 1` followed by the fixed
  two-byte suffix `00 42`.
* Polling rate: `04 00 <choice>`, with 125 Hz = `04`, 250 = `03`, 500 = `02`, 1000 = `01`.
* Wheel (`led_id = 0x00`) and logo (`led_id = 0x01`) solid colours: a 37-byte Feature report
  starting with `05 00`, a 28-byte gradient header (`led_id` at offsets 2 and 7, duration 1000 ms
  as `u16le` at offset 8, repeat flag `0x01` at offset 24, colour count `0x01` at offset 29), and
  a 7-byte body carrying the RGB triplet twice (offsets 30..32 and 33..35) followed by `0x00`.
* Save to the mouse: `09 00`.

## The "capture"

Sensitivity preset 1 at eight DPI values from 100 to 12000 and preset 2 at six, the polling rate at
all four values with 1000 Hz twice, six solid colours on each of the wheel and logo LEDs, and one
save.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sensitivity1` | `03 00 01`, `dpi * 0.01 - 1`, fixed suffix `00 42` |
| `sensitivity2` | `03 00 02`, `dpi * 0.01 - 1`, fixed suffix `00 42` |
| `polling rate` | `04 00` and a lookup table 125 -> `04`, 250 -> `03`, 500 -> `02`, 1000 -> `01` |
| `wheel color` | 37-byte Feature report `05 00` with `led_id = 0x00` and RGB recovered at both offsets 30..32 and 33..35 |
| `logo color` | 37-byte Feature report `05 00` with `led_id = 0x01` and RGB recovered at both offsets 30..32 and 33..35 |
| `save` | `09 00` |

The generated driver sends the exact bytes rivalcfg builds for every DPI step from 100 to 12000 on
both presets, for all four polling rates, and for solid wheel and logo colours that were never
captured.

## Limits

* The six side-strip LED zones (`z2`..`z7`) use the same Feature report format with `led_id`
  `0x02`..`0x07` and were not captured.
* Multi-stop RGB gradients (variable-length body with up to 14 stops) and button mapping (`31 00`)
  were not tried.

## Run it yourself

```bash
pytest tests/test_case_steelseries_rival_600.py
```
