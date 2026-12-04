# Case study: NZXT Smart Device V2 (1e71:2006)

**Honesty note.** This is not a capture from my own hardware. The packets were written from what
[liquidctl](https://github.com/liquidctl/liquidctl) (GPL-3.0-or-later, by Jonas Malaco, CaseySJ and
contributors) sends to this fan and RGB controller at commit
[`292dc56`](https://github.com/liquidctl/liquidctl/tree/292dc561361cfbc0cdee155c26662131fe160989),
in [`liquidctl/driver/smart_device.py`](https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/smart_device.py)
(`SmartDevice2`). No liquidctl code is copied: the test builds the same bytes with its own few lines.
The fan reports are modelled on `SAMPLE_STATUS` in liquidctl's
[`tests/test_smart_device2.py`](https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/tests/test_smart_device2.py),
a report a user shared in liquidctl issue #292, with seven bytes that look like an ASCII unit id
replaced by a placeholder.

liquidctl uses the same driver and the same channel counts (3 fans, 2 LED channels) for
`1e71:2006`, `1e71:200d` and `1e71:200f` (Smart Device V2) and `1e71:2009`, `1e71:200e` and
`1e71:2010` (RGB & Fan Controller), so the result should carry over to those IDs.

The packets are written to a usbmon pcap and given to usb-rea with only the action labels and a few
`seen` markers (what the vendor app would show). The whole run is a test in CI:
[`tests/test_case_smart_device_v2.py`](../../tests/test_case_smart_device_v2.py).

## The protocol, per the reference

* Every write is padded with zeros to 64 bytes (`_write`).
* `initialize()` sends `60 02 01 e8 01 01 e8 01` (fan reports every 0.5 s) and `60 03`, then
  `10 01` (firmware info) and `20 03` (lighting info), and reads replies starting `11 01` and
  `21 03`.
* `set_fixed_speed('fan<n>', duty)` writes `62 01`, the channel as a bit (`1 << (n - 1)`), then one
  duty byte per fan: the duty goes in byte `2 + n` and the other two stay 0. The duty is clamped
  to 0..100.
* `set_color('led<n>', mode, colors, speed)` writes `28 03`, the channel as a bit, `00`, the mode
  value, the animation speed (slowest 0 to fastest 4, normal 2), a moving flag, the direction, the
  colour count, an LED size, then the colours as `g r b`. `fixed` is mode 0 with one colour;
  `spectrum-wave` is mode 2 and sends one black colour.
* The device sends fan reports starting `67 02` on its own. `_get_status_directly()` reads fan n
  rpm from bytes `24 + 2(n - 1)` and `25 + 2(n - 1)` (little-endian), fan n duty from byte
  `40 + n - 1`, fan n control mode from byte `16 + n - 1` (1 = DC, 2 = PWM) and the noise level in
  dB from byte 56.

## The "capture"

Device descriptor `1e71:2006`, the four `initialize()` writes on interrupt EP 0x01 with the two
replies on EP 0x81, then 12 labelled `fan <channel> <duty>` actions (four per channel),
`led1 color <r> <g> <b>` and `led2 color <r> <g> <b>` (five colours each) and
`led1 spectrum wave speed <0|2|4>`. All the while the controller sends a fan report every 0.5 s
on EP 0x81. A PWM fan is on channels 1 and 2 and nothing on channel 3. Each reported duty follows
the last duty set for that channel, the rpm follows the duty with some jitter, and the noise level
drifts. 16 markers such as `seen fan1 rpm 1004, fan2 rpm 771, fan1 duty 45, fan2 duty 35, fan3 duty
50, noise 33 dB` stand for what the app shows. The endpoint numbers are not part of the reference
(hidapi picks them).

## What usb-rea recovered vs. the reference

| Item | usb-rea output | Reference |
|---|---|---|
| fan duty, channel bit | byte 2 `1 << round(value - 1)` | `0x01 << cid` |
| fan duty, duty byte | byte 3 `round(value[1]) at byte 3 + (value - 1), the other bytes 0` | `msg[cid + 3] = duty` |
| LED colour | `28 03 <channel> 00 00 02 00 00 01 00`, byte 10 = green, byte 11 = red, byte 12 = blue; one command per LED channel | mode 0, speed normal, colour count 1, `g r b` |
| spectrum wave speed | `28 03 01 00 02`, byte 5 = speed, colour count 1, black colour | mode 2, `_ANIMATION_SPEEDS` |
| fan reports | "Status report 1 (sent by the device on its own)": interrupt EP 0x81, 64 bytes, about every 500 ms, no query; 64 of 64 bytes explained | `_read_until({b'\x67\x02': ...})` |
| fan rpm | bytes 24-25 `u16le fan1 rpm`, bytes 26-27 `u16le fan2 rpm` | `msg[rpm_offset + 1] << 8 \| msg[rpm_offset]`, 2 bytes per fan from 24 |
| fan duty (report) | bytes 40, 41, 42 `u8 fan1 duty`, `fan2 duty`, `fan3 duty` | `msg[40 + i]` |
| noise level | byte 56 `u8 noise` | `msg[56]` |

## Check on values that were never captured

The driver usb-rea generated was run against a mocked pyusb device:

* `set_fan(2, 64)` and `set_fan(3, 5)` write the packets `set_fixed_speed('fan2', 64)` and
  `set_fixed_speed('fan3', 5)` write, and the inferred command encodes fan 1 at 0 %, fan 2 at 37 %,
  fan 3 at 99 % and fan 2 at 100 % (none of them captured) byte-identical to them too.
* `set_led2_color(200, 10, 90)` writes the same packet as
  `set_color('led2', 'fixed', [(200, 10, 90)])`, and `set_led1_spectrum_wave_speed(3)` the same as
  `set_color('led1', 'spectrum-wave', [], speed='faster')`; speeds 1 and 3 were never captured.
* `read_status_report_1()` skips a lighting info message that arrives first on the endpoint and
  decodes a report with values that were never in the capture: `{"fan1_rpm": 1840, "fan2_rpm":
  655, "fan1_duty": 88, "fan2_duty": 27, "fan3_duty": 64, "noise": 41, "ok": True, ...}`.

## What this case study changed in usb-rea

Before v0.7.18, three things went wrong on this capture:

* With `fan <channel> <duty>` labels, the channel bit `01 02 04` came out as
  `round(value * 1.5 - 1)` (it fits 1, 2, 4 only within the off-by-one rounding tolerance) and
  bytes 3-5 stayed unknown, so the generated driver never wrote the duty at all. usb-rea now knows
  two ways a channel number shows up in a command: a byte with one bit set, picked by the channel
  (`1 << (value - 1)`, claimed when at least three different bits were seen), and a value written
  to a different byte for each channel at a fixed stride, with the other channels' bytes left 0.
  The driver takes the channel and the duty as two arguments.
* With one label per fan (`fan3 30`, `fan3 90`, ...), the captured fan 3 duties 30, 50, 70 and 90
  all have bit 1 set and bit 0 clear, so byte 5 came out as a bitfield, bits 2-6 =
  `value / 4 - 0.5`, which writes 46 for a duty of 45. A bitfield with a fractional scale is no
  longer taken when the whole byte fits with whole numbers.
* The firmware reply `11 01 ... 01 01 05` (mostly zeros) shared runs such as `01 00 00` and
  `00 00 01` with the LED commands, and usb-rea took them as a session token: the driver would have
  copied bytes 2-4 and 6-8 of the colour command from the live reply, so a unit with other firmware
  digits would have got a wrong channel or colour count. A token now needs at least two bytes that
  are neither 00 nor ff.

## Limits found on the way

* The one-hot channel bit needs three channels in the capture. With only two (bit values 1 and 2),
  a plain value fits as well, and the driver would write 3 instead of 4 for a third channel.
* The byte-per-channel layout is only claimed when the other channels' bytes stay 0. A device that
  repeats the current duties of the other fans there is not covered.
* A label with the channel inside the name and several values after it (`led 1 color 255 0 0`)
  is not split right; write `led1 color 255 0 0` (one command per channel, as here) or put the
  channel first among the values (`led color 1 255 0 0`).
* Only `fixed` and `spectrum-wave` are covered. Modes with a list of up to 8 colours (`fading`,
  `breathing`) change the colour count byte and the number of colour bytes with the list; usb-rea
  fits a fixed number of values per command, so each list length would need its own label. The
  40-LED `super-fixed` mode (three packets, `22 10`, `22 11`, `22 a0`) was not tried.
* Fan 3 has nothing connected, so its rpm bytes (28-29) are a constant 0, and the control mode
  bytes 16-18 never change, so they are constants too. Bytes 48-50 (`32 28 28`, from the sample)
  are not read by the reference and stay constants.
* The handshake replies are paired by order. usb-rea lists the `11 01` firmware reply under the
  `20 03` write and the driver replays the four writes; a real unit's firmware version bytes will
  differ from the capture, so open it with `check=False`.
* No real hardware was used. A real capture may show other messages on the IN endpoint between
  reports, or the app may poll for the lighting info again.

## Try it on your device

Have a Windows-only device? [Open a device request](https://github.com/emirmrkaljevic/usb-rea/discussions/1)
with a USBPcap capture and the list of what you clicked, and I will run it and publish the result.
