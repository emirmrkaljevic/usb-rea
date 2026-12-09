# Case study: HyperX Cloud Alpha Wireless (03f0:098d)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
HyperX Cloud Alpha Wireless device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl)
(GPL-3.0, by Denis Arnst and contributors) at commit
[`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a),
in [`lib/devices/hyperx_cloud_alpha_wireless.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/hyperx_cloud_alpha_wireless.hpp).
No code was copied; the test builds the same bytes from the description below. HeadsetControl
only says it writes HID output reports and reads byte 3 of each reply. Here the writes are
interrupt OUT on endpoint 0x04, the replies come on interrupt IN endpoint 0x84, and a reply
starts with the same three bytes as its query (`21 bb <command>`). Those three reply bytes are my
assumption, not part of the reference.

The headset uses HP's vendor ID (`03f0`); HP owns the HyperX brand.

The whole run is a test in CI: [`tests/test_case_cloud_alpha_wireless.py`](../../tests/test_case_cloud_alpha_wireless.py).

## The protocol, per the reference

Every message is a 31-byte HID output report `21 bb <command> [<value>]`, zero padded.

* Sidetone: for level 0 the app sends only `21 bb 10 00` (sidetone off). For any other level it
  sends `21 bb 10 01` (sidetone on) and then `21 bb 11 <level>`, level 1 to 128.
* Inactive time: `21 bb 12 <minutes>`.
* Voice prompts: `21 bb 13 <01 on, 00 off>`.
* Battery: three queries in a row, each answered before the next goes out. `21 bb 03` asks
  whether the headset is connected (byte 3 of the reply is 01 when it is not), `21 bb 0c` whether
  it is charging (01 when it is), and `21 bb 0b` for the level (byte 3 is the percentage).

## The "capture"

Sidetone at ten levels (0, 8, 16, 32, 50, 64, 96, 100, 120 and 128), inactive time at six values,
voice prompts on and off. Meanwhile the app runs the three battery queries back to back once a
second, and nine `seen battery <n>` markers note the percentage it showed.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | two packets. Byte 3 of the first is an on flag (`0x01 if value != 0, else 0x00`), the second carries the level as a plain byte. The report notes that for 0 the app sent only the first packet, and the driver does the same |
| `inactive time` | `21 bb 12` and the minutes as a plain byte |
| `voice prompts` | `21 bb 13` and 0 or 1, two samples so 60 % confidence |
| battery | three background polls (`21 bb 03`, `21 bb 0c`, `21 bb 0b`), each with its own reply; reply byte 2 repeats the query's command byte, byte 3 of the `0b` reply is named `battery` from the markers |

The generated driver sends exactly the bytes HeadsetControl builds for all 129 sidetone levels,
including the single "off" packet for 0, and `query_poll_3()` reads the battery percentage.

## What it fixed

* **A poll cycle of several queries.** The app asks three questions back to back, 20 ms apart,
  once a second. usb-rea only counted a repeated message as a background poll when it was mostly
  sent on its own, and each of these three always had the other two close by, so none of them was
  a poll. Worse, their replies (one every 20 ms, then a pause of almost a second) were taken for a
  status report stream "about every 20 ms with no query before it", and the battery was named
  there. Queries that repeat at the same rhythm now count as one poll cycle, and a stream with
  long pauses between short bursts is no longer a status report stream.
* **An "off" that sends fewer packets.** Sidetone 0 sends one packet instead of two. usb-rea
  ignored that action as "differently shaped", so the on flag in the first packet looked like a
  constant `0x01`, and the driver sent "on" plus a level packet of 0 for sidetone 0. When the
  value 0 sends only the start of the usual transaction, those packets now join the fit, and the
  report and the driver skip the later packets for 0.

## Limits

* The connected and charging replies were constant in this capture (connected, not charging),
  so usb-rea reports their byte 3 as a constant. Capture once with the headset off and once while
  it charges to see those bytes change.
* Only the value 0 may shorten a transaction. An action that sends fewer packets for some other
  value is still ignored, with a note.
