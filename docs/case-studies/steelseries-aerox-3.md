# SteelSeries Aerox 3 (1038:1836)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Aerox 3 profile in [rivalcfg](https://github.com/flozz/rivalcfg) (WTFPL, by Fabien Loison and
contributors) at commit
[`189ff05`](https://github.com/flozz/rivalcfg/tree/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f), in
[`rivalcfg/devices/aerox3.py`](https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/aerox3.py).
Settings are sent as HID `SET_REPORT` output control transfers (`wValue 0x0200`) on interface 3.
The whole run is a test in CI:
[`tests/test_case_steelseries_aerox_3.py`](../../tests/test_case_steelseries_aerox_3.py).

## The protocol, per the reference

* Sensitivity with one preset: `2d 01 01 <dpi byte>`. The DPI byte comes from the TrueMove Core
  table, 200 to 8500 DPI in steps of 100.
* Polling rate: `2b <choice>`, with 125 Hz = `04`, 250 = `03`, 500 = `02`, 1000 = `01`.
* Top LED colour: `21 01 r g b`.
* Middle LED colour: `21 02 00 00 00 r g b`.
* Bottom LED colour: `21 04 00 00 00 00 00 00 r g b`.
* LED brightness: `23 <percent>`, from 0 to 100.
* Save: `11 00`.

## The "capture"

All 84 DPI steps, polling rates with 1000 Hz twice, six colours on each of the three LED zones,
eight brightness levels, and one save.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sensitivity` | `2d 01 01` and `round(dpi * 0.0233 - 1)`, with the entries that miss the line sent as captured |
| `polling rate` | `2b` and a lookup table 125 -> `04`, 250 -> `03`, 500 -> `02`, 1000 -> `01` |
| `top color` | `21 01` and r g b at bytes 2-4 |
| `middle color` | `21 02`, three zero bytes, and r g b at bytes 5-7 |
| `bottom color` | `21 04`, six zero bytes, and r g b at bytes 8-10 |
| `led brightness` | `23` and the percent |
| `save` | `11 00` |

The generated driver matches rivalcfg for every DPI step in the reference table, and for a
brightness and colours that were never captured.

## Limits

* Only one DPI preset was used. With several presets the count byte and the packet length change.
* Reactive colour, the rainbow effect, button mapping and default lighting were not part of this
  capture.
* The near-linear DPI fit only matches every table entry because every step was captured and the
  misses are stored as captured values.

## Run it yourself

```bash
pytest tests/test_case_steelseries_aerox_3.py
```
