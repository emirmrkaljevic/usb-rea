# SteelSeries Rival 110 / Rival 106 (1038:1729, 1816)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Rival 110 / Rival 106 profile in [rivalcfg](https://github.com/flozz/rivalcfg) (WTFPL, by Fabien
Loison and contributors) at commit
[`189ff05`](https://github.com/flozz/rivalcfg/tree/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f), in
[`rivalcfg/devices/rival110.py`](https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival110.py).
Settings are sent as HID `SET_REPORT` output control transfers (`wValue 0x0200`) on interface 0,
padded with zeros to 32 bytes. The same profile covers the Rival 106 (`1816`).
The whole run is a test in CI:
[`tests/test_case_steelseries_rival_110.py`](../../tests/test_case_steelseries_rival_110.py).

## The protocol, per the reference

* Sensitivity preset 1: `03 01 <choice>`. Preset 2: `03 02 <choice>`. The choice comes from the
  PMW3326 table, 200 to 7200 DPI in steps of 100.
* Polling rate: `04 00 <choice>`, with 125 Hz = `04`, 250 = `03`, 500 = `02`, 1000 = `01`.
* LED colour: `05 00 r g b`.
* Light effect: `07 00 <effect>`, steady = `01`, `02`, breath = `03`, `04`.
* Button 6 mode (button under the wheel): `0b <mode>`, `00` = dpi switch, `01` = OS button.
* Save: `09 00`.
* Every packet is padded with zeros to 32 bytes.

## The "capture"

All 71 DPI steps for each preset, polling rates with 1000 Hz twice, six LED colours, the light
effects, button 6 mode, and one save.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sensitivity1` | `03 01`, the near-linear PMW3326 byte, padded to 32 bytes |
| `sensitivity2` | `03 02`, the same DPI encoding, padded to 32 bytes |
| `polling rate` | `04 00` and a lookup table 125 -> `04`, 250 -> `03`, 500 -> `02`, 1000 -> `01` |
| `color` | `05 00` and r g b at bytes 2-4 |
| `light effect` | `07 00` and the effect byte |
| `btn6 mode` | `0b` and the mode byte |
| `save` | `09 00`, padded to 32 bytes |

The generated driver matches rivalcfg for every DPI step of both presets, including steps that
were not separate from the captured table, and for a colour that was never captured.

## Limits

* The DPI byte is close to a line, not an exact lookup. Every step of the reference table was in
  the capture, so the entries that miss the line are sent as captured.

## Run it yourself

```bash
pytest tests/test_case_steelseries_rival_110.py
```
