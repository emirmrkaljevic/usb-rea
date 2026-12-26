# SteelSeries Rival 100 / Rival 105 (1038:1702 and family)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Rival 100 / Rival 105 profile in [rivalcfg](https://github.com/flozz/rivalcfg) (WTFPL, by Fabien
Loison and contributors) at commit
[`189ff05`](https://github.com/flozz/rivalcfg/tree/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f), in
[`rivalcfg/devices/rival100.py`](https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival100.py).
Settings are sent as HID `SET_REPORT` output control transfers (`wValue 0x0200`) on interface 0.

rivalcfg uses the same profile for the Dell China (`170a`), Dota 2 retail (`170b`) and Lenovo
(`170c`) variants and the Rival 105 (`1814`). The whole run is a test in CI:
[`tests/test_case_steelseries_rival_100.py`](../../tests/test_case_steelseries_rival_100.py).

## The protocol, per the reference

* Sensitivity preset 1: `03 01 <choice>`. Preset 2: `03 02 <choice>`. Eight non-linear DPI steps:
  250 = `08`, 500 = `07`, 1000 = `06`, 1250 = `05`, 1500 = `04`, 1750 = `03`, 2000 = `02`,
  4000 = `01`.
* Polling rate: `04 00 <choice>`, with 125 Hz = `04`, 250 = `03`, 500 = `02`, 1000 = `01`.
* LED colour: `05 00 r g b`.
* Light effect: `07 00 <effect>`, steady = `01`, `02`, breath = `03`, `04`.
* Button 6 mode (button under the wheel): `0b <mode>`, `00` = dpi switch, `01` = OS button.
* Save to the mouse: `09 00`.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sensitivity1` | `03 01` and the 8-entry non-linear DPI lookup table |
| `sensitivity2` | `03 02` and the 8-entry non-linear DPI lookup table |
| `polling rate` | `04 00` and a lookup table 125 -> `04`, 250 -> `03`, 500 -> `02`, 1000 -> `01` |
| `color` | `05 00` and r g b as plain bytes |
| `light effect` | `07 00` and the effect number as a plain byte |
| `btn6 mode` | `0b` and the mode flag (`0` / `1`) as a plain byte |
| `save` | `09 00` |

The generated driver matches rivalcfg for all eight DPI steps on both presets, all four polling
rates, unseen colours, light effects, button 6 mode and save.

## Limits

* Firmware version query (`10 00` with a 2-byte response) was not part of this capture.

## Run it yourself

```bash
pytest tests/test_case_steelseries_rival_100.py
```
