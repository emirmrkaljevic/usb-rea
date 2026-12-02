# Case study: Thermalright LCD, ALi 480x480 HID (0418:5304)

**Honesty note.** This is not a capture from my own hardware. The packets were built exactly the way
[linux-thermalright-lcd-control](https://github.com/rejeb/linux-thermalright-lcd-control) (Apache-2.0,
by Rejeb Ben Rejeb) builds them at commit
[`e249ed9`](https://github.com/rejeb/linux-thermalright-lcd-control/tree/e249ed9f33b17be91e784eb6bf756614dd487eab),
from these files in `src/thermalright_lcd_control/device_controller/display/`:

* [`hid_devices.py`](https://github.com/rejeb/linux-thermalright-lcd-control/blob/e249ed9f33b17be91e784eb6bf756614dd487eab/src/thermalright_lcd_control/device_controller/display/hid_devices.py),
  `DisplayDevice04185304`: 480x480, 512-byte chunks, the frame header.
* [`display_device.py`](https://github.com/rejeb/linux-thermalright-lcd-control/blob/e249ed9f33b17be91e784eb6bf756614dd487eab/src/thermalright_lcd_control/device_controller/display/display_device.py):
  header + pixels, cut into chunks.
* [`image_encoder.py`](https://github.com/rejeb/linux-thermalright-lcd-control/blob/e249ed9f33b17be91e784eb6bf756614dd487eab/src/thermalright_lcd_control/device_controller/display/image_encoder.py),
  `encode_rgb565_le_columns()`: the pixel format.
* [`device_probe.py`](https://github.com/rejeb/linux-thermalright-lcd-control/blob/e249ed9f33b17be91e784eb6bf756614dd487eab/src/thermalright_lcd_control/device_controller/display/device_probe.py),
  `_T3_INIT` and `parse_hid_t3_response()`: the F5-prefix handshake.

The code is copied into the test (the numpy encoder as a plain Python port, which a second test
checks against the original when numpy is installed), written to a usbmon pcap and given to usb-rea
with only the action labels. The whole run is a test in CI:
[`tests/test_case_thermalright_ali.py`](../../tests/test_case_thermalright_ali.py).

## The protocol, per the reference

* Handshake: one 1040-byte write, `f5 00 01 00 bc ff b6 c8`, 4 zero bytes, `00 04 00 00`, then 1024
  zero bytes. The reply is valid when byte 0 is `0x65` or `0x66` and it has at least 14 bytes.
* A frame is an 8-byte header, `struct.pack('<BBHHH', 0x69, 0x88, 480, 480, 0)` =
  `69 88 e0 01 e0 01 00 00`, then the picture as RGB565 little-endian. The picture is flipped top
  to bottom and sent column by column (`arr[::-1].transpose(1, 0, 2)`), and the last pixel of every
  column is set to 0.
* Header + pixels (460808 bytes) are cut into 512-byte chunks, the last one zero padded: 901 HID
  writes per frame, each with report id 0 in front (hidapi does not send it on the wire).
* There is no brightness or rotation command for this device. Rotation is done by turning the
  picture before it is encoded.

## The "capture"

Device descriptor `0418:5304`, the handshake on interrupt EP 0x01 and its reply on EP 0x81, then one
labelled action, `test card` (the picture from `usb-rea testcard`, shown upright), and four smooth
test pictures with no labels. The HID endpoint numbers are not part of the reference (hidapi picks
them). The reply is the shortest one `parse_hid_t3_response()` accepts (`65`, then zeros, as a
64-byte report).

## What usb-rea recovered vs. the reference

| Item | usb-rea output | Reference |
|---|---|---|
| handshake | step 1: the 1040-byte F5 request on interrupt EP 0x01, reply on EP 0x81, no checksum | `_T3_INIT`, `_run_hid()` |
| image stream | raw RGB565 little-endian, RGB, 480x480, 5 frames of 901 reports, 512 bytes each, the last one padded | `encode_rgb565_le_columns()`, chunk size 512, `_prepare_frame_packets()` |
| frame header | `69 88 ww ww hh hh 00 00` at the start of the first report, width and height as 16-bit little-endian from byte 2 | `struct.pack('<BBHHH', 0x69, 0x88, 480, 480, 0)` |
| scan order | column by column, left to right, each column bottom to top | `arr[::-1].transpose(1, 0, 2)` |
| commands | none | none for this device |

## Check on values that were never captured

The driver usb-rea generated was run against a mocked pyusb device:

* `open()` sends the 1040-byte F5 request, byte-identical to `_T3_INIT`.
* `send_image()` with an upright Pillow picture that was never captured turns it, cuts it and pads
  it the way the reference does: all 901 reports are byte-identical when the picture's top row is
  black. With a coloured top row, only those 480 pixels differ (see the limits).

## What this case study changed in usb-rea

Before v0.7.16, usb-rea found no image stream at all. It reported the test card frame as an action with 901
packets, the red reports of that frame as a background poll, and a `sum16` checksum in the
handshake reply that was only zeros. Four fixes came out of it:

* A command at the start of a frame whose last packet is zero padded is now found. The byte count
  no longer gives the command length, so usb-rea takes the bytes every frame starts with, within
  what the zero padding allows, and ends the command on a whole pixel.
* A per-packet header is no longer chosen when its bytes vary with no meaning (not constant, no
  count or index) and a command at the start of the frame explains the frames instead.
* The test card now gives the scan order: row or column first, and from which corner. The card has
  no symmetry, so only one of the eight orders reads it upright, and when a byte count fits two
  sizes (320x240 and 240x320) only one of them does. The generated `send_image()` turns an upright
  Pillow picture into that order.
* A handshake checksum is no longer claimed over bytes that are all zero.

## Limits found on the way

* The reference zeroes the last pixel of every column (the top row of the picture). The driver
  sends the pixel as it is, so on this screen it differs in those 480 pixels.
* The scan order is only known from a frame showing the test card upright. Without it, the report
  says nothing about the order and the driver sends pictures row by row, which this screen shows
  turned by 90 degrees. The test also runs without the card: the header still comes out right, but
  the scan and channel order stay unknown.
* With padded frames, the command length comes from the bytes the frames share. If every frame
  starts with the same pixels, the command may be read too long or too short.
* The driver checks the handshake reply against the captured one. A real unit that sends a serial
  number or other non-zero bytes in its reply fails that check (create the device with `handshake=False`, then
  call `open(check=False)`).
* Other sources describe this device differently. The same project's probe table maps a `0x65`
  reply to a 320x320 screen, and
  [thermalright-trcc-linux](https://github.com/Lexonight1/thermalright-trcc-linux) sends type 3
  frames with a 16-byte F5 header and reads an ack after each frame. This case study checks usb-rea
  against the `DisplayDevice04185304` code above, not against the hardware.
* No real hardware was used. A real capture may differ in report sizes, in how the 1040-byte
  handshake goes on the wire, and in extra HID class requests that this synthetic one does not have.

## Try it on your device

Have a Windows-only device? [Open a device request](https://github.com/emirmrkaljevic/usb-rea/discussions/1)
with a USBPcap capture and the list of what you clicked, and I will run it and publish the result.
