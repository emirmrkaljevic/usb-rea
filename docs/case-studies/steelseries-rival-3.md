# Case study: SteelSeries Rival 3 (1038:1824)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Rival 3 profile in [rivalcfg](https://github.com/flozz/rivalcfg) (WTFPL, by Fabien Loison and
contributors) at commit
[`189ff05`](https://github.com/flozz/rivalcfg/tree/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f), in
[`rivalcfg/devices/rival3.py`](https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/rival3.py)
and the handlers it names. The DPI bytes are a slice of
[`dpi/truemove_core.py`](https://github.com/flozz/rivalcfg/blob/189ff05f4022d58b9bac5cf388ad4a4b4892fc7f/rivalcfg/devices/dpi/truemove_core.py).
rivalcfg does not say whether the host sends these as interrupt OUT or as SET_REPORT; here they
are SET_REPORT control transfers (output report 0 on interface 3).

rivalcfg uses the same profile for `1038:184c` (Rival 3 on firmware v0.37.0.0), so the result
should carry over to that ID. The whole run is a test in CI:
[`tests/test_case_rival3.py`](../../tests/test_case_rival3.py).

## The protocol, per the reference

* Every setting is command bytes + value + suffix, with no padding.
* Zone colour: `05 00 <zone> r g b 64`. Zones 1-3 are the strip from top to bottom, 4 is the logo,
  and `64` (100 % brightness) is a fixed suffix.
* Polling rate: `04 00 <choice>`, with 125 Hz = `04`, 250 = `03`, 500 = `02`, 1000 = `01`.
* Sensitivity with one preset: `0b 00 01 01 <dpi byte>` (preset count 1, selected preset 1). The
  DPI byte comes from an 84-entry table, 200 to 8500 DPI in steps of 100.
* Save to the mouse: `09 00`.

## The "capture"

20 zone colours (five colours on each of the four zones), the polling rate at all four values
with 1000 Hz twice, sensitivity at 12 DPI values from 200 to 8500, and one save. The labels are
what you would type with `usb-rea mark`, for example `zone 2 color 255 128 0`,
`polling rate 500` and `sensitivity 1600`.

## What usb-rea recovered

| Command | Result |
|---|---|
| `zone color` | `05 00`, the zone as a plain byte, r g b, the constant `64`; one command with the zone as its first argument |
| `polling rate` | `04 00` and a lookup table 125→`04`, 250→`03`, 500→`02`, 1000→`01` |
| `sensitivity` | `0b 00 01 01` and `round(dpi * 0.0233 - 1)`, with 3200→`49` sent as captured |
| `save` | `09 00` (one sample, so 60 % confidence) |

The generated driver sends exactly the bytes rivalcfg builds for every captured value, for zones
and colours that were never captured, and for 73 of the 84 table entries.

## What it fixed

* **The zone inside the label.** `zone 2 color 255 128 0` used to be read as a command called
  `zone 2 color 255 128` with the value 0, so every colour was its own command. A number inside the
  name with two or more values after it is now the first value, as in `zone color 2 255 128 0`.
* **A value captured twice.** With 1000 Hz in the capture twice, the polling rate had five samples,
  which unlocked the off-by-one slack, and the repeated value always survived leave-one-out. The
  result was `round(hz * -0.003 + 3.97)`, which happens to hit all four bytes. Distinct values are
  what count now, and all samples of a value are left out together, so it is a lookup table.
* **Misses of a near-linear fit.** The DPI table is close to `dpi * 7 / 300` but no line hits every
  entry, so the fit is only right within one. Before, the driver sent `4a` for 3200 although the
  capture had `49`. Values the formula misses are now kept and sent as captured, and when several
  candidate formulas are within one, the one with the fewest misses wins.

## Limits found on the way

* 11 of the 84 table entries that were not captured come out one too high (2300, 2600, 2900, 3500,
  3800, 4100, 4400, 4700, 5000, 7500 and 7800). The table is not a formula, so only capturing a
  value guarantees its byte.
* Only one DPI preset was used. With several presets (`sensitivity 800 1600`) the count byte and
  the packet length change with the number of presets, and usb-rea fits a fixed number of values
  per command, so each preset count needs its own label.
* The light effect takes names (`steady`, `breath`, `disco`), and button mapping is a 16-byte
  table; neither was tried.
