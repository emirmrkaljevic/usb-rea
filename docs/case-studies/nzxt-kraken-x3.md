# Case study: NZXT Kraken X53/X63/X73 (1e71:2007)

**Honesty note.** This is not a capture from my own hardware. The packets were written from what
[liquidctl](https://github.com/liquidctl/liquidctl) (GPL-3.0-or-later, by Tom Frey, Jonas Malaco,
Shady Nawara and contributors) sends to this cooler at commit
[`292dc56`](https://github.com/liquidctl/liquidctl/tree/292dc561361cfbc0cdee155c26662131fe160989),
in [`liquidctl/driver/kraken3.py`](https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/kraken3.py)
(`KrakenX3`). No liquidctl code is copied: the test builds the same bytes with its own few lines.
The status reports are modelled on `X3_SAMPLE_STATUS` in liquidctl's
[`tests/test_kraken3.py`](https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/tests/test_kraken3.py),
a report a user shared in liquidctl issue #160, with seven bytes that look like an ASCII unit id
replaced by a placeholder.

The packets are written to a usbmon pcap and given to usb-rea with only the action labels and a few
`seen` markers (what the vendor app would show). The whole run is a test in CI:
[`tests/test_case_kraken_x3.py`](../../tests/test_case_kraken_x3.py).

## The protocol, per the reference

* Every write is padded with zeros to 64 bytes (`_write`).
* `initialize()` sends `10 01` (firmware info), `20 03` (lighting info), `70 02 01 b8 01` (status
  every 0.5 s) and `70 01`, then reads replies starting `11 01` and `21 03`.
* `set_fixed_speed('pump', duty)` writes a duty curve: `72 01 00 00`, then 40 duty values, one per
  liquid temperature from 20 to 59 C. A fixed duty is the profile `[(0, duty), (58, duty)]`, and
  `normalize_profile()` adds a `(59, 100)` failsafe, so the first 39 values are the duty and the
  last one is always 100. The pump is clamped to 20..100.
* `set_color('ring', 'fixed', [(r, g, b)])` writes `2a 04 02 02 00 32 00`, the colour as
  `g r b` (`[[g, r, b] for [r, g, b] in colors]`), 15 empty colours, then `00` (direction),
  `01` (colour count), `00`, `08` (the ring's static value) and `03` (LED size).
* The cooler sends status reports by itself. `_get_status_directly()` reads the next one: liquid
  temperature = `msg[15] + msg[16] / 10`, pump speed = `msg[18] << 8 | msg[17]`, pump duty =
  `msg[19]`.

## The "capture"

Device descriptor `1e71:2007`, the four `initialize()` writes on interrupt EP 0x01 with the two
replies on EP 0x81 (prefix and channel count only, as in liquidctl's test mock), then 7 labelled
`pump <duty>` actions and 5 `ring color <r> <g> <b>` actions. All the while the cooler sends a
status report every 0.5 s on EP 0x81, with temperature, pump rpm and pump duty drifting on their
own, and 10 markers such as `seen temp 32.2, pump rpm 1761, pump duty 53`. The endpoint numbers
are not part of the reference (hidapi picks them).

## What usb-rea recovered vs. the reference

| Item | usb-rea output | Reference |
|---|---|---|
| status reports | "Status report 1 (sent by the device on its own)": interrupt EP 0x81, 64 bytes, about every 500 ms, no query; 64 of 64 bytes explained | the device pushes them; `_get_status_directly()` |
| liquid temperature | `temp = byte 15 + byte 16 / 10` | `msg[15] + msg[16] / 10` |
| pump speed | bytes 17-18 `u16le pump rpm = raw` | `msg[18] << 8 \| msg[17]` |
| pump duty (report) | byte 19 `u8 pump duty = raw` | `msg[19]` |
| pump duty curve | `72 01 00 00`, bytes 4-42 each `round(value * 1 + 0)`, byte 43 `0x64`, rest zero | 39 copies of the duty, then the failsafe 100 |
| ring colour | `2a 04 02 02 00 32 00`, byte 7 = green, byte 8 = red, byte 9 = blue, bytes 56/58/59 = `01`/`08`/`03` | `g r b`, colour count 1, static value 8, LED size 3 |

## Check on values that were never captured

The driver usb-rea generated was run against a mocked pyusb device:

* `set_pump(45)` writes the packet `set_fixed_speed('pump', 45)` writes, and the inferred command
  encodes duties 20, 37, 55 and 99 (none of them captured) byte-identical to it too.
* `set_ring_color(200, 10, 90)` writes the same packet as `set_color('ring', 'fixed', [(200, 10, 90)])`.
* `read_status_report_1()` skips a firmware info message that arrives first on the endpoint and
  decodes a report with values that were never in the capture: `{"temp": 41.7, "pump_rpm": 2380,
  "pump_duty": 64, "ok": True, ...}`.

## What this case study changed in usb-rea

Before v0.7.17, usb-rea had no idea that a device can talk without being asked. Each command took
the next status report as its "reply", so the 40 reports were split into a "reply to `pump`" and a
"reply to `ring color`" with 5 to 7 samples each, the temperature matched nothing, and the
`ring color` part even got a nonsense `pump duty = (raw - 106) / -1`. The duty curve came out as
alternating values and `sum8`/`xor8` checksums. Three fixes came out of it:

* Status reports: same-shape IN transfers that come at a steady rhythm, with no host message just
  before them, are set aside as one stream before replies are paired, and decoded together. The
  driver gets `read_status_report_<n>()`.
* A value shown with decimals is also tried as a whole-number byte plus a tenths (or hundredths)
  byte, and must then match every digit the app showed. Before, byte 15 alone was within one unit
  of the temperature and would have taken the name, losing the tenths. A 16-bit reading is now
  also found when the bytes were first grouped the other way (16-17 instead of 17-18).
* One value written to several bytes is no longer read as checksums (a sum or xor over one byte
  and zeros fits it by accident) or as a 32-bit number with a scale of 16843009. Each byte is the
  value, and the report shows the run as one row.

## Limits found on the way

* Only a fixed duty is covered. A real temperature curve has a different duty per step; usb-rea
  would need one label value per step to fit that, which a vendor app does not give you.
* The failsafe byte is always 100 in the capture, so it is a constant. That is right for a fixed
  duty, but usb-rea cannot know that it is the 59 C step of the same curve.
* Byte 20 of the report (after the pump duty) is kept at the sample's value. The reference does
  not read it for this model, and usb-rea reports it as a constant.
* The handshake replies are paired by order. usb-rea lists the `11 01` reply under the last
  `initialize()` write, and the driver replays the four writes; a real unit's firmware version
  bytes will differ from the capture, so open it with `check=False`.
* Status reports need at least 8 reports at a steady rhythm. A device that reports only on change
  is not covered.
* No real hardware was used. A real capture may have other messages on the IN endpoint between
  reports, or a different report rate after the app changes it.

## Try it on your device

Have a Windows-only device? [Open a device request](https://github.com/emirmrkaljevic/usb-rea/discussions/1)
with a USBPcap capture and the list of what you clicked, and I will run it and publish the result.
