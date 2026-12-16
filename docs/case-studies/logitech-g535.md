# Case study: Logitech G535 (046d:0ac4)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
G535 device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl) (GPL-3.0, by Denis
Arnst and contributors) at commit
[`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a),
in [`lib/devices/logitech_g535.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/logitech_g535.hpp),
with the shared HID++ code in
[`lib/devices/protocols/hidpp_protocol.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/protocols/hidpp_protocol.hpp),
the battery calibration in
[`lib/devices/protocols/logitech_calibrations.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/protocols/logitech_calibrations.hpp)
and `map()` in
[`lib/devices/device_utils.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/device_utils.hpp).
No code was copied; the test builds the same bytes from the description below. Here each message
goes out as interrupt OUT on endpoint 0x04 and the replies come on interrupt IN endpoint 0x84.
That transport, and replies that repeat the message, are my assumption, not part of the
reference.

The whole run is a test in CI: [`tests/test_case_g535.py`](../../tests/test_case_g535.py).

## The protocol, per the reference

Every message is a 20-byte HID++ long message: `11 ff`, the feature bytes, zero padded.

* Sidetone: `11 ff 04 1d <byte>`. The app level 0 to 128 goes through `map()` to 0 to 100, which
  scales with whole numbers and drops the fraction: `level * 100 // 128`. HeadsetControl checks
  that byte 4 of the reply is the same.
* Inactive time: `11 ff 05 2d <minutes>`. The headset only knows 0, 1, 2, 5, 10, 15 and 30
  minutes; any other time is first moved up to the next of them (16 and more is 30).
* Battery: the query `11 ff 05 0d`. Reply bytes 4 and 5 are the voltage in millivolts, big-endian,
  and byte 6 is the state: `01` discharging, `03` charging. The percentage comes from the voltage
  through six points (100 at 4175 mV, 50 at 3817, 30 at 3766, 20 at 3730, 5 at 3664, 0 at 3310),
  straight between two of them with the fraction dropped. Below 3310 mV the battery is
  unavailable.

## The "capture"

Sidetone at thirteen levels from 0 to 128 and inactive time at twelve values (3, 7, 12, 20 and 45
among them, which the headset does not know), each answered with the same bytes, while the app
asks for the battery once a second. Over a slow discharge from 4200 to 3310 mV, markers note the
battery percentage the app showed (every 10 mV) and whether it said charging. The discharge goes
on to 3250 mV, where the markers say `seen battery unavailable`.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | `11 ff 04 1d` and `round(value * 0.78125 + -0.5)`, the whole part of `level * 100 / 128` |
| `inactive time` | `11 ff 05 2d` and the value moved up to the next of 0, 1, 2, 5, 10, 15, 30 |
| replies | both commands answered with the same bytes (byte 4 the sidetone value, the time as query byte 4) |
| battery | a background poll, reply bytes 4 and 5 `u16be battery` through the points `3310 → 0, 3665 → 5, 3730 → 20, 3766 → 30, 3817 → 50, 4175 → 100, 4200 → 100` and unavailable below 3310, byte 6 bit 1 `charging` |

The generated driver sends exactly the bytes HeadsetControl builds for every sidetone level and
every inactive time from 0 to 255. From the battery reply it reads the charging flag and the
percentage the app showed for every captured voltage; for the 990 voltages from 3310 to 4299 mV it
matches HeadsetControl for all but 7 (next to 3664 mV), which are one off. Below 3310 mV it
returns None, as HeadsetControl says unavailable.

## What it fixed

* **A time moved up to the next one the headset knows.** The byte was a lookup of the twelve
  captured times, so the driver refused 4 or 8 minutes. A byte that is the value itself for two or
  more captured values, and for every other one the next of the bytes seen (up, or down), is now
  taken that way: the bytes seen are the times the headset knows, and anything above the top one
  is the top one. The report no longer says the table only covers the captured values.
* **Calibration points between captured voltages.** The battery was left unnamed because usb-rea
  only took captured voltages as points, and four of the app's points fall between them. Points
  can now sit between two captured values, as whole numbers. Of the fewest that give every
  percentage shown, round percentages (multiples of 10, then 5) and captured voltages are taken
  first, and a point sits in the middle of the places in its gap that work. Five of the seven
  points are the reference's own; 3665 is one off from 3664.
* **Unavailable below the lowest point.** The `seen battery unavailable` markers made the battery a
  name seen both as a number and as a word, and it was left unnamed; without them the driver said
  0 for any voltage below the curve. One word where the app usually shows a number is now set
  apart: the number is named from the other markers, and since every voltage seen as unavailable
  (3250 to 3300) is below every voltage seen with a percentage, the reading gets that cut. The
  driver returns None below 3310.

## Limits

* Where a point lies between two captured voltages, its exact place is a guess (3665 for 3664),
  so the battery can be one off near it. Voltages captured closer together around the steps pin
  the points down. The cut for unavailable is the lowest voltage the app showed a percentage for;
  with the capture's 10 mV steps the real one could be anywhere from 3301 to 3310.
* The times the headset knows are the bytes the capture saw. A time it knows but the capture
  never sent (as itself or moved) is missing from the list, and the driver moves past it.
* Byte 2 of a reply is `ff` while the headset is off; the capture only has the headset on.
