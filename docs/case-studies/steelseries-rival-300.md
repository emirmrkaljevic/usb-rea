# SteelSeries Rival 300 / Rival (1038:1710 and the Rival 300 family)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Rival 300 / Rival profile in [rivalcfg](https://github.com/flozz/rivalcfg) (WTFPL, by Fabien Loison
and contributors) at commit
[`189ff05`](https://github.com/flozz/rivalcfg/tree/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f), in
[`rivalcfg/devices/rival300.py`](https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival300.py)
and the range handler it uses. rivalcfg does not say whether the host sends these as interrupt OUT
or as SET_REPORT; here they are SET_REPORT control transfers (output report 0 on interface 0, the
endpoint named in the profile).

rivalcfg uses the same profile for the original Rival (`1038:1384`, `1392`) and the Rival 300
editions (`1712`, `171c`, `1394`, `171a`, `1716`, `1714`, `1718`), so the result should carry
over to those IDs. The whole run is a test in CI:
[`tests/test_case_steelseries_rival_300.py`](../../tests/test_case_steelseries_rival_300.py).

## The protocol, per the reference

* Sensitivity preset 1: `03 01 <byte>`. Preset 2: `03 02 <byte>`. 50 to 6500 DPI in steps of 50
  map to `0x01` to `0x82`, so the byte is `dpi / 50`.
* Polling rate: `04 00 <choice>`, with 125 Hz = `04`, 250 = `03`, 500 = `02`, 1000 = `01`.
* Logo LED colour: `08 01 r g b`. Wheel LED colour: `08 02 r g b`.
* Logo light effect: `07 01 <effect>`, with steady = `01`, `02`, breath = `03`, `04`.
* Save to the mouse: `09 00`.

## The "capture"

Sensitivity preset 1 at ten DPI values from 50 to 6500 and preset 2 at eight, the polling rate at
all four values with 1000 Hz twice, six colours on each of the logo and the wheel, the logo light
effect at 1 to 4, and one save. The labels are what you would type with `usb-rea mark`, for
example `sensitivity1 1600`, `logo color 255 128 0` and `polling rate 500`.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sensitivity1` | `03 01` and `dpi * 0.02` |
| `sensitivity2` | `03 02` and `dpi * 0.02` |
| `polling rate` | `04 00` and a lookup table 125 -> `04`, 250 -> `03`, 500 -> `02`, 1000 -> `01` |
| `logo color` | `08 01` and r g b as plain bytes |
| `wheel color` | `08 02` and r g b as plain bytes |
| `logo light effect` | `07 01` and the effect number as a plain byte |
| `save` | `09 00` |

The generated driver sends exactly the bytes rivalcfg builds for every DPI step from 50 to 6500 on
both presets, for all four polling rates, and for colours and effects that were never captured.

## Limits

* The wheel light effect (`07 02`) uses the same encoding as the logo effect and was not captured.
* Button mapping (`31 00`, six 5-byte button records) was not tried.
* rivalcfg reads the firmware version with `10 00` and a 2-byte response; that exchange was not
  part of this capture.

## Run it yourself

```bash
pytest tests/test_case_steelseries_rival_300.py
```
