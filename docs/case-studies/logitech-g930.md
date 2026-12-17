# Case study: Logitech G930 (046d:0a1f)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
G930 device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl) (GPL-3.0, by Denis
Arnst and contributors) at commit
[`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a),
in [`lib/devices/logitech_g930.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/logitech_g930.hpp),
which credits [g930-battery-percentage](https://github.com/Roliga/g930-battery-percentage) for the
battery. No code was copied; the test builds the same bytes from the description below.

The whole run is a test in CI: [`tests/test_case_g930.py`](../../tests/test_case_g930.py).

## The protocol, per the reference

The G930 is older than HID++. Everything goes through 64-byte HID feature reports with report id
`ff`, zero padded.

* Sidetone: `ff 0a 00 ff f4 10 05 da 8f f2 01 <level>`, the app level 0 to 128 as it is in byte 11.
* Battery: the app sends `ff 09 00 fd f4 10 05 b1 bf a0 04` as a feature report, then reads the
  feature report back three times, 100 ms apart, and takes byte 13 of the last read. That raw byte
  runs from 44 to 91, and `map()` turns it into a percentage: clamp to 44..91, then
  `(raw - 44) * 100 // 47` with the fraction dropped.

Not in the reference, so my assumption: the read carries the report id `ff` in byte 0, the raw
battery in byte 13 and zeros elsewhere, and the reports go to interface 0.

## The "capture"

Sidetone at ten levels from 0 to 128 as labelled actions. Meanwhile the app asks for the battery
about twice a second: the feature report write, then three reads 100 ms apart. `seen battery <n>`
markers after each poll note what the app showed, for 19 raw bytes from 95 down to 40, two of them
above 91 and two below 44.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | SET_REPORT Feature `ff`, `ff 0a 00 ff f4 10 05 da 8f f2 01` and the level in byte 11 |
| battery poll | `ff 09 00 fd f4 10 05 b1 bf a0 04` written as a feature report, its reply read back with GET_REPORT Feature `ff`; reply byte 13 named `battery = (raw - 44) * 100 // 47, held within 0..100` |

The generated driver sends exactly the bytes HeadsetControl builds for all 129 sidetone levels,
sends the battery request and then reads the report back, and gives the same percentage as
HeadsetControl for every raw byte from 0 to 255.

## What it fixed

* **The read after the request was its own reply.** The poll is a feature report write, so no IN
  transfer answers it; the battery comes in the GET_REPORT that follows. usb-rea decoded that read
  on its own, and the driver read the report without sending the request first. On a device that
  only fills the report after the request, that gives stale data or nothing. When every such read
  comes shortly after a copy of a background poll, the read is now the poll's reply: the driver
  sends the poll, then reads the report, and the report shows the read setup on the reply line.

The floor model and the clamp, both from the [Arctis 9](steelseries-arctis-9.md), held without
change for a different range (44..91 here).

## Limits

* The app reads the report three times and uses the last read; the driver reads once. If the real
  headset needs time before the battery byte is fresh, wait about 200 ms between the poll and the
  read in your own code.
* The bytes of the reply other than byte 13 are my assumption; on the real headset they may echo
  the request, which would only change constant bytes in the table.
* Battery only: HeadsetControl reads no charging state for this headset, so none was tried.
