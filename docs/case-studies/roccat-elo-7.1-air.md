# Case study: ROCCAT Elo 7.1 Air (1e7d:3a37)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Elo 7.1 Air device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl) (GPL-3.0, by Denis Arnst and contributors) at
commit [`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a), in
[`lib/devices/roccat_elo_7_1_air.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/roccat_elo_7_1_air.hpp).
No code was copied; the test builds the same bytes from the description below. Here each report
goes out as interrupt OUT on endpoint 0x04. That transport is my assumption, not part of the
reference.

The whole run is a test in CI: [`tests/test_case_elo71_air.py`](../../tests/test_case_elo71_air.py).

## The protocol, per the reference

Every write is a 64-byte HID report, zero padded. The headset does not take reports that come
too fast, so HeadsetControl waits 75 ms after each one.

* Inactive time: `a1 04 06 54 <seconds>`. The minutes (0 to 60, more is refused) times 60, as a
  big-endian 16-bit number in bytes 4 and 5. HeadsetControl reads a reply but does not say what is
  in it.
* Lights: four reports in a row. `ff 02`, then `ff 03 00 01 00 01`, then `ff 04 00 00 <r> <g> <b>`
  with all three `ff` for on and `00` for off, then `ff 01`. Only the third one changes between
  on and off; the reference itself says the meaning of the others is unknown.

## The "capture"

Inactive time at thirteen values from 0 to 60 minutes and lights on and off three times each,
clicked once a second. The app waits 75 ms after every report, so each lights change takes four
reports 75 ms apart.

## What usb-rea recovered

| Command | Result |
|---|---|
| `inactive time` | `a1 04 06 54` and `u16be round(value * 60)` in bytes 4 and 5 |
| `lights` | four reports in this order, `ff 02`, `ff 03 00 01 00 01`, `ff 04 00 00` with `value * 255` in bytes 4 to 6, `ff 01`, and a 75 ms wait before each of the last three |

The generated driver sends exactly the bytes HeadsetControl builds for every inactive time from 0
to 60 and for both light states, and sleeps 75 ms before each later lights report.

## What it fixed

* **The opening report of the lights was taken for a poll.** `ff 02` is the same in every lights
  change, and the app waits 75 ms before the next report, so nothing else was close to it. Clicked
  once a second, its copies looked like a lone poll every second, and the driver sent only three
  of the four reports. A message sent once in every action of one name, at the same place among
  several, and never outside those actions, is now a step of that command.
* **No pause between the reports.** The driver wrote the four lights reports back to back,
  faster than the headset takes them. When the app always pauses 50 ms or more before a later
  packet of an action, the shortest pause seen is now kept as a `wait`: the report notes it and
  the driver sleeps that long before the packet.

## Limits

* The driver only waits between the reports of one action. HeadsetControl also waits 75 ms after
  a single report, such as the inactive time; two calls right after each other in your own code
  need a pause of their own.
* The driver sends any inactive time the 16-bit field holds; HeadsetControl refuses more than 60
  minutes. The capture only shows that 60 works, not what the headset does with more.
* The reply to the inactive time is not described in the reference, so it is not in the capture,
  and the driver does not read it.
* Lights is on or off. The third report carries a colour, but the reference only ever sends white
  or nothing, so the capture cannot show whether other colours work.
