# Changelog

## Unreleased
- Case study: Lian Li Uni SL (`0cf2:a100`), written from liquidctl (`292dc56`). 65-byte HID
  reports (`0xe0`), auto PWM mode masks, two-packet fixed fan speed (`0x10 << (ch - 1)` + `0 -> 40`
  off byte with linear non-zero scaling), and 65-byte `GET_REPORT` Input `0xe0` returning four
  `u16be` fan RPMs; it is the case that showed the two fixes below.
- Replies: allow interrupt and control IN replies and unsolicited status reports up to 512 bytes
  (covering 65-byte HID reports with Report IDs and multi-hundred-byte HID status reports) while
  keeping the 64-byte cap on bulk IN transfers.
- Inference: when a full linear fit misses `0` via the off-by-one slack and the non-zero samples
  fit a line exactly, prefer the exact non-zero linear fit with `0` in the override table.
- Case study: EPOS | Sennheiser GSP 370 (`1395:009a`), written from HeadsetControl. CDC ACM
  serial over USB bulk with Bluetooth-HCI-style vendor frames, two-packet sidetone (`0xA1`/`0xA0`
  prepare + `0xA2` with `0` off and linear `6..16` non-zero range), battery poll with a shorter
  7-byte offline reply, and interleaved unsolicited dongle events (`04 e9 00`, `04 e8 00`); it is
  the case that showed the two fixes below. Lookup: 331 known IDs.
- Inference: when `0` sends a distinct off byte (such as `0x00`) and non-zero values scale
  linearly across a minimum-on..max-on range, `infer.py` now fits a linear `value` field with
  `0` in its override table instead of falling back to a fixed lookup table.
- Replies: `pair()` now pairs shorter/alternate-length replies that share constant header bytes
  with the dominant reply so `find_absent()` can recognize shorter offline/error replies, and
  `_query()` skips unrelated IN packets when they appeared before replies in the capture.

## v0.7.25 (2026-12-18)
Inner-header checksums, channel-wide counters shared between commands and polls, non-linear stepwise thresholds, multi-state offline replies, GET_REPORT poll read-backs, and four HeadsetControl case studies (Sony INZONE H5, SteelSeries Arctis Nova Pro Wireless, Arctis 1/7P/7X, Logitech G930).
- Case study: Sony INZONE H5 (`054c:0ebf`), written from HeadsetControl. 64-byte zero-padded HID
  reports wrapping Sony vendor HCI frames with sidetone, mic volume, battery/charging and chatmix
  polls, a shared `+1` transaction counter, inner `sum8` checksums, and `0xff` offline sentinels;
  it is the case that showed the three fixes below. Lookup: 330 known IDs.
- Inference: checksum detection now also checks inner payload slices starting after a longer outer
  header (byte 3+, such as HID + vendor HCI framing where `sum8` covers `bytes[6:off]`) once
  standard whole-packet spans fail and at least three distinct checksum values are seen.
- Background polls: `_counter_candidates` now finds counter-bearing polls whose checksum sits
  inside a zero-padded HID report (not just at byte `n - 1`) or whose `+1` transaction counter is
  shared across commands and other polls on the same channel, and `find_background` groups
  counter-bearing polls that share a poll cycle.
- Counters: when commands and background polls share one `+1` transaction counter on the same
  endpoint, `pipeline.py` and `analyze_responses` now detect the counter across all channel
  messages together so irregular interleaving no longer hides it from commands or poll requests.
- Case study: SteelSeries Arctis Nova Pro Wireless (`1038:12e0`, `1038:12e5`), written from
  HeadsetControl. Sidetone, lights, non-uniform inactive time steps, presets, two-packet 10-band
  equalizer, and battery poll with a 3-state status byte (`01` offline, `02` charging, `08`
  online); it is the case that showed the two fixes above. Lookup: 329 known IDs.
- Inference: threshold-step commands with non-uniform thresholds (such as inactive time buckets
  0, 1, 5, 10, 15, 30, 60 minutes mapped to 0..6) are now marked `stepwise` directly on the
  lookup field. Before, `_steps` was only checked when a linear fit came within off-by-one, so
  non-linear threshold tables stayed plain lookups and rejected unseen intermediate values.
- Replies: an offline/absent reply is now also found when the status byte takes more than one
  value while the device is on (e.g. `0x01` offline, `0x02` charging, `0x08` online, as on the
  Arctis Nova Pro Wireless). Before, `find_absent` required exactly one other value in that byte,
  so a multi-state status byte was missed; single-other-value error/header bytes are still tried
  first, and a multi-value byte is only taken when it is not the reading itself or monotone with it
  (or is explained by another observed flag/mode such as charging).
- Replies: the message a device sends when there is nothing to read is now found when the app
  shows the same word for another reason too. A G933 that is off answers with an error (byte 2 =
  `ff`), and below 3150 mV the app also calls the battery unavailable for normal replies. That
  message was only looked for in a byte marking every reply shown with the word, so it was missed
  and the driver read the error replies as battery replies. A byte that marks two or more of them,
  and never a reply shown with a number, is now taken; the other replies keep the word and give the
  battery its cut, and each observation points to the reason found for it (`absent.seen` lists the
  times the message explains).
- Case study: SteelSeries Arctis 1 Wireless (1038:12b3), Arctis 7P and 7X, written from
  HeadsetControl. Sidetone, inactive time capped at 90 and the battery poll with the offline reply
  set aside; nothing had to be fixed. Lookup: 326 known IDs.
- Replies: a poll that gets no IN transfer of its own, but is followed every time by the same
  control read (a feature report the app writes and then reads back with GET_REPORT), now has that
  read as its reply. Before, the read was decoded on its own, and the driver read the report
  without sending the poll first, so a device that only fills the report after the request got
  stale data. The driver now sends the poll and then reads the report; the report shows the read
  setup on the reply line.
- Case study: Logitech G930 (046d:0a1f), written from HeadsetControl. Sidetone and the battery poll
  read back with GET_REPORT, raw byte 44..91 named with the floor and the clamp; it is the case that
  showed the read-back fix above. Lookup: 327 known IDs.

## v0.7.24 (2026-12-17)
Readings the app holds at its ends or shows as unavailable, replies set aside when there is nothing to read, pauses kept between packets, fixed opening packets kept out of polls, and a ROCCAT Elo 7.1 Air case study.
- Background polls: a fixed packet that opens (or closes) every action of one command is no
  longer taken for a poll. A lights change that sends the same first packet each time and then
  waits before the next one looked like a lone poll when the clicks fell at a steady pace, and
  every action lost it. A message sent once in every action of one name, at the same place among
  several, and never outside those actions, is now a step of that command.
- Drivers: a pause the app always leaves between the packets of one action is now kept. Some
  devices drop a packet sent right after another, and the app waits (75 ms for the ROCCAT Elo 7.1
  Air) before each one; the driver wrote them back to back. When the shortest pause before a later
  packet is 50 ms or more, the step gets a `wait` (in the JSON and the driver), the report notes
  it, and the driver sleeps that long before the packet.
- Replies: a reading the app holds at its ends is now named, with the clamp. The Arctis 9 app maps
  battery bytes `0x64` to `0x9a` to 0 to 100 and shows 100 above and 0 below; no line went through
  those, so the battery was left unnamed, and without them the driver read `0xa0` as 111. When
  nothing fits, the observations at an end value are set apart where the app may have held it, a
  fit on the rest is taken when it explains them, and the reading gets `clamp`; the report says
  `held within 0..100` and the driver holds the value the same way.
- Replies: a reading the app shows as a word past one end is now named, with that cut. Below its
  lowest calibration point the G535 app calls the battery unavailable; `seen battery unavailable`
  markers made the name one seen both as a number and as a word, and the battery was left unnamed,
  while without them the driver said 0 there. The number is now named from the other markers, and
  when every raw value seen with the word lies past one end of those seen with a number, the
  reading gets `blank`, the report says where, and the driver returns None past it.
- Replies: a reply that is another message while there is nothing to read is now set aside. A
  HID++ headset that is off answers the battery query with an error, byte 2 = `ff`, and the app
  shows the battery as unavailable. Those replies were decoded with the others, so byte 2 became a
  reading and the G933 battery was left unnamed. A word the app showed where it usually shows a
  number (`seen battery unavailable`) now points to the byte that marks such replies; they are left
  out before the bytes are read, the reply gets `absent`, the report notes it, and the driver
  returns None for the named readings.
- Case study: ROCCAT Elo 7.1 Air (1e7d:3a37), written from HeadsetControl. Inactive time as
  big-endian seconds and lights as four reports 75 ms apart; both fixes above came from it. Lookup:
  322 known IDs.

## v0.7.23 (2026-12-11)
Calibration curves for a battery read off the voltage, values moved to the next one the device knows, caps above the capture, and Logitech G933 and G535 case studies.
- Replies: a byte is no longer named after what the app showed when the app showed values far
  apart while that byte stayed the same. The high byte of a big-endian voltage moves once per 256
  mV, and a line of one raw step per 20 or 30 percent fitted it within one, so a battery reading
  was taken by the high byte, or left unnamed because it fitted both the high byte and the whole
  16-bit number. The report also writes a whole-number division with an offset as
  `(raw - 3000) // 12` instead of `raw - 3000 // 12`.
- Inference: a level the device caps at its top step is now capped above the highest captured
  level too. The Arctis Nova 7 mic volume is `level // 16` and stops at 7 from 128 up; 128 was
  captured and sent as 7, but the driver sent 8 for 144 and 15 for 255. The field now has a `cap`
  (in the JSON and the driver), the report shows `min(..., 7)`, and the note no longer says that
  values above the capture are not capped.
- Background polls: a message repeated in several actions of one command is no longer taken for a
  poll when the other actions of that command send it with other bytes. A sidetone the headset
  caps at 100 sends the same message for 100, 110, 120 and 128; clicked about once a second, those
  four copies looked like a poll every few seconds and the four actions lost their data.
- Inference: a level sent as it is up to a cap (`min(level, 100)`) is now fitted as `level` with
  a cap, like a power-of-two step. No line fitted the captured levels above 100, so the byte was a
  lookup of the captured levels and the driver refused any other level.
- Replies: a battery the app reads off the voltage through calibration points is now named. The
  G933 app shows 100 at 4100 mV, 80 at 3950, 60 at 3850 and so on, straight between two points with
  the fraction dropped; no formula fits that, so `seen battery` markers left the voltage unnamed.
  When no formula and no bit group fits, usb-rea now takes the fewest captured points that give
  every value shown, each stretch between two points holding a captured value it gets right. The
  report lists the points, JSON/MCP fields get `curve`, and the driver returns the same percentage.
- Inference: a value the device moves up (or down) to the next one it knows is now taken that
  way. The G535 only knows 0, 1, 2, 5, 10, 15 and 30 minutes of inactive time and sends 7 as 10
  and 45 as 30; the byte was a lookup of the captured times and the driver refused any other
  time. A byte that is the value itself for two or more captured values, and the next of the
  bytes seen for every other one, now sends the next known value for any value, and the report
  lists the values the device knows.
- Replies: calibration points may now lie between two captured values. The G535 app's points are
  4175, 3817, 3766, 3730 and 3664 mV, none of them among voltages captured every 10 mV, so no
  curve through captured points fitted and the battery was left unnamed. Points are now whole
  numbers anywhere in a gap; of the fewest that fit, round percentages and captured points come
  first, and the report notes the points that are a guess. The G535 driver now reads the battery
  right for every captured voltage and for 983 of the 990 voltages from 3310 to 4299 mV, one off
  for the rest.
- Case study: [Logitech G535 (046d:0ac4)](docs/case-studies/logitech-g535.md), written from
  HeadsetControl's `logitech_g535.hpp`. The generated driver matches HeadsetControl for every
  sidetone level and every inactive time, and the battery within one. Lookup: 321 known IDs.
- Case study: [Logitech G933 (046d:0a5b)](docs/case-studies/logitech-g933.md), written from
  HeadsetControl's `logitech_g633_g933_935.hpp`. The generated driver matches HeadsetControl for
  every sidetone level and both light states, and the battery reply names the battery (read
  off the voltage) and the charging bit. Lookup: 320 known IDs (the G633, G635, G733, G933 and G935).

## v0.7.22 (2026-12-10)
Readings the app floors, threshold steps, shared preset bytes, and Arctis 9 and Arctis 7+ case studies.
- Replies: a flag byte is no longer read as the high byte of a 16-bit reading. A battery level
  next to a charging flag (0 or 1) changes more smoothly as one little-endian number than the
  other way round, so the two bytes became one `u16le` reading and the battery could not be
  named. A high byte with only two values now has to carry (the low byte wraps when it steps)
  before the bytes are joined.
- Replies: a byte with only two values (a 0/1 flag) no longer fits a named reading through the
  off-by-one slack. Any flag is within one of a nearly flat line, so `seen battery` markers
  matched the charging flag as well as the battery byte and the battery was left unnamed.
- Replies: a named reading fitted with a line now needs three or more different raw values. A
  flag that is 1 only below some battery level splits the levels shown, and a rounded line can
  always put its step there, so `seen battery` fitted the flag exactly as well as the battery
  byte, and neither was named.
- Inference: a level curve that no formula fits is now kept as a lookup table even when two
  neighbouring levels send the same byte, as long as the byte only rises (or only falls) with the
  level. A log sidetone curve was left as an unknown byte, and the generated `set_sidetone()`
  took no level and always sent 0x00.
- Replies: a reading the app scales with whole numbers and shows without the fraction is now
  fitted as such. The Arctis 9 shows the battery as `(raw - 100) * 100 // 54` and the chatmix dial
  as `raw * 100 // 19`; usb-rea took rounded lines that were within one of that but off by one for
  25 of the 55 battery bytes and 8 of the 20 dial steps. When a rounded line is not exact, a
  division `(raw - x0) * n // d` (n of 1, 10, 100 or 1000) that gives every shown value is taken
  if it is the only one. The report, JSON (`ratio`) and the driver use it.
- Inference: with one number in the label, a byte that two values share is now a lookup too. An
  equalizer preset can send 0x18 in one band for presets 0 and 3; that byte was left unknown and
  the driver sent 0x00 there. The Turing Smart Screen orientation command (width and height swap
  between 320 and 480) now matches the reference for all four orientations. The Wireshark
  dissector labels such a byte with every value that sends it (`0/3`).
- Inference: a level taken as a few steps by thresholds is now kept as steps. The Arctis 7+
  sends sidetone 0..128 as 0 below 26, 1 below 51, 2 below 76 and 3 above; usb-rea took
  `round(value * 0.029)` with the misses sent as captured, which was wrong for 24 of the 129
  levels and sent 4 for 121..127. A byte that only rises (or only falls) with the level, with
  three or more steps and two or more captured levels per step, now sends the step of the nearest
  captured level when a line misses any captured level other than a cap, and the report notes
  where a threshold lies between two captured levels.
- Case study: [SteelSeries Arctis 9 (1038:12c2)](docs/case-studies/steelseries-arctis-9.md),
  written from HeadsetControl's `steelseries_arctis_9.hpp`. The generated driver matches
  HeadsetControl for every inactive time and the captured sidetone levels, and the status reply
  names the battery, charging flag, game and chat volume. Lookup: 309 known IDs.
- Case study: [SteelSeries Arctis 7+ (1038:220e)](docs/case-studies/steelseries-arctis-7-plus.md),
  written from HeadsetControl's `steelseries_arctis_7_plus.hpp`. The generated driver matches
  HeadsetControl on all 129 sidetone levels, any equalizer setting in half steps and all four
  presets, and the status reply names the battery, charging flag, game and chat volume. Lookup:
  313 known IDs.

## v0.7.21 (2026-12-09)
Poll cycles, capped power-of-two steps, offset bytes no longer read as bits, and HyperX Cloud Alpha Wireless and Arctis Nova 7 case studies.
- Background polls: an app that asks several questions back to back every cycle (connected?,
  charging?, battery level) is now read as one poll cycle. Each query is a background poll with
  its own reply, so the battery reading gets named from `seen` markers. Before, none of the
  queries counted as background, because each one always had the others close by, and their
  replies, 20 ms apart once a second, were taken for a status report stream every 20 ms.
- Multi-packet commands: when the value 0 sends only the first packet of the usual transaction
  (sidetone 0 sends "sidetone off" but no level packet), that action now joins the fit instead
  of being ignored as differently shaped. The first packet then shows its on flag, and the
  report and the driver skip the later packets for 0. Before, the driver sent "on" plus a level
  packet of 0 for sidetone 0.
- Status reports: a stream with long pauses between short bursts is no longer a status report
  stream. It now has to span at most twice its median gap per report.
- Inference: a byte that is a plain number plus an offset is no longer read as a bitfield. EQ
  gains -2..4 sent as `20 + gain` are 0x12..0x18, so only the low four bits changed and the byte
  was read as `0x10 | (gain + 4)`, which writes the wrong byte for any gain below -4. When the
  whole byte fits with whole numbers, a bitfield is now only kept if its own fit has no offset
  (a level in the low bits beside a constant flag bit, for example).
- Inference: a level divided by a power of two that the device caps at its top step is now
  fitted as such. The Arctis Nova 7 takes sidetone 0..128 as four steps, `level // 32` with 128
  kept at 3; usb-rea took `round(value * 0.028 - 0.1)`, which fits the captured levels but is off
  by one for 19 of 129 levels (3 instead of 2 for 95). Mic volume (`level // 16`, 8 steps) came
  out as `round(value * 0.06)`, off by one for 40 of 129 levels. The capped values are sent as
  captured, and the report says where the device stops.
- Report: a named reading keeps its own row in the reply table. Four or more neighbouring byte
  readings are shown as one `u8 readings` row, and that row also swallowed the ones named from
  `seen` markers, so a battery, game and chat volume next to a status byte did not show where
  each one was.
- Case study: [HyperX Cloud Alpha Wireless (03f0:098d)](docs/case-studies/hyperx-cloud-alpha-wireless.md),
  written from HeadsetControl's `hyperx_cloud_alpha_wireless.hpp`. The generated driver matches
  HeadsetControl on all 129 sidetone levels and reads the battery. Lookup: 306 known IDs.
- Case study: [SteelSeries Arctis Nova 7 Wireless Gen 2 (1038:227e)](docs/case-studies/steelseries-arctis-nova-7.md),
  written from HeadsetControl's `steelseries_arctis_nova_7.hpp`. The generated driver matches
  HeadsetControl on all 129 sidetone and mic volume levels and any equalizer setting, and the
  status reply names the battery, game and chat volume. Lookup: 308 known IDs.

## v0.7.20 (2026-12-08)
7-bit readings beside a flag bit, and a Corsair Void Wireless case study.
- Device responses: a number in the low 7 bits of a byte whose top bit is a flag, or in the
  high 7 bits of a byte whose low bit is a flag, is now named from `seen` markers. A battery
  percentage in bits 0-6 with a microphone-up bit in bit 7 (Corsair Void) was left unnamed
  because the whole byte is sometimes 128 higher than the percentage shown.
- Case study: [Corsair Void Wireless (1b1c:1b27)](docs/case-studies/corsair-void.md), written from
  HeadsetControl's `corsair_void_rich.hpp`. The generated driver matches HeadsetControl on all 129
  sidetone levels, and the driver reads the battery from bits 0-6 of the reply.

## v0.7.19 (2026-12-05)
Save packets after every command, integer map() scaling, on flags beside a level, poll replies between writes, channel numbers inside multi-value labels, and SteelSeries Rival 3 and Arctis 7 case studies.
- Labels: a channel number inside the name with two or more values after it (`led 1 color 255 0 0`)
  is now read as `led color` with the channel as the first value, the same as
  `led color 1 255 0 0`. Before, the label split into a command named `led 1 color 255 0` with
  the value 0, so every colour became its own command. The NZXT Smart Device V2 case study now
  checks both spellings.
- Inference: a value captured more than once no longer counts as extra evidence for a linear fit.
  Leave-one-out now drops every sample of a value together, and the off-by-one slack needs five
  distinct values. A polling rate captured as 1000, 125, 500, 250, 1000 Hz (bytes 01 04 02 03 01)
  came out as `round(value * -0.003 + 3.97)`; it is now a lookup table.
- Inference: a fit that is only right within one (vendor rounding, or a table that is nearly
  linear) now takes the candidate with the fewest misses instead of the first one, and the misses
  are kept: the report and the driver send those captured values exactly as captured and use the
  formula only for values in between. Before, a driver could send a different byte for a value
  that was in the capture.
- Case study: SteelSeries Rival 3 (1038:1824), written from rivalcfg's `rival3.py` (WTFPL). Zone
  colour with the zone as an argument, the polling rate as a lookup and the TrueMove Core DPI byte
  as a near-linear fit; the driver matches rivalcfg on every captured value, unseen zones and
  colours, and 73 of the 84 DPI table entries. The case study found the three fixes above.
- Transactions: a save or apply packet that the app sends after every command (the same bytes in
  every action) is now kept as the last packet of each command when every copy comes right after
  the action's own packet with the same short delay. Before, a packet seen in 80 % of the actions
  was always dropped as chatter, so the generated driver never sent the save.
- Inference: integer scaling such as `level * 18 // 128` (an Arduino-style `map()` from an app
  range to a device range) is now fitted exactly, as the line through the lowest and the highest
  captured value, with a -0.5 bias when the vendor code drops the fraction. It is tried after the
  plainest fits and before slopes with more decimals, and needs five distinct values. Before, a
  sidetone captured at nine levels came out as `round(value * 0.14)`, which fits those levels but
  writes 17 instead of 16 for 120.
- Inference: a byte that is one value for 0 and the same other value for every other level (three
  or more) is now an on flag beside the level: `0x01 if value != 0, else 0x00`. A sidetone sent
  as `06 35 01 00 <level>` and `06 35 00 00 00` for off left byte 2 unknown, and the driver sent
  the captured `01` for 0. The driver, the report and the Wireshark dissector know the flag.
- Device responses: a poll that comes after writes with no reply of their own (HID SET_REPORT),
  with no IN transfer in between, now gets its reply when the reply is closer to the poll than
  the poll is to the write before it. Before, the writes and the poll were one run with a single
  reply, the run was skipped, and a battery poll sent between settings lost its reading.
- Case study: SteelSeries Arctis 7 (1038:12ad), written from HeadsetControl's
  `steelseries_arctis_7.hpp` (GPL-3.0, no code copied). The save report after every setting, the
  sidetone level as `level * 18 // 128` with an on flag, inactive time, lights, and the battery from
  a poll sent between the settings; the driver matches HeadsetControl on all 129 sidetone levels.
  The case study found the four fixes above. `usb-rea lookup` knows the four Arctis 7 and Pro IDs
  that HeadsetControl drives with this class (a curated HeadsetControl set, 304 known IDs).

## v0.7.18 (2026-12-04)
Channel numbers in commands, fewer false session tokens and bitfields, an OpenRazer lookup set and an NZXT Smart Device V2 case study.
- Inference: a channel number in the label (`fan 2 60`) is now fitted where it shows up in the
  command: a byte with one bit set, picked by the channel (`1 << (value - 1)`, claimed when three or
  more different bits were seen), and a value written to a different byte for each channel at a
  fixed stride, with the other channels' bytes left 0. Before, the bit came out as a rounded
  `value * 1.5 - 1` and the duty bytes stayed unknown, so the generated driver never wrote the duty.
  The driver takes the channel and the value as two arguments; the dissector shows such bytes raw.
- Inference: a bitfield with a fractional scale is no longer taken when the whole byte fits with
  whole numbers. Captured duties 30, 50, 70 and 90 all share their two low bits and came out as
  bits 2-6 = `value / 4 - 0.5`, which writes 46 for 45.
- Handshake: a session token now needs at least two bytes that are neither 00 nor ff. A mostly
  zero firmware reply shared runs such as `01 00 00` with commands, and the driver would have
  copied a channel byte or a colour count from the live reply.
- Inference: an xor checksum over two copies of one value never changes, so it looked like a
  constant. The report now says when a constant byte equals the xor of the bytes before it and
  those bytes are copies of each other in every sample (Razer DPI with X = Y), with a ground-truth
  test against OpenRazer's `razer_chroma_misc_set_dpi_xy()`.
- Lookup: a curated OpenRazer set of 32 Razer mice and keyboards (300 known IDs, up from 268).
- New ground-truth case study and test: NZXT Smart Device V2 (1e71:2006), with packets written
  from what liquidctl's `smart_device.py` sends and fan reports modelled on a sample from its tests.
  The generated driver writes unseen fan duties per channel, LED colours and spectrum wave speeds
  byte-identical to the reference and decodes an unseen report with rpm and duty for each fan.
  `usb-rea lookup 1e71:2006` (and the other Smart Device V2 and RGB & Fan Controller IDs with
  three fans and two LED channels) links the write-up.

## v0.7.17 (2026-12-03)
Status reports the device sends on its own, readings split into a whole number and tenths, and an NZXT Kraken X53/X63/X73 case study.
- Device responses: status reports the device sends on its own (no query, a steady rhythm, such as
  a HID cooler reporting every 0.5 s) are now found and decoded as one stream. Before, each command
  took the next report as its "reply", so every report was split over the commands with a handful
  of samples each. Report section "Status report N (sent by the device on its own)", source
  `report` and `period_ms` in the JSON, `read_status_report_<n>()` in the generated driver.
- Named readings: a value shown with decimals is also tried as a whole-number byte followed by a
  byte of tenths or hundredths (`temp = byte 15 + byte 16 / 10`), which has to match every digit
  the app showed. Before, the whole-number byte alone took the name and the decimals were lost.
  A 16-bit reading is now also found when the smoothness guess grouped its bytes the other way.
- Inference: one value written to several bytes of a command (one duty per temperature step) is
  no longer read as a chain of sum/xor checksums or as a 32-bit number with a scale of 16843009.
  Each byte is the value, the report shows them as one row and notes the copies.
- New ground-truth case study and test: NZXT Kraken X53/X63/X73 (1e71:2007), with packets written
  from what liquidctl's `kraken3.py` sends and status reports modelled on a sample from its tests.
  The generated driver writes unseen pump duties and ring colours byte-identical to the reference
  and decodes an unseen status report. `usb-rea lookup 1e71:2007` links the write-up.

## v0.7.16 (2026-12-02)
Scan order from the test card, commands in zero-padded frames, and a Thermalright ALi LCD case study.
- Image streams: a command at the start of a frame whose last packet is zero padded to a whole
  packet is now found. The byte count no longer gives the command length, so it is taken from the
  bytes every frame starts with, within what the zero padding allows, ending on a whole pixel.
  A per-packet header whose bytes vary with no meaning no longer wins over such a command.
- Image streams: the test card now also gives the scan order (row or column first, and from which
  corner), and which of two sizes with the same byte count (320x240 or 240x320) the screen has.
  The generated `send_image()` turns an upright Pillow picture into that order. Report line
  "Scan order", `scan` in the stream JSON.
- Handshake: no checksum is claimed over bytes that are all zero (a reply padded with zeros fit
  `sum16` of nothing).
- New ground-truth case study and test: Thermalright ALi 480x480 HID LCD (0418:5304), with packets
  built by the code from linux-thermalright-lcd-control's `hid_devices.py`, `display_device.py`,
  `image_encoder.py` and `device_probe.py`. The generated driver replays the F5 handshake and sends
  an unseen picture byte-identical to the reference (apart from the top row the reference zeroes).
  `usb-rea lookup 0418:5304` links the write-up.

## v0.7.15 (2026-11-30)
Values packed across a byte boundary, truncated scales, a Turing Smart Screen case study, and `usb-rea demo --device fan --try`.
- Inference: a number packed across a byte boundary at a bit shift, with the rest of both bytes
  zero (a 10-bit field written as `x >> 2`, `(x & 3) << 6`), is now found as a bitfield in a 16-bit
  little- or big-endian span instead of one 8-bit value plus a byte that could not be explained.
  Bitfields now keep their byte order in the command model, the generated driver and the dissector.
- Inference: a vendor app that truncates (`int(x)`) instead of rounding is matched exactly (written
  as a half-integer bias, `round(v - 0.5)` is `floor(v)`) when there are at least 5 samples.
- New ground-truth case study and test: Turing Smart Screen 3.5" rev A (1a86:5722), with packets
  built by the code from turing-smart-screen-python's `lcd_comm_rev_a.py`. The generated driver
  matches it for all 101 brightness levels and for a bitmap region it never saw.
  `usb-rea lookup 1a86:5722` links the write-up.
- Wireshark dissector: a command is only matched when the fixed bits beside its bitfields match too
  (a different command that differs from it only in those bits was labelled as it).
- Report: the packed 10-bit region line no longer says "5 bytes fields".
- `usb-rea demo --device fan --try`: after writing the driver, load it and drive a simulated fan
  (`simfan.py`) that follows the synthetic fan's real protocol: session token, CRC16, modes,
  color only in turbo. Prints every packet on the wire and the fan's final state. The demo GIF
  (and a new MP4) now show this.
- README: links to the Hackaday, How-To Geek and CNX Software write-ups.
- docs: Arch Linux install in the FAQ (`pipx install usb-rea`, `wireshark-cli` for capture). The
  capture error now also mentions the Arch package, not only `apt install tshark`.
- docs: the four case studies now live under `docs/case-studies/` (the two existing walk-throughs,
  plus the real LC III capture that found two parser bugs, and the Jungle Leopard 9.16" panel).
  `usb-rea lookup 33c3:7788` points at that write-up.

## v0.7.14 (2026-11-12)
Eight more offline USB IDs for `usb-rea lookup`, now 267 in total.
- `usb-rea lookup`: 8 more offline USB IDs, all copied from public sources: the remaining
  linux-thermalright-lcd-control displays and its LED controller (ALi HID type 3, Frozen
  Warframe and other SCSI LCDs, Winbond LED controller, each linked to the exact source file)
  and liquidctl's two experimental MSI Coreliquid matches. A test now catches repeated VID:PIDs.

## v0.7.13 (2026-11-11)
Larger offline `usb-rea lookup` table, a known-devices page, and clearer lookup errors.
- `usb-rea lookup`: the offline known-device table now covers the USB IDs documented by
  liquidctl (Kraken, Hydro, Asetek, Commander, HUE 2, Aura, Lian Li Uni, Aquacomputer and
  others), every rivalcfg SteelSeries mouse, further turing-smart-screen-python revisions
  (rev C/D, WeAct, native USB Turing screens), linux-thermalright-lcd-control, and a
  curated OpenRGB set (Thermaltake Riing, Cooler Master ARGB hubs, plus IDs those projects
  share). Each entry cites the public source file. Listed in `docs/known-devices.md`.
- `usb-rea lookup` also accepts the `ID 1e71:170e` form from `lsusb`. A bad argument now
  says a VID:PID or a capture path was expected, instead of only showing the parse error.

## v0.7.12 (2026-11-10)
Look up a VID:PID against known open-source drivers before capturing, plus a short README TL;DR and vs Wireshark section.
- `usb-rea lookup VID:PID` (or a capture file) and the MCP tool `lookup_device`: before capturing,
  says whether an open-source project already documents the device's protocol (liquidctl Kraken X/Z
  and Hydro Platinum family, rivalcfg Rival 100/105, turing-smart-screen-python, linux-thermalright-lcd-control,
  usb-rea case studies) with links, notes and limits, plus vendor/product names from the local
  `usb.ids`. Offline by default; `--online` also queries OpenDeviceDB's read-only API (only the ID
  is sent) and reports the error instead of failing when there is no network. Unknown IDs stay
  unknown. Suggested in Discussion #3.
- docs: short TL;DR and a "How is this different from Wireshark?" section near the top of the README.

## v0.7.11 (2026-11-06)
BMP and WebP image streams, plus ASUS TUF LC III LCD case study docs.
- image streams: WebP frames (`RIFF....WEBP` magic, RIFF chunk size for frame length, width/height from
  VP8X canvas or VP8L/VP8 bitstream) are found the same way as JPEG/PNG/GIF/BMP;
  `send_image()` accepts WebP file bytes. Synth: `make_capture(..., image_stream=True, webp=True)`;
  `usb-rea demo --device lcd --webp`.
- image streams: Windows BMP frames (`BM` magic, `bfSize` frame length, width/height from
  BITMAPINFOHEADER including top-down negative height) are found the same way as JPEG/PNG/GIF;
  `send_image()` accepts BMP file bytes. Synth: `make_capture(..., image_stream=True, bmp=True)`;
  `usb-rea demo --device lcd --bmp`.
- docs: ASUS TUF Gaming LC III LCD case study from the trimmed real USBPcap fixture
  (`docs/case-studies/asus-tuf-lc3.md`), linked from VALIDATION and README.

## v0.7.10 (2026-11-04)
Raw screen streams whose draw command starts the first pixel packet.
- raw image streams whose draw command is the start of the frame's first pixel packet (no packet of
  its own): the region fields are read from the start of each frame, and the reading is kept where
  every frame is that many pixels plus a command of the same length (up to 32 bytes). `streams`
  gains `header_inline`; the report says "Command at the start of each frame's first packet", the
  byte order and test card are read after the command, a byte count field counts only the pixels,
  and `send_image()` puts the command in front of the pixels before cutting them into packets.
- synth: `make_capture(..., raw="rgb565", inline=True)`; `usb-rea demo --device lcd --raw rgb565 --inline`.

## v0.7.9 (2026-11-03)
States the device reports, and mode switches inside an action.
- states the device reports: a command the app only sent while a named status reply byte (a
  `seen mode turbo` mode or an on/off flag) showed one value gets `requires` with `source: "reply"`
  (reply, byte, value, count, other values, reply and command frames, and the `setter` command that
  made the reply show that value, if any). The report and CLI demo list it; the driver reads the
  status first and switches with the setter, or raises `StateError`.
- mode switches inside an action: a multi-packet action whose first packet is a state command with
  one fixed value, and whose last packet (if any) puts back the value from before or one fixed value,
  keeps only its own packets and gets `switch` (also under `switches`). The driver sends the state
  command around the action, as the app did.
- synth: `make_capture(..., device="fan", reported=True)` (`press mode N` labels for the fan's own
  button) and `make_capture(..., device="fan", switch=True)`.

## v0.7.8 (2026-11-02)
Image streams whose frames span several endpoints.
- image streams over several endpoints: for a device with more than one host->device channel the
  channels are also merged by time, so frames whose packets alternate between two endpoints, go to
  one endpoint and then another, or whose draw command goes to the command endpoint are found as one
  stream (kept only when most frames really span endpoints and it explains as many frames and packets
  as the per-endpoint guesses; two screens with their own frame rates stay two streams). `streams`
  gains `endpoints`, `endpoint_layout` (`alternate`, `blocks`) and `header_endpoint`; the report
  lists them and `send_image()` writes each packet and the draw command to the right endpoint.
- synth: `make_capture(..., image_stream=True, endpoints="alternate"|"blocks"|"command")`;
  `usb-rea demo --device lcd --endpoints alternate`.

## v0.7.7 (2026-11-01)
RGB or BGR on raw screen streams, settled with a test card.
- raw image streams: RGB or BGR channel order. Pixels alone can't tell red from blue, so it is
  settled by frames that show the new test card (`usb-rea testcard`, a PNG that is 1/2 red, 1/4
  green, 1/8 blue, 1/8 white; the shares survive scaling, rotation and mirroring). Only one reading
  of the pixels (RGB or BGR, and for RGB565 little or big endian) gets them right. `streams` gains
  `channel_order` (`rgb`, `bgr` or null for unknown) and `channel_evidence` (frames checked and
  matched, agreement, confidence); below 90% agreement it stays unknown. A test card also settles
  the RGB565 byte order. The report has a "Channel order" line, and `send_image()` swaps red and
  blue for a BGR screen (RGB when unknown).
- synth: `make_capture(..., raw=..., testcard="rgb"|"bgr")` shows the test card in a few frames;
  `usb-rea demo --device lcd --raw rgb565 --testcard bgr`.

## v0.7.6 (2026-10-31)
A real user's LCD capture as a test, and two fixes it found.
- USBPcap: control IN data that arrives in the "complete" record (stage 3) is read, so VID:PID is
  found in captures where the GET_DESCRIPTOR reply was missed before.
- tests: a trimmed, blanked copy of a real ASUS TUF Gaming LC III LCD capture (shared in
  liquidctl#936) checks the brightness command and the JPEG stream end to end.
- image streams: the per-frame ack is counted per frame (a fixed device->host message between one
  frame's start and the next) instead of over the whole capture, so bursts of acks while no frames
  go out no longer hide it, and the acks are no longer mistaken for replies to a command. `ack`
  gains `frames_acked`.

## v0.7.5 (2026-10-30)
Raw pixel streams to a screen.
- raw image streams: RGB565 and RGB888 pixels with no image file format are found by size. Runs of
  large host->device packets with no pause between them whose payload is a common screen size
  (width x height x 2 or 3), or the region a short draw command sent just before names (x, y, width,
  height or x0, y0, x1, y1 as 16-bit LE/BE fields, or four packed 10-bit fields as on the Turing
  Smart Screen rev A), are frames of a stream when there are at least 3. Partial redraws count with
  a region; one transfer per frame and frames sent back to back are split by the screen size. The
  pixels and draw commands are set aside like JPEG streams, other commands on the endpoint stay.
  `streams` gains `raw`, `header_packet`, `region`, `length_field`, `byteorder` (RGB565 order from
  pixel smoothness), `size_alternatives`, `frame_bytes` and `regions`; the report has a raw variant
  of the "Image stream" section.
- 16-bit header fields: a packet count or index above 255 in a per-packet header is read as a u16
  (`nn nn`, `ii ii`, with `count_width`/`count_endian`, `index_width`/`index_endian`); the driver
  fills it in.
- driver `send_image()` takes a Pillow image (converted to RGB565 in the captured byte order, or
  RGB888) or raw pixel bytes for a raw stream, writes the draw command with the region filled in and
  can redraw part of the screen (`x`, `y`, `size`).
- synthetic raw LCD: `make_capture(..., device="lcd", image_stream=True, raw="rgb565" | "rgb888")`,
  `usb-rea demo --device lcd --raw rgb565`; tests include a Turing Smart Screen rev A fixture written
  from its public protocol description.

## v0.7.4 (2026-10-29)
Image streams to a screen.
- image streams: host->device channels whose packets start a JPEG, PNG or GIF at the same offset in
  at least 3 frames are an image stream (a picture or video for an LCD). Its packets (frames run to
  the image end marker, chunks cut off by the start of the capture are matched by their header) and
  the device's per-frame ack are set aside before anything else, so a brightness write on another
  endpoint is no longer merged with the video. `streams` lists endpoint, format, frames, packets per
  frame, image size (JPEG SOF, PNG IHDR), frame rate, chunk size and padding, header pattern (`nn`
  packet count, `ii` index) and the ack; the report has an "Image stream" section, the CLI demo and
  MCP output list it, and the generated driver gets `send_image(jpeg_bytes)`. Synthetic LCD:
  `make_capture(..., device="lcd", image_stream=True)`, used by `usb-rea demo --device lcd`.

## v0.7.3 (2026-10-28)
Commands that only work in one mode.
- state preconditions: a command the app only sent while a state command (one argument that is a
  lookup table, like `mode 1/2/3`, or on/off) had one value, at least twice and while other commands
  were used in other values, gets `requires` (state, value, count, other values, evidence frames).
  The report, the CLI demo and the MCP output (`states`) list it; the generated driver tracks what it
  set and calls the state command first (`Device(auto_state=False)` raises `StateError` instead).
  Synthetic fan: `make_capture(..., device="fan", states=True)` (color only in mode 3), used by
  `usb-rea demo --device fan`.

## v0.7.2 (2026-10-27)
Handshakes that branch on the device's reply.
- handshake branches: when a later handshake block follows the first one up to a step whose reply
  differs at a byte that is not a token or checksum (a status or mode the device reports) and then
  sends other messages, that step gets `branches` (reply byte offset, each value seen with its count
  and the steps the app sent next, the most common value as `default`). The branch messages are kept
  out of the actions, the report and the CLI demo list the branches, and the driver's `open()` reads
  the byte from the live reply and replays the matching branch, falling back to the most common one
  for a value never captured (`Device.branches` records what was taken). Synthetic fan:
  `make_capture(..., handshake=True, branch=True)` (auth answers "needs calibration" once, and the app
  sends a calibrate step before start); `usb-rea demo --device fan` shows it.

## v0.7.1 (2026-10-26)
Handshake retries and reopens.
- handshake retries: identical messages the app sends again straight away (after no reply or a
  different, busy reply) are one handshake step with the earlier copies under `retries`; the report
  lists them and the driver's `open()` resends such a step up to as many times as the app did when
  the reply times out or does not match.
- handshake reopens: when the app sends the whole handshake again later (device woke up, app
  reconnected), each message matching its step except for the checksum or a new session token,
  that block is kept out of the actions and listed under `reopens`; the report notes it. Synthetic
  fan: `make_capture(..., handshake=True, reopen=True)`.

## v0.7.0 (2026-10-24)
Session handshakes and small levels packed into part of a byte.
- handshakes: host→device messages (and class/vendor control reads) sent before the first action
  marker, that are not background polls and are never sent again, are reported as the session setup
  the vendor app does when it opens the device, each with its reply. A run of 3+ reply bytes reused
  in a later handshake request or in every copy of a command is noted as a session token, a request
  run repeated in the reply as an echo, and a checksum shared by all handshake requests (or replies)
  is recognised. Report: *Handshake* section with frames; JSON/MCP: `handshake`; the driver replays
  it in `Device.open()` before any command, copying tokens from live replies, recomputing request
  checksums and checking the fixed reply bytes. Only fixed linear sequences for now (no retries or
  branching), so the state machine roadmap item stays open
- synthetic fan: `make_capture(..., handshake=True)` opens a session (hello, auth with the token
  from the hello reply, start); `usb-rea demo --device fan` shows it
- small levels in part of a byte: when no whole reading matches a `seen` number (`seen battery 3`),
  the free bits beside named flags or modes, or either nibble of a byte, are tried; fixed reserved
  bits are trimmed off, a level that fits two places is left out with a note, and the driver returns
  the number (`{"charging": True, "battery": 4}`)

## v0.6.1 (2026-10-23)
Decimal readings and numbers in other locales.

- decimal readings: a `seen` value shown with decimals (`seen temp 41.5`) is also matched as
  tenths, hundredths or thousandths of the raw number (raw 415, scale 10), so two markers are
  enough; whole numbers on screen are never read that way
- `seen` markers accept numbers as Windows apps print them in other locales: a decimal comma
  (`seen temp 41,5 °C`) and a thousands separator (`seen rpm 1,180`); a comma followed by a space
  still separates two readings

## v0.6.0 (2026-10-21)
32-bit readings, named device modes and signed values.

- named readings can be 32-bit: four neighbouring reply readings (or three plus a 0x00 high byte,
  for counters below 2**24) are tried as one u32 LE/BE number, so `seen energy 2.968` or
  `seen uptime 86400` can name an energy counter or uptime; report and driver show `u32le`/`u32be`
- named modes / enum values: a `seen` value that is a word (`seen mode silent`, `seen profile gaming`;
  last in the marker or before a comma) is kept as text. A name seen as 2+ different words in 3+
  observations is matched to the reply byte that has one raw value per word and different values for
  different words; when other bits of the byte change on their own, or it holds named flags, only the
  contiguous bits that differ between the words are taken (`bits[4:6] profile: …`). Both bytes of an
  unnamed u16 reading are tried as well. Ambiguous modes and names seen both as numbers and as words
  are left unnamed with a note. Report: `mode: 0x00 = silent, 0x02 = turbo` with an evidence table
  that shows every word; JSON/MCP fields gain `table` (raw → word); `query_<name>()` returns the word,
  or the raw number for a value never seen
- signed readings: when the app showed a negative value (`seen temp -5`), 8/16-bit readings whose top
  bit gets set are also tried as two's complement (`i8`, `i16le`/`i16be`; field `signed`)
- synthetic fan with `observe=True`: the status reply's spare byte reports the current mode
  (`auto`/`silent`/`balanced`/`turbo`) and the markers note it, so `usb-rea demo --device fan` names it

## v0.5.0 (2026-10-20)
Readings and status flags get the names the vendor app shows for them.

- named readings: `usb-rea mark "seen rpm 1180 temp 34"` notes what the vendor app displays. These
  observation markers never become actions or affect diffing/segmentation; they are matched to the
  reply just before (or after) them, and a reply reading that equals them (identity) or fits
  `raw = value * scale + bias` with the leave-one-out guard (3+ observations) gets the name. Two
  neighbouring byte readings are also tried as u16 LE/BE. JSON/MCP fields gain `name` (with
  `scale`/`bias` and the observations in `observed`), and the output a top-level `observations`
  list; the report shows each formula with its frames and marker times plus an *Observations*
  section that lists unmatched values; `query_<name>()` returns e.g. `{"rpm": 1180, "temp": 34, "ok": True}`
- on/off status flags: `seen pump on, alarm off` (also true/false, yes/no) counts as 1/0. A name seen
  both on and off is matched to the single bit of a reply byte reading that is 1 exactly when the app
  said on; several flags can share a byte, two bits that always flip together are left unnamed (note),
  and other changing bits of a flag byte are noted. Report: `bit N: name (1 = on)` and an on/off
  evidence table; observations match e.g. `byte 1 bit 0`; the driver's `query_<name>()` returns booleans
- synthetic fan: `make_capture(..., observe=True)` adds `seen` markers; `usb-rea demo --device fan` uses them

## v0.4.0 (2026-10-19)
The device's answers are decoded too, not only what the vendor app sends.

- device responses: each host query (command, background poll, class/vendor control read such as
  GET_REPORT) is paired with the device→host transfer that answers it, and the replies are decoded:
  constants, echoed query bytes (command id, sequence number), counters, checksums, values fitted to
  the action labels (same leave-one-out guard as commands), and *readings* with their observed range
  for anything that varies on its own. Report section *Device responses* with query/reply frames,
  `responses` in JSON/MCP output, and `query_<name>()` methods in the generated driver that send the
  query and return the decoded reply
- pairing survives a poll sent between a command and its reply (replies go to the query whose delay
  matches its group's typical delay)
- synthetic fan: replies `a5 <cmd> <seq> <arg u16le> <sum8>` and, with `poll=`, a status reply with
  current RPM and temperature, for ground-truth tests

## v0.3.0 (2026-10-18)
Vendor apps that poll the device no longer confuse the analysis.

- background traffic: identical host→device messages sent on a steady rhythm independent of the
  user's clicks (status polls, keep-alives) are detected and set aside before `--labels` splitting
  and diffing; the report gets a *Background traffic (ignored)* section, JSON/MCP output a
  `background` list. Previously a polling vendor app made `--labels` split at the wrong places.
- background polls with a sequence number (a byte counting up by one, optionally with a trailing
  checksum byte) are detected as well; the report shows them with `??` at the changing bytes
- install docs use PyPI (`pip install usb-rea`, `uvx --from usb-rea usb-rea mcp`) instead of git URLs
- releases also publish `server.json` to the official MCP Registry (GitHub OIDC, no token)

## v0.2.1 (2026-10-16)
- multi-packet transactions: actions that send several packets (e.g. write + apply) are inferred as one command; the driver sends all packets in order
- cross-packet checksums (a later packet carrying a checksum of an earlier one)
- fix: `mcp` is now a core dependency, so a plain `pip install usb-rea` gives a working `usb-rea mcp`

- MCP tools: richer descriptions (side effects, privileges, when-to-use) and `pydantic.Field` parameter
  descriptions so Glama TDQS can score the schema; analysis tools accept the same `labels` string/file
  as the CLI for marker-free captures

## v0.2.0 (2026-10-15)
Wireshark dissector generator, HID descriptor decoding, wider inference, marker-free captures.

- `usb-rea dissector` (MCP tool `wireshark_dissector`): generate a Wireshark Lua dissector for the inferred protocol:
  command names in the Info column, decoded values, counters, lookup labels, checksum verification with expert info;
  tested against real tshark 4.4 in CI. `usb-rea demo` now writes `<device>.lua` too
- synthetic captures: submission and completion now share one URB id and use proper usbmon data flags,
  so Wireshark pairs requests with responses (GET DESCRIPTOR responses and VID/PID are decoded)
- `--labels`: analyse plain Wireshark/USBPcap captures without markers by splitting traffic at the pauses between clicks
- inference: 32-bit LE/BE linear values and packed bitfields (contiguous bits beside non-zero const bits,
  including 12-bit spans across two LE bytes); synthetic `dial` device + encode round-trip tests
- HID report descriptor decoder (`usb-rea hid`, MCP tool `hid_descriptor`): items, reports, bit-exact fields,
  report IDs, Push/Pop, extended usages, payload decoding; checked against the HID 1.11 boot mouse/keyboard descriptors
- reports include a HID section and tag each inferred command with its HID report when the capture has GET_DESCRIPTOR 0x22
- Dockerfile and glama.json so the MCP server can be listed on Glama
- `usb-rea demo --device dial` (32-bit value + bitfield demo); README capability table, MCP tool list and roadmap
  updated for 32-bit/bitfield inference and `hid_descriptor`
- registry metadata: `server.json` (official MCP Registry, `mcp-name` marker in README) and `smithery.yaml`
- listed on Glama (score badge in README); MCP install snippets now use the git URL so they work before the PyPI release

## v0.1.0 (2026-10-14)
First public release.

- pcap/pcapng parser for Linux usbmon (DLT 189/220) and Windows USBPcap (DLT 249), pure Python
- action markers (`usb-rea mark`) and per-action diffing with background-traffic filtering
- inference: constants, command ids, linear 8/16-bit LE/BE values, multi-value actions, lookup tables,
  rolling counters, sum/xor/CRC8/CRC16 checksums; leave-one-out guard against coincidental fits
- Markdown evidence report: every claim linked to Wireshark frame numbers
- standalone pyusb driver generator (bulk/interrupt and control/HID SET_REPORT)
- confirmed-only replay, CLI, MCP server (capture, mark, diff, report, scaffold, replay)
- validation: synthetic devices, liquidctl Kraken X, rivalcfg Rival 100, public Wireshark captures
