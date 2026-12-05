# Case study: SteelSeries Arctis 7 (1038:12ad)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Arctis 7 device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl) (GPL-3.0, by
Denis Arnst and contributors) at commit
[`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a),
in [`lib/devices/steelseries_arctis_7.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/steelseries_arctis_7.hpp)
and the helpers it uses in `lib/devices/protocols/steelseries_protocol.hpp` and
`lib/devices/device_utils.hpp`. No code was copied; the test builds the same bytes from the
description below. HeadsetControl does not say whether the host writes these reports as interrupt
OUT or as SET_REPORT; here they are SET_REPORT control transfers to interface 5, and the battery
reply comes on interrupt IN endpoint 0x84.

HeadsetControl drives `1038:1260` (Arctis 7), `1038:12ad` (Arctis 7 2019), `1038:1252` (Arctis
Pro 2019) and `1038:1280` (Arctis Pro GameDAC) with this one class, so the result should carry over
to those IDs. The whole run is a test in CI:
[`tests/test_case_arctis7.py`](../../tests/test_case_arctis7.py).

## The protocol, per the reference

* Every setting is a 31-byte HID output report with report id `06`, zero padded, and is followed
  by the save report `06 09`, also padded to 31 bytes.
* Sidetone: the app level 0 to 128 is mapped to the device range 0 to 18 with integer maths,
  `level * 18 // 128`. A level above 0 sends `06 35 01 00 <mapped>`, level 0 sends `06 35` (off).
* Inactive time: `06 51 <minutes>`, 0 to 90.
* Lights: `06 55 01 02` for on, `06 55 01 00` for off.
* Battery: the query `06 18` (2 bytes, not padded) gets an 8-byte reply with the percentage in
  byte 2.

## The "capture"

Sidetone at ten levels (0, 8, 16, 32, 50, 64, 96, 100, 120 and 128), inactive time at five values,
lights on and off, each followed by the save report 20 ms later. Meanwhile the app asks for the
battery once a second, between the settings, and six `seen battery <n>` markers note what it
showed. The labels are what you would type with `usb-rea mark`, for example `sidetone 64` and
`inactive time 30`.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | `06 35`, byte 2 `0x01 if value != 0, else 0x00 (on flag)`, byte 4 `round(level * 0.140625 - 0.5)` (= `level * 18 // 128`), then the save report |
| `inactive time` | `06 51` and the minutes as a plain byte, then the save report |
| `lights` | `06 55 01` and `value * 2` at byte 3 (two samples, so 60 % confidence), then the save report |
| battery poll | `06 18` every second, kept apart from the commands; reply byte 2 named `battery = raw` from the markers |

The generated driver sends exactly the bytes HeadsetControl builds, save report included, for all
129 sidetone levels (119 of them never captured), for unseen inactive times and for both light
states, and it reads the battery from the poll reply.

## What it fixed

* **The save report.** `06 09` is in every action, and a packet seen in 80 % of the actions was
  dropped as chatter. The driver never saved. A packet that always comes right after the action's
  own packet, with the same short delay, is now the last packet of each command.
* **Integer scaling.** The captured levels also fit `round(level * 0.14)`, which writes 17 instead
  of 16 for 120. With five or more distinct values, the line through the lowest and the highest
  captured value is now tried before slopes with more decimals, with a -0.5 bias when the fraction
  is dropped, and that gives `level * 18 // 128` exactly.
* **The on flag.** Byte 2 is `00` for 0 and `01` for every other level. That is not a one-to-one
  lookup, so it stayed unknown and the driver sent the captured `01` for level 0. A byte with one
  value for 0 and the same other value for three or more levels is now an on flag.
* **A poll after writes.** SET_REPORT writes get no reply, so the save report and the next battery
  query formed one run with a single reply, and such runs were skipped. The reply now goes to the
  query when it is closer to the query than the query is to the write before it.

## Limits found on the way

* The Wireshark dissector shows the middle of the levels that give a byte: 132 for `18`, which
  the app only sends for 128, and 4 for level 0.
* Lights were captured once each, so the 60 % confidence stays; a label with words (`lights on`)
  is read as 1 and 0.
* Chatmix was not tried. HeadsetControl reads two bytes between 191 and 255 and turns them into
  one level, which is not a single named reading.
