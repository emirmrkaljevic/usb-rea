# SteelSeries Prime (1038:182e and family)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
SteelSeries Prime profile in [rivalcfg](https://github.com/flozz/rivalcfg) (WTFPL, by Fabien
Loison and contributors) at commit
[`189ff05`](https://github.com/flozz/rivalcfg/tree/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f), in
[`rivalcfg/devices/prime.py`](https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/prime.py).
Settings are sent as HID `SET_REPORT` output control transfers (`wValue 0x0200`) on interface 0.
rivalcfg puts the report id `00` in front of the packet in its hidapi buffer; the packets below
are the report data on the wire, without that byte.

rivalcfg uses the same profile for the Prime Rainbow 6 Siege Black Ice Edition (`182a`) and the
Prime CS:GO Neo Noir Edition (`1856`). The whole run is a test in CI:
[`tests/test_case_steelseries_prime.py`](../../tests/test_case_steelseries_prime.py).

## The protocol, per the reference

* Sensitivity with one preset: `61 <count 1> <selected preset 0> <dpi / 50 as u16le>`. DPI goes
  from 50 to 18000 in steps of 50, so the value runs from `01 00` to `68 01`.
* Polling rate: `5d <choice>`, with 125 Hz = `04`, 250 = `03`, 500 = `02`, 1000 = `01`.
* Wheel LED colour: `62 01 r g b`, followed by five zero RGB triplets and `ff`.
* Wheel LED brightness: `5f <brightness as u16le>`, from 0 to 256.
* Save to the mouse: `59`.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sensitivity` | `61 01 00` and dpi / 50 as a little-endian 16-bit value |
| `polling rate` | `5d` and a lookup table 125 -> `04`, 250 -> `03`, 500 -> `02`, 1000 -> `01` |
| `color` | `62 01`, r g b as plain bytes, the zero suffix and `ff` |
| `led brightness` | `5f` and the brightness as a little-endian 16-bit value |
| `save` | `59` |

The generated driver matches rivalcfg for every DPI from 50 to 18000, a DPI that was never
captured (750), all four polling rates, unseen colours, every brightness from 0 to 256 and save.

## Limits

* Buttons mapping (`5b`, a longer packet with one block per button) was not part of this capture.
* Only one sensitivity preset was used. rivalcfg can send up to five presets in one packet.

## Run it yourself

```bash
pytest tests/test_case_steelseries_prime.py
```
