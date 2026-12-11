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
  voltage into a percentage with a calibration curve.

## The "capture"

Sidetone at twelve levels from 0 to 128 (100, 110, 120 and 128 among them, which all send 100),
lights on, off and on again, while the app asks for the battery once a second. Markers note the
voltage and whether the app said charging.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | `11 ff 07 1a` and `min(round(value * 1 + 0), 100)` |
| `lights` | two messages, `11 ff 04 3c 01` then `11 ff 04 3c 00`, each with mode `round(value * 2 + 0)` |
| battery | a background poll, reply bytes 4 and 5 `u16be voltage = raw`, byte 6 bit 1 `charging` |

The generated driver sends exactly the bytes HeadsetControl builds for every sidetone level (and
sends 100 for anything above), both light states, and reads the voltage and the charging flag
from the battery reply.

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

## Limits

* The cap is found from the captured levels: with nothing above 100 captured, the driver sends
  the level as it is up to 255.
* The battery percentage is not named. HeadsetControl gets it from the voltage with a spline
  through eight calibration points, which is not a formula usb-rea fits, so the markers here note
  the voltage HeadsetControl also reports.
* Byte 2 of a reply is `ff` while the headset is off. The capture only has the headset on, so
  that byte is a constant here.
* The lights label is read as 1 and 0; the breathing timing bytes (`b6 ff 0f a0 00 64`) stay
  constant because the reference never changes them.
