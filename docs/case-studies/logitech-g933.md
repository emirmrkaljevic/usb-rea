# Case study: Logitech G933 (046d:0a5b) and the G633 family

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
G633/G635/G733/G933/G935 device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl)
(GPL-3.0, by Denis Arnst and contributors) at commit
[`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a),
in [`lib/devices/logitech_g633_g933_935.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/logitech_g633_g933_935.hpp),
with the shared HID++ code in
[`lib/devices/protocols/hidpp_protocol.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/protocols/hidpp_protocol.hpp)
and the constants in
[`lib/devices/logitech.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/logitech.hpp).
No code was copied; the test builds the same bytes from the description below. Here each message
goes out as interrupt OUT on endpoint 0x04 and the battery reply comes on interrupt IN endpoint
0x84. That transport is my assumption, not part of the reference.

The whole run is a test in CI: [`tests/test_case_g933.py`](../../tests/test_case_g933.py).

## The protocol, per the reference

Every write is a 20-byte HID++ long message: `11 ff`, the feature bytes, zero padded.

* Sidetone: `11 ff 07 1a <level>`. The app level 0 to 128 is sent as it is, but never above 100.
* Lights: two messages, `11 ff 04 3c <zone> <mode> 00 b6 ff 0f a0 00 64`, first for the side
  strips (zone 1), then for the logo (zone 0). Mode 2 is breathing (on), 0 is off.
* Battery: the query `11 ff 08 0a`. Reply bytes 4 and 5 are the battery voltage in millivolts,
  big-endian, and byte 6 is the state: `01` discharging, `03` charging. HeadsetControl turns the
  voltage into a percentage through eight calibration points (100 at 4100 mV, 80 at 3950, 60 at
  3850, 40 at 3750, 20 at 3650, 10 at 3500, 5 at 3300, 0 at 3150), straight between two points with
  the fraction dropped.
* A reply with byte 2 = `ff` means the headset is off (the HID++ error message), and the battery
  is unavailable. The reference only checks byte 2; the rest of that message in the test
  (`11 ff ff 08 0a`, then zeros) is my assumption. A second run gives each of the eight error
  replies other bytes after byte 2 (other error codes, other feature bytes, zeros) and gets the
  same result, and its driver also reads error replies with codes it never saw as the headset
  being off.

## The "capture"

Sidetone at twelve levels from 0 to 128 (100, 110, 120 and 128 among them, which all send 100),
lights on, off and on again, while the app asks for the battery once a second. Over a slow
discharge from 4150 to 3150 mV, markers note the battery percentage the app showed (every 25 mV)
and whether it said charging. For eight polls in the middle the headset is off: the replies are
the error message and the markers say `seen battery unavailable`. The discharge then goes on down
to 3000 mV, where the replies are normal ones but the app shows the battery as unavailable too
(six more `seen battery unavailable` markers).

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | `11 ff 07 1a` and `min(round(value * 1 + 0), 100)` |
| `lights` | two messages, `11 ff 04 3c 01` then `11 ff 04 3c 00`, each with mode `round(value * 2 + 0)` |
| battery | a background poll; replies with byte 2 = `ff` are another message (battery unavailable); reply bytes 4 and 5 `u16be battery` through the points `3150 → 0, 3300 → 5, 3500 → 10, 3650 → 20, 3950 → 80, 4100 → 100`, unavailable below 3150; byte 6 bit 1 `charging` |

The generated driver sends exactly the bytes HeadsetControl builds for every sidetone level (and
sends 100 for anything above), both light states, and reads the same battery percentage as
HeadsetControl for every voltage from 3150 to 4300 mV, plus the charging flag, None for the
battery below 3150 mV (HeadsetControl says unavailable there), and None for both when the headset
is off. The points 3750 and 3850 are not needed: 3650 to 3950 is one straight stretch of 20 percent per 100 mV.

## What it fixed

* **A capped level taken for a poll.** Sidetone 100, 110, 120 and 128 send the same message. The
  clicks were about a second apart, so the four copies looked like a poll at a steady pace and
  were set aside before the actions were diffed; those four actions had no data. With markers, a
  message that only shows up once each in several actions of one command, while the command's
  other actions send it with other bytes, now stays with the command.
* **A level sent as it is, then capped.** No line goes through 0 to 96 and 100 for 110 to 128, so
  the byte became a lookup of the twelve captured levels and the driver refused any other level.
  The level itself (a shift by zero) is now tried like the power-of-two steps of the
  [Arctis Nova 7](steelseries-arctis-nova-7.md), with the values at the top allowed to stop there,
  and the cap holds above the highest captured level too.
* **The high byte of the voltage named battery.** Byte 4 alone (0x0c to 0x10) took a line of one
  raw step per 33 percent, though the app showed 20 and 55 while it stayed 0x0e. A byte that holds
  one value while the app shows values far apart is no longer named after it.
* **A battery read through calibration points.** No formula fits a table of points, so the
  battery was left unnamed. usb-rea now takes the fewest captured points that give every
  percentage shown, each stretch between two points holding a captured value it gets right.

* **The headset-off message read as a battery reply.** The eight error replies were decoded with
  the others: byte 2 became a reading, bytes 4 and 5 held `0a 00`, and no curve fitted, so the
  battery was left unnamed. A word the app showed where it usually shows a number now points to
  the byte that marks those replies (byte 2 is `ff` in all eight, `08` in every other reply); they
  are set aside before the bytes are read, and the driver returns None for them.
* **Two reasons for one word.** With the capture going on below 3150 mV, `unavailable` was shown
  for the error replies and for normal replies with a voltage too low to read. The error message
  was only looked for in a byte that marks every reply shown with the word, so it was missed, and
  the driver read the eight error replies as battery replies. When no byte marks all of them, a
  byte that marks two or more of them (and never a reply shown with a number) is now taken; the
  rest keep the word, and the battery gets the cut below 3150 from them, as in the
  [G535](logitech-g535.md). Each `unavailable` marker now points to the reason found for it.

## Limits

* The cap is found from the captured levels: with nothing above 100 captured, the driver sends
  the level as it is up to 255.
* The battery is only right between captured values because the capture covers the whole range
  every 25 mV, which takes in all of HeadsetControl's points. A short capture gives points that
  are exact where it was taken and straight lines elsewhere.
* The cut is placed at the lowest voltage the app showed a number for (3150), which is where
  HeadsetControl puts it. A capture with a gap there only places it between the highest voltage
  seen as unavailable and the lowest seen with a number.
* The lights label is read as 1 and 0; the breathing timing bytes (`b6 ff 0f a0 00 64`) stay
  constant because the reference never changes them.
