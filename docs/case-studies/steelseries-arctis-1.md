# Case study: SteelSeries Arctis 1 Wireless (1038:12b3), Arctis 7P and 7X

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Arctis 1/7X/7P device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl) (GPL-3.0,
by Denis Arnst and contributors) at commit
[`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a),
in [`lib/devices/steelseries_arctis_1.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/steelseries_arctis_1.hpp),
with the shared SteelSeries code in
[`lib/devices/protocols/steelseries_protocol.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/protocols/steelseries_protocol.hpp).
No code was copied; the test builds the same bytes from the description below. HeadsetControl
does not say how the host writes these reports; here they are SET_REPORT control transfers to
interface 3, and the battery reply comes on interrupt IN endpoint 0x84.

HeadsetControl drives `1038:12b3` (Arctis 1 Wireless), `1038:12b6` (Arctis 1 Wireless for Xbox),
`1038:12d7` (Arctis 7X) and `1038:12d5` (Arctis 7P) with this one class. The whole run is a test in
CI: [`tests/test_case_arctis1.py`](../../tests/test_case_arctis1.py).

## The protocol, per the reference

* Every setting is a 31-byte HID output report with report id `06`, zero padded, followed by the
  save report `06 09`, also padded to 31 bytes. This part is the same as the
  [Arctis 7](steelseries-arctis-7.md).
* Sidetone: the app level 0 to 128 is mapped to the device range 0 to 18 with integer maths,
  `level * 18 // 128`. A level above 0 sends `06 35 01 00 <mapped>`, level 0 sends `06 35` (off).
* Inactive time: `06 53 <minutes>`. Anything above 90 is sent as 90.
* Battery: the query `06 12` (2 bytes, not padded) gets an 8-byte reply with the percentage in
  byte 3 and a status in byte 2; `01` there means the headset is offline.

Not in the reference, so my assumption: the reply starts with the query bytes `06 12`, byte 2 is
`00` while the headset is on, and the battery byte is `00` while it is off.

## The "capture"

Sidetone at ten levels from 0 to 128, inactive time at eight values (120 and 255 among them, which
both send 90), each followed by the save report 20 ms later. Meanwhile the app asks for the battery
once a second, and `seen battery <n>` markers note what it showed. For five polls the headset is
off: the replies carry `01` in byte 2 and the markers say `seen battery unavailable`.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | `06 35`, byte 2 `0x01 if value != 0, else 0x00 (on flag)`, byte 4 `round(level * 0.140625 - 0.5)` (= `level * 18 // 128`), then the save report |
| `inactive time` | `06 53` and `min(minutes, 90)`, then the save report |
| battery poll | `06 12` every second, kept apart from the commands; replies with byte 2 = `01` are another message (battery unavailable); reply byte 3 named `battery = raw` from the markers |

The generated driver sends exactly the bytes HeadsetControl builds, save report included, for all
129 sidetone levels and every inactive time from 0 to 255, reads the battery from the poll reply,
and returns None for it (with `"absent": "battery unavailable"`) when the headset is off.

## What it showed

Nothing new had to be fixed for this headset: the save report, the on flag and the integer map
came from the Arctis 7, the cap from the [G933](logitech-g933.md), and the offline reply is found
the same way as the G933 error message, though here it is a status byte (`01`) and not an error
message. It is a check that those fixes hold on a device they were not written for.

## Limits

* The reply bytes outside the battery and the status byte are my assumption. If the real headset
  sends a byte 2 other than `00` while it is on (or more than one value), the offline reply is only
  found while that byte has one other value.
* The cap is found from the captured values: with nothing above 90 captured, the driver sends the
  minutes as they are up to 255.
* HeadsetControl reads a status of `ff` as charging, which this headset never sends, so charging
  was not tried.
