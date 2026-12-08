# Case study: Corsair Void Wireless (1b1c:1b27)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Corsair Void device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl) (GPL-3.0, by
Denis Arnst and contributors) at commit
[`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a),
in [`lib/devices/corsair_void_rich.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/corsair_void_rich.hpp)
and [`lib/devices/corsair_device.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/corsair_device.hpp).
No code was copied; the test builds the same bytes from the description below. HeadsetControl does
not say whether those writes are interrupt OUT or SET_REPORT; here the sidetone is a SET_REPORT
feature report (report id 0xff, interface 0) and the other writes are interrupt OUT on endpoint
0x03. The battery reply comes on interrupt IN endpoint 0x83.

The Linux kernel lists `1b1c:1b27` as a Corsair Void Wireless device. HeadsetControl's
`CorsairVoidRich` class lists 18 product IDs, so the same bytes may apply to more of the Void
family, but I only put this one ID in the lookup.

The whole run is a test in CI: [`tests/test_case_corsair_void.py`](../../tests/test_case_corsair_void.py).

## The protocol, per the reference

* Sidetone: a 64-byte HID feature report `ff 0b 00 ff 04 0e ff 05 01 04 00 <mapped>`, zero padded.
  The app level 0 to 128 is mapped to the device range 200 to 255 with integer maths,
  `200 + level * 55 // 128`.
* Lights: `c8 <00 or 01> 00`. The logic is inverted: `0x00` is on and `0x01` is off.
* Notification sound: `ca 02 <sound id>`, sound id 0 or 1.
* Battery: the request `c9 64` gets a 5-byte reply `64 00 <level> b1 <status>`. Byte 2 holds the
  percentage in bits 0-6 and a microphone-up flag in bit 7. Byte 4 is the status: 1 normal, 2 low,
  4 or 5 charging, 0 disconnected.

## The "capture"

Sidetone at ten levels (0, 8, 16, 32, 50, 64, 96, 100, 120 and 128), lights on and off, and the
two notification sounds. Meanwhile the app asks for the battery once a second, and seven
`seen battery <n>` markers note what it showed. Some of those replies have the microphone-up bit
set, so the battery byte is 128 higher than the percentage the app showed.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | the 64-byte feature report, with the level in the low 6 bits of byte 11. The top two bits of that byte are always set, so the report writes `bits[0:6] = round(value * 0.429688 + 7.5)`, which is `level * 55 // 128 + 8` |
| `lights` | `c8`, byte 1 `round(value * -1 + 1)`, two samples so 60 % confidence |
| `notification sound` | `ca 02` and the sound id as a plain byte |
| battery poll | `c9 64` every second, kept apart from the commands; bits 0-6 of reply byte 2 named `battery` from the markers |

The generated driver sends exactly the bytes HeadsetControl builds for all 129 sidetone levels
(119 of them never captured), both light states and both notification sounds, and it reads the
battery from the low 7 bits of the poll reply even when the microphone-up bit is set.

## What it fixed

* **A reading in seven bits.** The battery byte is the percentage with a flag in bit 7. The whole
  byte is sometimes 128 higher than the percentage the app showed, so no whole-byte reading
  matched the `seen battery` markers. A number in the low 7 bits (or the high 7 bits) of an
  unnamed byte reading is now a candidate when the bit outside those seven bits changes between
  replies. The report names `bits[0:7] battery` and notes that bit 7 also changes.
