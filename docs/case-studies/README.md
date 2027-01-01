# Case studies

These are walk-throughs of what usb-rea recovered on a specific device, including the limits and
(where a fixture exists) a command you can run yourself. Seven of them use a capture that also
runs in CI.

## [Lian Li GA II LCD (0416:7395)](lianli-ga2-lcd.md)

Packets were written from liquidctl's `ga2_lcd.py` (`GA2LCD`) driver. usb-rea recovered the fan
and pump duty in framed commands, and the handshake status with fan rpm, pump rpm and liquid
temperature.

## [SteelSeries Aerox 3 (1038:1836)](steelseries-aerox-3.md)

Packets were written from the SteelSeries Aerox 3 profile in rivalcfg. usb-rea recovered the
TrueMove Core sensitivity, the polling rate lookup, the three LED zones at different offsets,
LED brightness and save.

## [SteelSeries Rival 110 / Rival 106 (1038:1729, 1816)](steelseries-rival-110.md)

Packets were written from the SteelSeries Rival 110 / Rival 106 profile in rivalcfg. usb-rea
recovered both sensitivity presets in 32-byte padded reports, the polling rate lookup, LED
colour, light effect, button 6 mode and save.

## [NZXT Control Hub (1e71:2022)](nzxt-control-hub.md)

Packets were written from liquidctl's `control_hub.py` (`ControlHub`) driver. usb-rea recovered the
fan duty with its channel bit, the 76-byte fixed colour packet with the channel lookup and 24 GRB
repeats, the apply packet, and the status report with fan rpm, fan duty and noise.

## [SteelSeries Prime (1038:182e and family)](steelseries-prime.md)

Packets were written from the SteelSeries Prime profile in rivalcfg. usb-rea recovered the
sensitivity as dpi / 50 in a little-endian 16-bit value, the polling rate lookup, the wheel LED
colour with its fixed suffix, the wheel brightness as a little-endian 16-bit value, and save.

## [Corsair H110i GT (1b1c:0c04)](corsair-h110i-gt.md)

Packets were written from liquidctl's `coolit.py` (`Coolit`) driver. usb-rea recovered the 7-packet
fan duty transactions, the duty bytes, and the sequence counter in byte 1 that counts up by one per
packet and rolls over from 31 to 1. That rollover used to leave the sequence byte unknown.

## [Aquacomputer Farbwerk 360 (0c70:f010)](aquacomputer-farbwerk360.md)

Packets were written from liquidctl's `aquacomputer.py` (Farbwerk 360 entry) driver. usb-rea
recovered the 182-byte status report and all 20 labelled `u16be` temperature sensors (4 hardware
and 16 software sensors, `* 0.01 C`).

## [SteelSeries Rival 100 / Rival 105 (1038:1702 and family)](steelseries-rival-100.md)

Packets were written from the Rival 100 / Rival 105 profile in rivalcfg. usb-rea recovered the
8-step non-linear DPI lookup table for both sensitivity presets, the polling rate lookup, LED
colour, light effect, button 6 mode and save.

## [SteelSeries Rival 600 (1038:1724, 172e)](steelseries-rival-600.md)

Packets were written from the Rival 600 profile in rivalcfg. usb-rea recovered both sensitivity
presets as `dpi / 100 - 1` with the fixed `00 42` suffix, the polling rate lookup, wheel and logo
solid colours in the 37-byte `rgbgradient` Feature report (with the RGB triplet repeated at offsets
30..32 and 33..35), and the save command.

## [Aquacomputer Quadro (0c70:f00d)](aquacomputer-quadro.md)

Packets were written from liquidctl's `aquacomputer.py` (Quadro entry) driver. usb-rea recovered
the four fixed fan speeds in the 961-byte Feature report `0x03` (`duty * 100` as `u16be` plus
`CRC-16/USB`) and all 21 labelled sensors of the 220-byte status report, including the flow sensor.
The capture exposed a 16-bit value whose high byte looked like a packed bitfield, and a byte swap
that fit the same duties exactly.

## [SteelSeries Rival 300 / Rival (1038:1710 and the Rival 300 family)](steelseries-rival-300.md)

Packets were written from the Rival 300 profile in rivalcfg. usb-rea recovered both sensitivity
presets as `dpi / 50`, the polling rate as a lookup table, logo and wheel colours, the logo light
effect and the save command. The generated driver matches rivalcfg for every DPI step from 50 to
6500.

## [Aquacomputer Octo (0c70:f011)](aquacomputer-octo.md)

Packets were written from liquidctl's `aquacomputer.py` (Octo entry) driver. usb-rea recovered the
eight fixed fan speeds in the 1631-byte Feature report `0x03` (`duty * 100` as `u16be` plus
`CRC-16/USB`), including fans captured only at multiples of 5 without duty 0, and all 36 labelled
sensors of the 327-byte status report.

## [NZXT E-series PSU (7793:5911, 5912, 2500)](nzxt-epsu.md)

Packets were written from liquidctl's `nzxt_epsu.py` (`NzxtEPsu`, E500 / E650 / E850) driver.
usb-rea recovered all 23 periodic PMBus/HID polls across all 5 rails and all 17 sensor readings:
temperature, fan speed, rail currents and rail powers as PMBus LINEAR11, and all five rail
voltages as 16-bit PMBus ULINEAR16 (`raw / 4096`), including the +3.3V rail whose high byte stayed
constant at `0x34`.

## [ASUS ROG Ryujin II / III (0b05:1988, 1bcb, 1aa2, 1ade, 1ada)](asus-ryujin.md)

Packets were written from liquidctl's `asus_ryujin.py` (`AsusRyujin`) driver. usb-rea recovered
the firmware query handshake, all four periodic status polls and all ten sensor readings (including
split-decimal `liquid_temp`, `0..255` scaled `external_fan_duty`, and out-of-order fan 4 RPM)
even while `ec 9a` is reused inside read-modify-write `pump` and `pump_fan` commands, plus
`external_fans` duty scaling.

## [ASUS Aura LED Controller (0b05:19af, 0b05:1939, 0b05:18f3)](asus-aura-led.md)

Packets were written from liquidctl's `aura_led.py` (`AuraLed`) driver. usb-rea recovered the
firmware query handshake, 5-packet effect-mode lighting transactions including the repeated
`end_seq2 -> end_seq1 -> end_seq2` commit trailer, one-hot `channel_id` (`1 << (ch - 1)`), and
stride-3 per-channel RGB slots across `led2`..`led4`.

## [Attack Shark X11 (1d57:fa55, 1d57:fa60)](attack-shark-x11.md)

Packets were written from attackshark-x11-linux's protocol notes. usb-rea recovered the polling
rate with its complement byte, the active DPI stage with its 16-bit big-endian sum checksum,
lighting colour and brightness, and grouped the stage colour and button remap writes.

## [Redragon M693-RGB (25a7:fa7b, 25a7:fa7c)](redragon-m693.md)

Packets were written from redragon-mouse-linux's PROTOCOL.md. usb-rea recovered register writes to
configuration memory: polling rate divisor, 0-based active DPI stage, the 5-packet DPI table,
lighting and button slots whose address follows the slot number.

## [Redragon / E-YOOSO X-39 PRO (36b7:fd13)](redragon-x39-pro.md)

Packets were written from x39ctl's protocol notes. usb-rea recovered register-block writes
(`02 f3 <addr le> <len>`, payload at byte 8), the DPI stage address following the stage number,
0-based active stage, inverted LED brightness, and the commit and leave packets shared by the
commands.

## [NZXT Kraken X42 / X52 / X62 / X72 (1e71:170e)](nzxt-kraken-x2.md)

Packets were written from liquidctl's `kraken2.py` (`Kraken2`) driver. usb-rea recovered the
unsolicited 500 ms HID IN status report stream (split-decimal `liquid_temp`, `u16be` `fan_rpm`
and `pump_rpm`), instantaneous fan and pump duty commands, fixed lighting across sync/logo/ring
preserving the mixed GRB logo (bytes 5-7) and 8x RGB ring (bytes 8-31) layout, 2-packet `fading`
with `#RRGGBB` hex labels, `spectrum_wave` speed, and `off`.

## [Corsair Hydro H100i / H115i / H150i Pro (1b1c:0c15, 0c13, 0c12)](corsair-hydro-pro.md)

Packets were written from liquidctl's `asetek_pro.py` (`HydroPro`) driver. usb-rea recovered the
USBXpress control handshake and `0xaa` firmware query, per-channel fan duty, 2-packet fixed color
with duplicated RGB bytes, 3-packet pulse color, and all five bulk status polls (split-decimal
`liquid_temp`, `u16be` `fan1_rpm`/`fan2_rpm`/`pump_rpm`, and the 3-state `pump_mode` enum).
Three fixes came out of it: matching word modes before fallback linear numeric fits, using
`split_values()` for `Action.name` so fixed steps of multi-value commands are not dropped as
background polls, and accepting `#RRGGBB` hex colors in action labels.

## [Asetek 690LC / EVGA CLC (2433:b200)](asetek-690lc.md)

Packets were written from liquidctl's `asetek.py` (`Modern690Lc`) driver. usb-rea recovered the
USBXpress zero-length vendor control OUT `clear_to_send` handshake, the `flush_buffers` control
prefix on every command, pump and flat-profile fan duty commands, multi-packet LED color/rainbow
and blackout transactions, and all three status readings (`fan_rpm`, `pump_rpm`, and the
non-adjacent split-decimal `liquid_temp = byte 10 + byte 14 / 10`). Two fixes came out of it:
non-adjacent split-decimal decoding in replies/reports/drivers, and keeping zero-length vendor
control OUT transfers in handshakes and command transactions.

## [Corsair Commander Core (1b1c:0c1c)](corsair-commander-core.md)

Packets were written from liquidctl's `commander_core.py` (`CommanderCore`) driver. usb-rea
recovered the wake and firmware handshake, 3-packet open/write/close HID transactions for
hardware speed mode and per-channel `u16le` pump/fan fixed duties, the `sleep` command, and
periodic `u16le` RPM polls (`pump_rpm`, `fan1_rpm`, `fan2_rpm`).

## [Corsair Commander Pro (1b1c:0c10)](corsair-commander-pro.md)

Packets were written from liquidctl's `commander_pro.py` driver. usb-rea recovered the 4-step
initialization handshake (`0x02`/`0x06`/`0x10`/`0x20`), per-channel fan duty and mode commands,
the 5-packet LED color transaction (`0x37`/`0x34`/`0x38`/`0x35`/`0x33`), the 4-packet
single-sample `led1_off` transaction, and all seven `u16be` sensor polls (temperatures, fan RPMs,
and `+12V`/`+5V`/`+3.3V` rails). Two fixes came out of it: preferring exact reading matches over
earlier correlated linear fits in `name_readings()`, and preserving multi-packet steps for
single-sample fixed commands.

## [Gigabyte RGB Fusion 2.0 (048d:5702, 048d:8297)](rgb-fusion2.md)

Packets were written from liquidctl's `rgb_fusion2.py` driver. usb-rea recovered the `cc 60` /
`GET_REPORT` initialization handshake, the 2-report fixed color and pulse transactions (channel as
`0x20 + ch - 1` and `1 << (ch - 1)`, color as blue, green, red, then the `cc 28 ff` apply report),
and the 9-report reset. One fix came out of it: a repeated run of channel writes whose byte counts
up (`cc 20 00` ... `cc 27 00`) is no longer taken for a background poll with a sequence number.

## [SayoDevice O3C (8089:0009)](sayodevice-o3c.md)

Eight brightness and speed writes from a real unit, shared by @storagebits (sayo-rea, recorded from
the WebHID configurator). usb-rea recovered brightness at byte 15 and speed at byte 14 of the
1024-byte frames, and the `u16le` checksum at bytes 2-3 as the sum of the 16-bit little-endian
words of the whole frame except the checksum itself. That capture is what added `sum16w_le`
checksums, including one stored in the middle of the frame it covers.

## [Corsair HX1200i HID PSU (1b1c:1c08)](corsair-hid-psu.md)

Packets were written from liquidctl's `corsair_hid_psu.py` and `pmbus.py` drivers. usb-rea
recovered the `0xFE 0x03` opening handshake, the two-packet fixed fan speed command (`02 f0 01` +
`02 3b <duty>`), hardware fan and +12V OCP mode switches, five PMBus LINEAR11 sensor polls
(`vin`, `vrm_temp`, `case_temp`, `fan_rpm`, `output_power`), the `u32le` total uptime poll, and
the `fan_mode`/`ocp_mode` enums. Two fixes came out of it: PMBus LINEAR11 decoding in replies,
reports and scaffolded drivers, and decoding `u32` readings whose upper bytes stayed constant
during a short capture.

## [Aquacomputer D5 Next (0c70:f00e)](aquacomputer-d5next.md)

Packets were written from liquidctl's `aquacomputer.py` driver. usb-rea recovered the 809-byte HID
Feature `SET_REPORT 0x03` pump and fan duty commands (`duty * 100` as `u16be`) with their trailing
`crc16_usb` checksum over bytes `1..807`, and decoded all eight `u16be` sensors from the unsolicited
158-byte interrupt IN status reports. Two fixes came out of it: adding `crc16_usb` recognition to
inference, scaffolding and Lua dissectors, and decoding 16-bit readings whose high byte stayed a
non-zero constant during a short capture (such as `+12V`/`+5V` rails) as zero-bias `u16` fields.

## [Lian Li Uni SL (0cf2:a100)](lianli-uni.md)

Packets were written from liquidctl's `lianli_uni.py` driver. usb-rea recovered the 65-byte HID
auto-mode masks, the two-packet fixed-speed sequence (one-hot channel bitmask + channel byte and
`0 -> 40` off byte with linear non-zero scaling), and all four big-endian 16-bit fan RPM readings
from the 65-byte `GET_REPORT` Input `0xe0` reply. Two fixes came out of it: allowing >64-byte
control/interrupt HID replies and status reports while keeping the 64-byte cap on bulk IN, and
preferring an exact non-zero linear fit over an off-by-one full fit that misses 0.

## [Corsair Hydro H100i Platinum (1b1c:0c18)](corsair-hydro-platinum.md)

Packets were reconstructed from liquidctl's open-source Hydro Platinum driver and written to a
pcap. usb-rea, given no prior knowledge of the protocol, recovered the `0x3f` prefix, the rolling
sequence counter, the fan duty scale, the pump mode byte and the CRC8, and the generated command
matched liquidctl on values that were never in the capture.

## [Turing Smart Screen 3.5" rev A (1a86:5722)](turing-smart-screen.md)

Packets were built with the code from turing-smart-screen-python's `lcd_comm_rev_a.py`, on one
CDC serial bulk endpoint. usb-rea recovered the brightness level from a 10-bit field packed across
two bytes (inverted, truncated scale), screen on/off, the three-packet clear, and the RGB565 bitmap
stream with its packed 10-bit region; the generated driver matched the reference for all 101
brightness levels and for a region it never saw. Orientation width/height bytes stay unknown.

## [XuanFang / Turing Smart Screen 3.5" rev B (1a86:5722)](turing-smart-screen-rev-b.md)

Packets were built from turing-smart-screen-python's `lcd_comm_rev_b.py`. usb-rea recovered the
HELLO handshake, 10-byte commands framed by a repeated command byte, brightness, orientation and
backplate LED color, together with big-endian RGB565 images and 16-bit region coordinates. The
generated driver matched the reference for unseen values and images.

## [Thermalright LCD, ALi 480x480 HID (0418:5304)](thermalright-ali-lcd.md)

Packets were built with the code from linux-thermalright-lcd-control's `hid_devices.py`,
`display_device.py` and `image_encoder.py`, on HID interrupt endpoints. usb-rea recovered the F5
handshake, the 8-byte frame header at the start of 901 zero-padded reports, and from the test card
that the screen takes its pixels column by column from the bottom left; the generated driver
matched the reference for a picture it never saw. The reference zeroes the top row, which stays
unknown.

## [NZXT Kraken X53/X63/X73 (1e71:2007)](nzxt-kraken-x3.md)

Packets were written from what liquidctl's `kraken3.py` sends, with the device's status reports
modelled on a sample report from liquidctl's tests. usb-rea found the reports the cooler sends every
0.5 s on its own (before, each command took the next one as its reply), named liquid temperature
as a whole-number byte plus a tenths byte, pump rpm and pump duty, and recovered the pump duty
curve (one duty per temperature step) and the ring colour sent as g r b. The generated driver
matched liquidctl on duties and colours it never saw.

## [NZXT Smart Device V2 (1e71:2006)](nzxt-smart-device-v2.md)

Packets were written from what liquidctl's `smart_device.py` (`SmartDevice2`) sends to this fan
and RGB controller, with fan reports modelled on a sample from liquidctl's tests. usb-rea recovered
the fan duty command with the channel as two arguments (a channel bit, and which byte carries the
duty), the LED colour as g r b and the spectrum wave speed, and named rpm and duty for each fan and
the noise level in the reports the device sends every 0.5 s. Three fixes came out of it. The
generated driver matched liquidctl on channels, duties, colours and speeds it never saw.

## [SteelSeries Rival 3 (1038:1824)](steelseries-rival-3.md)

Packets were written from rivalcfg's Rival 3 profile. usb-rea recovered the zone colour command with
the zone as an argument, the polling rate as a lookup table and the DPI byte as a near-linear fit
that sends the one captured value it misses as captured. Three fixes came out of it. The generated
driver matched rivalcfg on unseen zones and colours and on 73 of the 84 DPI table entries.

## [SteelSeries Arctis 7 (1038:12ad)](steelseries-arctis-7.md)

Packets were written from HeadsetControl's Arctis 7 device class. usb-rea recovered the save
report the app sends after every setting as part of each command, the sidetone level as the
integer map `level * 18 // 128` with an on flag beside it, inactive time, lights, and the battery
from a poll sent between the settings. Three fixes came out of it. The generated driver matched
HeadsetControl on all 129 sidetone levels.

## [Corsair Void Wireless (1b1c:1b27)](corsair-void.md)

Packets were written from HeadsetControl's Corsair Void device class. usb-rea recovered the
sidetone feature report with the level in the low 6 bits of one byte (the device range 200 to 255
keeps the top two bits set), inverted lights and the notification sound. The battery percentage
is bits 0-6 of a reply byte that also carries a microphone-up flag in bit 7. That case is what
made usb-rea name a 7-bit reading beside an unlabelled flag.

## [HyperX Cloud Alpha Wireless (03f0:098d)](hyperx-cloud-alpha-wireless.md)

Packets were written from HeadsetControl's Cloud Alpha Wireless device class. usb-rea recovered
the sidetone as an on flag plus a level packet, with only the "off" packet sent for 0, inactive
time, voice prompts, and the battery from a cycle of three queries the app sends back to back.
Two fixes came out of it: such a poll cycle is now read as background polls instead of a status
report stream, and an "off" that sends fewer packets now joins the fit.

## [SteelSeries Arctis Nova 7 Wireless Gen 2 (1038:227e)](steelseries-arctis-nova-7.md)

Packets were written from HeadsetControl's Arctis Nova 7 device class. usb-rea recovered eight
settings, including a ten-band equalizer and two save packets, and named the battery, game and
chat volume in the status reply. Three fixes came out of it: steps that divide the level by a
power of two and stop at the top step, equalizer bands no longer read as low bits above a
constant, and named readings keeping their own row in the report.

## [SteelSeries Arctis 9 (1038:12c2)](steelseries-arctis-9.md)

Packets were written from HeadsetControl's Arctis 9 device class. usb-rea recovered sidetone and
inactive time (in seconds, as a 16-bit number), each with the save packet `90 00`, and named the
battery, charging flag, game and chat volume in the status reply. Four fixes came out of it: a
flag byte is no longer joined to the battery as a 16-bit reading, a two-valued byte no longer fits
a reading through a line, and a log sidetone curve whose levels share bytes is kept as a lookup.

## [SteelSeries Arctis 7+ (1038:220e)](steelseries-arctis-7-plus.md)

Packets were written from HeadsetControl's Arctis 7+ device class. usb-rea recovered sidetone,
inactive time, a ten-band equalizer in half steps and four presets, each with the save packet
`00 09`, and named the battery, charging flag, game and chat volume in the status reply. Two fixes
came out of it: a level the headset takes as four threshold steps is kept as steps instead of a
line that was wrong for 24 of 129 levels, and a preset byte that two presets share is a lookup
instead of an unknown byte.

## [Logitech G933 (046d:0a5b) and the G633 family](logitech-g933.md)

Packets were written from HeadsetControl's G633/G635/G733/G933/G935 device class. usb-rea
recovered sidetone and the two-message lights command, and named the battery (read off the
voltage through calibration points) and a charging bit in the battery reply. Four fixes came out
of it: a level the headset caps at 100, which repeats one message in several actions, is no longer
taken for a background poll; a level sent as it is up to a cap is fitted as `min(level, 100)`
instead of a lookup; the high byte of the voltage is no longer named battery; and a battery read
through calibration points is named with those points. Later, the headset-off error message was
set aside, and found even when the app also shows the battery as unavailable below 3150 mV.

## [Logitech G535 (046d:0ac4)](logitech-g535.md)

Packets were written from HeadsetControl's G535 device class. usb-rea recovered sidetone as the
whole part of `level * 100 / 128`, the replies that repeat each command, and the charging bit in
the battery reply. The inactive time, which the headset moves up to the next of 0, 1, 2, 5, 10,
15 or 30 minutes, was a lookup of the captured times and is now taken that way, so the driver
matches HeadsetControl for every time. The battery is read off the voltage through calibration
points that now may lie between captured voltages, as four of the app's points do; the driver is
one off for 7 of 990 voltages and right for the rest.

## [SteelSeries Arctis 1 Wireless (1038:12b3), Arctis 7P and 7X](steelseries-arctis-1.md)

Packets were written from HeadsetControl's Arctis 1/7X/7P device class. usb-rea recovered sidetone
(on flag and `level * 18 // 128`), the inactive time capped at 90 and the battery in the poll
reply, with the offline reply (status byte `01`) set aside, so the driver returns None while the
headset is off. Nothing had to be fixed: it checks the Arctis 7, G933 and offline fixes on a device
they were not written for.

## [Logitech G930 (046d:0a1f)](logitech-g930.md)

Packets were written from HeadsetControl's G930 device class: 64-byte feature reports, older than
HID++. usb-rea recovered the sidetone level and the battery, `(raw - 44) * 100 // 47` held within
0..100. Fixed on the way: the battery poll is a feature report write whose reply only comes when
the app reads the report back with GET_REPORT. That read was decoded on its own, so the driver read
the report without sending the request; now the read is the poll's reply and the driver sends the
poll first.

## [Sennheiser GSP 370 (1395:009a)](sennheiser-gsp370.md)

Packets were written from HeadsetControl's Sennheiser GSP 370 device class (CDC ACM serial over
USB bulk using Bluetooth-HCI-style vendor frames). usb-rea recovered the two-packet sidetone
command (on-flag prepare opcode `0xA1`/`0xA0` + 100 ms pause + `0xA2` with `0` off and linear
`6..16` non-zero range) and the battery poll with its shorter 7-byte offline reply and
interleaved unsolicited events (`04 e9 00`, `04 e8 00`). Two fixes came out of this capture:
pairing shorter absent replies plus skipping unrelated IN packets in the driver, and fitting a
linear non-zero range when `0` sends a distinct off byte.

## [Sony INZONE H5 (054c:0ebf)](sony-inzone-h5.md)

Packets were written from HeadsetControl's Sony INZONE H5 device class and shared Sony vendor
HCI-over-HID protocol. usb-rea recovered sidetone and mic volume (0..50), two background polls
(battery/charging and chatmix) with `0xff` offline sentinels, the shared `+1` transaction counter
across irregularly interleaved commands and polls, and the inner `sum8` checksums after the
6-byte HID+HCI header. Three fixes came out of this capture: inner-header checksum detection,
counter-bearing polls with mid-packet checksums and shared counters, and channel-wide counter
tracking across commands and polls.

## [SteelSeries Arctis Nova Pro Wireless (1038:12e0, 1038:12e5)](steelseries-arctis-nova-pro-wireless.md)

Packets were written from HeadsetControl's Arctis Nova Pro Wireless device class. usb-rea recovered
sidetone and the seven non-uniform inactive-time buckets as threshold steps, lights, four equalizer
presets, the two-packet 10-band equalizer (`06 2e 04` + `06 33`), battery as `raw * 100 // 8`,
charging on bit 1 of byte 15, and the offline reply (`01` in the 3-state status byte). Two fixes
came out of it: multi-value status bytes in `find_absent` and `stepwise` on non-linear lookups.

## [ROCCAT Elo 7.1 Air (1e7d:3a37)](roccat-elo-7.1-air.md)

Packets were written from HeadsetControl's Elo 7.1 Air device class. usb-rea recovered the
inactive time as seconds (`minutes * 60`, big-endian) and the lights as four reports in a row.
The first lights report, the same every time and followed by a 75 ms pause, was taken for a
background poll and is now kept as a step of the command; the driver, which wrote the reports
back to back, now waits as long as the app did before each later one.

## [ASUS TUF Gaming LC III LCD (0b05:1c7b)](asus-tuf-lc3.md)

A real Windows USBPcap capture, shared by the owner in liquidctl#936 and kept as a trimmed
fixture. usb-rea found the brightness command on interrupt EP 0x01 (byte 4 is the percent) and
the 320x320 JPEG stream on EP 0x03, including the per-frame ack, matching what the owner had
worked out by hand.

## [Two bugs a real USBPcap capture found](real-capture-two-bugs.md)

The same LC III fixture is also the first capture that was not generated by usb-rea itself.
Turning it into a regression test exposed two parser bugs in v0.7.5: USBPcap control replies
that arrive in the "complete" record were dropped, so the VID:PID was missing, and acks were
counted over the whole capture, so leftover acks hid the per-frame ack and were mistaken for a
reply to brightness. Both are fixed in v0.7.6.

## [Jungle Leopard HD 9.16" panel (33c3:7788)](jungle-leopard-9.16.md)

Two real USBPcap captures from a support request on InfoPanel. The 9.16" unit uses the same
CDC serial ID as the JL Chill Arc 360, but its getDeviceInfo reply is a `{"cmd":"info","data":...}`
object with no `status` field, and the panel reports 1920x462, not 1920x480. Firmware 2.2 also
sends raw JPEGs with no size wrapper. That is why InfoPanel's handshake failed. The captures
are not stored here.



