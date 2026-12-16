# Case study: SteelSeries Arctis 9 (1038:12c2)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Arctis 9 device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl)
(GPL-3.0, by Denis Arnst and contributors) at commit
[`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a),
in [`lib/devices/steelseries_arctis_9.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/steelseries_arctis_9.hpp),
with the shared legacy SteelSeries code in
[`lib/devices/protocols/steelseries_protocol.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/protocols/steelseries_protocol.hpp)
and `map()` in
[`lib/devices/device_utils.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/device_utils.hpp).
No code was copied; the test builds the same bytes from the description below. Here each buffer
goes out as interrupt OUT on endpoint 0x04 and the status reply comes on interrupt IN endpoint
0x84. That transport is my assumption, not part of the reference.

The whole run is a test in CI: [`tests/test_case_arctis9.py`](../../tests/test_case_arctis9.py).

## The protocol, per the reference

Settings are 31-byte buffers, zero padded, and each one is followed by the Arctis 9 save packet
`90 00` (the other legacy Arctis headsets use `06 09`).

* Sidetone: `06 00 <byte>`. Level 0 sends `0xc0`. Any other level goes on a log scale first: the
  whole part of `log2(level) * 100` (0 to 700) is mapped to 0 to 128, and that to `0xc0` to
  `0xfd`. Both steps use `map()`, which scales with whole numbers and drops the fraction.
* Inactive time: `04 00` and the time in seconds (minutes times 60) as a big-endian 16-bit number.
* Status: the 2-byte query `00 20` and a 12-byte reply. Byte 3 is the battery, `0x64` to `0x9a`
  mapped to 0 to 100 % (`map()` clamps first: a byte above `0x9a` is 100, below `0x64` is 0), byte 4 is `01` while charging, bytes 9 and 10 are the chatmix dial (game
  and chat, 0 to 19, shown as a percentage).

## The "capture"

Sidetone at fourteen levels from 0 to 128 and inactive time at seven values from 0 to 255 minutes,
while the app asks for the status once a second, and for a while after the last change. Markers
note the battery percentage, the game and chat percentages, and whether the app said charging.
Two of the battery bytes lie outside the mapped range: `0x9e` (shown as 100) and `0x60` (shown as
0).

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | `06 00` and a lookup of the fourteen captured levels, then the save packet `90 00` |
| `inactive time` | `04 00`, `u16be round(value * 60)`, then `90 00` |
| status | a background poll, reply byte 3 `battery = (raw - 100) * 100 // 54`, held within 0 to 100, byte 4 bit 0 `charging`, bytes 9 and 10 `game` and `chat = raw * 100 // 19` |

The generated driver sends exactly the bytes HeadsetControl builds for every inactive time from 0
to 255 minutes and for the captured sidetone levels, and reads the same battery and chatmix
percentages for every battery byte from `0x00` to `0xff` and every dial step.

## What it fixed

* **A charging flag joined to the battery byte.** The battery byte with the charging flag above
  it changes more smoothly as one little-endian number than the other way round, so bytes 3 and 4
  became one `u16le` reading. A high byte with only two values now has to carry (the low byte
  wraps when it steps) before the two bytes are joined.
* **A flag that fitted the battery.** The charging flag was within one of a nearly flat line
  through the battery levels shown, and where the flag was 1 only at low levels a rounded line
  fitted it exactly. Either way `battery` fitted two bytes and was left unnamed. A byte with only
  two values no longer gets the off-by-one slack, and a reading named through a line needs three
  or more different raw values.
* **A log curve left unknown.** No formula fits the sidetone byte, and levels 96 and 100 both
  send `0xf9`, so the table was not one to one and the byte stayed unknown. The generated
  `set_sidetone()` took no level and always sent `0x00`. A table whose byte only rises with the
  level is now kept as a lookup.

* **Rounded lines where the app drops the fraction.** The battery, game and chat readings came
  out as fitted lines that round. They were within one of what the app shows, but off by one for
  25 of the 55 battery bytes and 8 of the 20 chatmix steps. When a rounded line is not exact, a
  whole-number division that gives every value the app showed is now tried, and taken when only
  one fits: `(raw - 100) * 100 // 54` and `raw * 100 // 19`, the same as `map()` in the reference.
* **A battery held at 0 and 100.** No line goes through `0x9e` shown as 100 and `0x60` shown as 0
  together with the bytes in between, so the battery was left unnamed (and without those two the
  driver read `0xa0` as 111). When nothing fits, the readings at the top and bottom value shown
  are now set apart where the app held that value: at an end value seen for several raw values,
  all but the one nearest the others, or all of them for one seen once. A fit on the rest is taken
  when it gives the held value or more past it for each one set apart, and the reading gets
  `clamp` (in the JSON and the driver).

## Limits

* Sidetone is only known for the fourteen captured levels; the driver refuses any other level.
  The reference's log curve with two whole-number steps is not something usb-rea fits: a line
  through `log2(level)` is off by one for about one level in five.
* The divisions are only found for a numerator of 1, 10, 100 or 1000, and only when one division
  fits. The markers in this capture were enough; with fewer or more evenly spread values several
  divisions fit and the rounded line is kept.
* The clamp is only found when the capture has a raw value past an end; without one the driver
  reads `0xa0` as 111. Where it is found, the exact place the app starts holding the value is
  where the line reaches it, not a captured point.
* HeadsetControl also lists `1038:12c4` for a later hardware revision, marked as reported but not
  verified on hardware, so it is not in the lookup table.
