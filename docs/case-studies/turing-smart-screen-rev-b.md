# Case study: XuanFang / Turing Smart Screen 3.5" revision B (1a86:5722)

**Honesty note.** This is not a capture from my own hardware. The packets were built the way
turing-smart-screen-python builds them in
[library/lcd/lcd_comm_rev_b.py](https://github.com/mathoudebine/turing-smart-screen-python/blob/36ebc0a87729d7142bde2d3147e6fad5414bd75f/library/lcd/lcd_comm_rev_b.py),
with pixel conversion checked against
[library/lcd/serialize.py](https://github.com/mathoudebine/turing-smart-screen-python/blob/36ebc0a87729d7142bde2d3147e6fad5414bd75f/library/lcd/serialize.py).
Unlike [revision A](turing-smart-screen.md), which uses the same USB ID, revision B surrounds each
command payload with a repeated command byte and sends RGB565 pixels with the high byte first.
This case models the flagship sub-revision A12. The whole run is a test in CI:
[tests/test_case_turing_rev_b.py](../../tests/test_case_turing_rev_b.py).

## The protocol, per the reference

Every command is 10 bytes: the command byte, eight payload bytes padded with zeros, and the command
byte again. The screen is a USB CDC serial device, so all writes share one bulk OUT endpoint.

* HELLO (`0xca`): `HELLO` in bytes 1 to 5. The screen echoes it and reports its version in bytes 6 and 7.
* Brightness (`0xce`): byte 1 = `int(level / 100 * 255)` on sub-revisions A11 and A12.
* Orientation (`0xcb`): portrait (0) and reverse portrait (1) send 0; landscape (2) and reverse
  landscape (3) send 1. The host software rotates the image for the reverse orientations.
* Backplate LED color (`0xcd`): red, green and blue in bytes 1 to 3, on flagship screens only.
* Bitmap (`0xcc`): x0, y0, x1, y1 as four 16-bit big-endian values, followed by RGB565 big-endian
  pixels in chunks of display width * 8 bytes (2560 in portrait).

## The "capture"

HELLO and its reply come first. Then labelled actions set brightness to 100%, 75%, 50%, 25%, 10%,
0% and 60%, select each of the four orientations twice, and send six LED colors. After them, without
labels, three full 320x480 frames and six partial redraws at different positions. The capture is
analyzed twice: one bulk transfer per serial write, and image writes split into 64-byte transfers.

## What usb-rea recovered vs. the reference

| Part | usb-rea output |
|---|---|
| HELLO | Initial handshake `ca 48 45 4c 4c 4f 00 00 00 ca` and the screen's reply |
| brightness | Byte 1 = `round(value * 2.55 + -0.5)`, equivalent to truncating `level / 100 * 255` |
| orientation | Lookup of four captured orientations: 0 and 1 send 0, 2 and 3 send 1 |
| color | Bytes 1, 2 and 3 carry red, green and blue directly |
| image stream | 320x480 raw RGB565 big-endian, nine frames, six of them partial; command `cc xx xx yy yy ex ex ey ey cc` |

## Check on values that were never captured

The command model matches the reference for every brightness level from 0 to 100, for all four
orientations and for LED colors that were not captured. The generated driver was run against a mocked
pyusb device. It sends HELLO when opened, then brightness 33, orientation 3 and color (12, 34, 56).
A 50x33 image at (7, 301), a full frame, and a Pillow image with pure red, green and blue pixels
are byte-identical to the reference, with both transfer sizes.

## What this case study changed in usb-rea

usb-rea previously described the orientation byte as `round(value * 0.4)`. Rounding happened to
give the right byte for orientations 0 to 3, but orientation 4 would have sent the new code 2.
When at least four consecutive settings select between two values, and each value is used by at
least two settings, usb-rea now records a lookup table and does not invent codes for unknown settings.

## Limits found on the way

* The basic sub-revisions A01 and A02 only turn the backlight on or off: brightness 0 sends 1, and
  any other brightness sends 0. They are not captured here. Only the A02 and A12 flagship screens
  support backplate LEDs.
* The generated driver checks for the HELLO reply recorded in the capture. A screen reporting a
  different version returns a different reply.
* The driver sends the orientation code only. For reverse portrait and reverse landscape, rotate
  and reposition the image before sending it, as the reference does.
* The channel order of raw pixels cannot be determined from pixels alone; this capture did not
  include a test card.
* Clearing the screen, which draws a full white image, and the asynchronous serial queue are not
  included. No real hardware was used.

## Try it on your device

Have a Windows-only device? [Open a device request](https://github.com/emirmrkaljevic/usb-rea/discussions/1)
with a USBPcap capture and the list of what you clicked, and I will run it and publish the result.
