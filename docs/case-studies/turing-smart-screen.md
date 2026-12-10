# Case study: Turing Smart Screen 3.5" revision A (1a86:5722)

**Honesty note.** This is not a capture from my own hardware. The packets were built exactly the way
turing-smart-screen-python builds them in
[`library/lcd/lcd_comm_rev_a.py`](https://github.com/mathoudebine/turing-smart-screen-python/blob/3f9fbeacf6dd43ddc1c20903c457c56939815541/library/lcd/lcd_comm_rev_a.py)
(the code is copied into the test, not reimplemented from a description), written to a usbmon pcap
and given to usb-rea with only the action labels. The screen is a USB CDC serial device (WCH bridge,
VID:PID `1a86:5722`, the ID that file auto-detects), so every message goes on one bulk OUT endpoint.
The whole run is a test in CI:
[`tests/test_case_turing_smart_screen.py`](../../tests/test_case_turing_smart_screen.py).

## The protocol, per the reference

`SendCommand(cmd, x, y, ex, ey)` sends 6 bytes: x, y, ex, ey as four 10-bit fields packed
big-endian into bytes 0 to 4 (`x >> 2`, `(x & 3) << 6 | y >> 4`, ...), then the command byte.

* `SetBrightness(level)`: command 110, `x = int(255 - level / 100 * 255)` (0 is the brightest).
* `ScreenOff()` / `ScreenOn()`: commands 108 / 109.
* `SetOrientation(o)`: 16 bytes, command 121, byte 6 = `o + 100`, then width and height (16-bit big-endian).
* `Clear()`: orientation portrait, command 102, orientation again.
* `DisplayPILImage()`: command 197 with x0, y0, x1, y1, then RGB565 little-endian pixels written in
  chunks of display width * 8 bytes (2560 in portrait).

## The "capture"

Labelled actions: `brightness 100%`, `75%`, `50%`, `25%`, `10%`, `0%`, `60%`; `orientation 0`, `2`,
`1`, `3`, `0`, `2`; `screen off` / `screen on` three times; `clear` three times. After them, with no
labels, three full 320x480 frames and six 120x40 partial redraws. The stream is run twice: one bulk
transfer per serial write, and split into 64-byte transfers.

## What usb-rea recovered vs. the reference

| Command | usb-rea output | Reference |
|---|---|---|
| brightness | byte 5 const `0x6e`; bytes 0-1 as a big-endian u16, `bits[6:14] = round(value * -2.55 + 254.5)` | `x = int(255 - level / 100 * 255)` in the 10-bit x field |
| screen | byte 5, bit 0 = on/off (`0x6c` / `0x6d`) | `SCREEN_OFF = 108`, `SCREEN_ON = 109` |
| clear | 3-packet transaction: orientation, `00 00 00 00 00 66`, orientation | `Clear()` |
| orientation | byte 5 const `0x79`, byte 6 bits 0-1 = value (const bits `0x64`), bytes 8 and 10 a lookup per orientation | `orientation + 100`, then width and height |
| image stream | raw RGB565 little-endian, 320x480, 9 frames (6 partial), command `rr rr rr rr rr c5` with x0, y0, x1, y1 as four 10-bit fields from byte 0 | `DISPLAY_BITMAP = 197`, `SendCommand(197, x0, y0, x1, y1)` |

The brightness field is the 10-bit x field. Brightness only uses 0 to 255, so x's top two bits never
change and usb-rea reports the 8 bits that do (bits 6 to 13 of bytes 0-1 read big-endian, which are
x bits 0 to 7). The bias of 254.5 instead of 255 is how usb-rea writes the reference's `int()`
truncation: `round(v - 0.5)` is `floor(v)`.

## Check on values that were never captured

The driver usb-rea generated was run against a mocked pyusb device:

* `set_brightness(33)` sends `2a 80 00 00 00 6e` (x = 170), and the command model matches the
  reference for every level from 0 to 100, not only the seven captured.
* `send_image()` for a region never drawn in the capture (50x33 at 7, 301) sends
  `01 d2 d0 e1 4d c5` and then the pixels in 2560-byte chunks, byte-identical to `DisplayPILImage()`.
  A full frame is byte-identical too.
* In tshark, the generated Wireshark dissector labels every brightness packet with the captured level
  and every screen packet with 0 or 1.

## What this case study changed in usb-rea

Before v0.7.15, usb-rea read the brightness command as an 8-bit value in byte 0 plus one byte it
could not explain, and its encoding was wrong for 85 of the 101 levels. Three fixes came out of it:

* A number packed across a byte boundary at a bit shift (the rest of both bytes zero) is now found
  as a bitfield in a 16-bit little- or big-endian span. Before, only bitfields next to non-zero
  constant bits were found.
* A vendor app that truncates (`int(x)`) instead of rounding is now matched exactly when there are
  at least 5 samples. Rounding alone was off by one on 50 of the 101 levels.
* The Wireshark dissector now checks the fixed bits beside a bitfield. Before, the 6-byte CLEAR
  packet (`... 66`) was labelled `screen 0`, since only byte 5 differs and that byte held the
  on/off bit.

## Limits found on the way

* Orientation: bytes 8 and 10 (low bytes of width and height) swap between 320 and 480 with the
  orientation. That is a value-to-byte map that is not one-to-one, which usb-rea did not model
  before v0.7.22, so it reported them as unknown and the generated `set_orientation()` got them
  wrong. They are now lookups of the four orientations, and the driver matches the reference for
  each of them.
* The driver sends image data in the chunk size it saw (2560 bytes, portrait). The reference uses
  display width * 8, so in landscape it writes 3840-byte chunks. The pixel bytes are the same; only
  the split differs.
* The `HELLO` sub-revision query and its 6-byte reply, and `RESET`, are not part of this case study.
* No real hardware was used. A real capture may differ in transfer sizes or extra CDC control
  requests (SET_LINE_CODING) that this synthetic one does not have.

## Try it on your device

Have a Windows-only device? [Open a device request](https://github.com/emirmrkaljevic/usb-rea/discussions/1)
with a USBPcap capture and the list of what you clicked, and I will run it and publish the result.
