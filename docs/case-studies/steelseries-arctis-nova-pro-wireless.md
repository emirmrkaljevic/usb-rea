# Case study: SteelSeries Arctis Nova Pro Wireless (1038:12e0, 1038:12e5)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Arctis Nova Pro Wireless device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl)
(GPL-3.0, by Denis Arnst and contributors) at commit
[`2415c9a`](https://github.com/Sapd/HeadsetControl/tree/2415c9a), in
[`lib/devices/steelseries_arctis_nova_pro_wireless.hpp`](https://github.com/Sapd/HeadsetControl/blob/2415c9a/lib/devices/steelseries_arctis_nova_pro_wireless.hpp),
with the shared SteelSeries code in
[`lib/devices/protocols/steelseries_protocol.hpp`](https://github.com/Sapd/HeadsetControl/blob/2415c9a/lib/devices/protocols/steelseries_protocol.hpp).
No code was copied; the test builds the same bytes from the description below. HeadsetControl
does not say how the host writes these reports; here they are SET_REPORT control transfers to
interface 4, and the battery reply comes on interrupt IN endpoint 0x84.

HeadsetControl drives `1038:12e0` (Nova Pro Wireless Base Station) and `1038:12e5` (Nova Pro
Wireless X Base Station) with this one class. The whole run is a test in CI:
[`tests/test_case_arctis_nova_pro.py`](../../tests/test_case_arctis_nova_pro.py).

## The protocol, per the reference

* Every setting is a 31-byte HID output report with report id `06`, zero padded, followed by the
  save report `06 09`, also padded to 31 bytes.
* Sidetone: `06 39 <device_level>`, mapping 0..128 into four levels (0 -> 0, 1..42 -> 1,
  43..85 -> 2, 86..128 -> 3).
* Lights: `06 bf <strength>` with 1 for off and 10 for on.
* Inactive time: `06 c1 <level>` with seven non-uniform minute thresholds (0 -> 0, 1..2 -> 1,
  3..7 -> 2, 8..12 -> 3, 13..22 -> 4, 23..44 -> 5, 45+ -> 6).
* Equalizer preset: `06 2e <preset>` for presets 0 to 3.
* Custom equalizer: two 31-byte reports, `06 2e 04` (select custom preset 4) followed by
  `06 33 <10 bands>`, where each band is `0x14 + 2 * gain` for gain from -10 to +10 in 0.5 steps.
* Battery: query `06 b0` (31 bytes), reply (>= 16 bytes) with raw battery 0..8 in byte 6
  (`map(raw, 0, 8, 0, 100)` = `raw * 100 // 8`) and status in byte 15: `01` offline, `02`
  cable charging, `08` online.

Not in the reference, so my assumption: the reply is 31 bytes starting with `06 b0`, the other
reply bytes are `00`, and byte 6 is `00` while the headset is offline.

## The "capture"

Ten sidetone levels, lights toggled, eighteen inactive-time values covering all seven buckets,
four equalizer presets and six custom 10-band equalizer settings, with the save report 20 ms after
each single-packet setting. Meanwhile the app polls `06 b0` once a second while the headset cycles
through discharging (`08`), charging (`02`) and five offline polls (`01`), with `seen battery`
and `seen charging` markers.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | `06 39` with four threshold steps, then the save report |
| `lights` | `06 bf` with 1 (off) / 10 (on), then the save report |
| `inactive time` | `06 c1` with seven threshold steps (stepwise lookup), then the save report |
| `eq preset` | `06 2e` with preset 0..3, then the save report |
| `eq` | `06 2e 04` followed by `06 33` and ten bands as `20 + 2 * gain` |
| battery poll | `06 b0` every second; byte 15 = `01` set aside as offline (`battery unavailable`); byte 6 named `battery = raw * 100 // 8`; byte 15 bit 1 named `charging` |

The generated driver sends the exact bytes HeadsetControl builds for every sidetone level 0..128,
both light states, every inactive time 0..99, all four presets and unseen 10-band equalizers, reads
the exact battery percentage and charging state for all 9 raw battery levels, and returns None for
both (with `"absent": "battery unavailable"`) when byte 15 is `01`.

## What it showed

Two fixes came out of this headset:

1. **Multi-value status byte for offline replies.** Before, `find_absent` required the marking
   byte to have exactly one other value across all non-absent replies. Byte 15 here takes two online
   values (`02` charging and `08` online) alongside `01` offline, so the offline replies were
   missed. `find_absent` now keeps the single-value pass first and falls back to a 2-4 value
   status byte when it is not the reading itself or monotone with it (or is explained by another
   observed flag/mode such as charging).
2. **Non-linear threshold steps.** Before, `_steps` was only checked when a linear fit came
   within off-by-one. The seven inactive-time buckets (0, 1, 5, 10, 15, 30, 60 minutes) are far
   from linear, so they stayed a plain lookup and rejected unseen intermediate values like 25
   minutes. Non-linear lookup fields that pass `_steps` are now marked `stepwise` directly.

## Limits

* The reply bytes outside bytes 6 and 15 are my assumption.
* Stepwise threshold boundaries are inferred from the captured values: a capture that skips values
  around a threshold (such as 22 and 23 minutes) leaves the exact cut between the two captured
  values, which the report notes.
