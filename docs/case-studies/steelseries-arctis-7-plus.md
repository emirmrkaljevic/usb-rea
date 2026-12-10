# Case study: SteelSeries Arctis 7+ (1038:220e)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Arctis 7+ device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl)
(GPL-3.0, by Denis Arnst and contributors) at commit
[`00b1173`](https://github.com/Sapd/HeadsetControl/tree/00b117333f12d641a07a963aa4c21564945c835a),
in [`lib/devices/steelseries_arctis_7_plus.hpp`](https://github.com/Sapd/HeadsetControl/blob/00b117333f12d641a07a963aa4c21564945c835a/lib/devices/steelseries_arctis_7_plus.hpp),
with the shared Nova code in
[`lib/devices/protocols/steelseries_protocol.hpp`](https://github.com/Sapd/HeadsetControl/blob/00b117333f12d641a07a963aa4c21564945c835a/lib/devices/protocols/steelseries_protocol.hpp)
and `map()` in
[`lib/devices/device_utils.hpp`](https://github.com/Sapd/HeadsetControl/blob/00b117333f12d641a07a963aa4c21564945c835a/lib/devices/device_utils.hpp).
No code was copied; the test builds the same bytes from the description below. Here each buffer
goes out as interrupt OUT on endpoint 0x04 and the status reply comes on interrupt IN endpoint
0x84. That transport is my assumption, not part of the reference.

The whole run is a test in CI: [`tests/test_case_arctis7plus.py`](../../tests/test_case_arctis7plus.py).

## The protocol, per the reference

Every setting is a 64-byte buffer, zero padded, followed by the save packet `00 09`.

* Sidetone: `00 39 <step>`. The app level 0 to 128 becomes one of four steps by thresholds:
  below 26 is 0, below 51 is 1, below 76 is 2, anything else is 3.
* Inactive time: `00 a3` and the minutes, at most 90.
* Equalizer: `00 33`, ten bands of `0x18 + 2 * gain` (gain -12 to 12 in half steps), then `00`.
* Equalizer preset: the same `00 33` packet with the ten bytes of one of four presets (flat,
  bass boost, smiley, focus).
* Status: the 2-byte query `00 b0`. Byte 1 is `01` while the headset is offline, byte 2 the
  battery in steps 0 to 4 (shown as `map(step, 0, 4, 0, 100)` %), byte 3 is `01` while charging,
  bytes 4 and 5 the game and chat volume (0 to 100).

## The "capture"

Sidetone at fifteen levels from 0 to 128 (including 25 and 26, 50 and 51, 75 and 76), inactive
time at six values, five equalizer settings with half steps and all four presets, while the app
asks for the status once a second. Markers note the battery percentage, whether the app said
charging, and now and then the game and chat volume.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | `00 39` and `steps 0..25→0x00, 26..50→0x01, 51..75→0x02, 76..128→0x03`, then `00 09` |
| `inactive time` | `00 a3`, `round(value * 1 + 0)`, then `00 09` |
| `equalizer` | `00 33`, ten bands of `round(value * 2 + 24)`, then `00 09` |
| `equalizer preset` | `00 33` and a lookup of the four presets in each band, then `00 09` |
| status | a background poll, reply byte 2 `battery = raw / 0.04`, byte 3 bit 0 `charging`, bytes 4 and 5 `game` and `chat` |

The generated driver sends exactly the bytes HeadsetControl builds for all 129 sidetone levels,
every inactive time up to 90 minutes, any equalizer setting in half steps and all four presets,
and reads the battery, charging flag, game and chat volume from the status reply.

## What it fixed

* **Threshold steps read as a line.** No line fits the sidetone byte, so usb-rea took
  `round(value * 0.029)` and sent the four levels it missed as captured. That was wrong for 24
  of the 129 levels, and for 121 to 127 it sent 4, a step the headset does not have. A byte that
  only rises with the level, with three or more steps and two or more captured levels per step,
  is now kept as steps: a level between captured ones sends the step of the nearest one, and the
  report says where a threshold lies between two captured levels that are more than one apart.
* **A preset byte two presets share.** Band 9 is `0x18` in the flat preset and in focus. A
  value-to-byte table that was not one to one was left unknown, so the driver sent `0x00` there
  for every preset. With one number in the label, such a byte is now a lookup too.

## Limits

* Steps are only exact where the levels on both sides of each threshold were captured. Here they
  were; with fewer levels the driver guesses by the nearest captured level, and the report says
  between which levels it is guessing. With only levels like 0, 32, 64 and 96 captured, the
  thresholds look like `level // 32` and that is what usb-rea fits.
* Inactive time above 90 is capped by the reference; the capture has nothing above 90, so the
  driver sends larger values as they are.
* The equalizer bands are only known for gains from -12 to 12; the reference refuses others, the
  driver does not.
* The offline flag in byte 1 was always `00` in the capture and is not named.
