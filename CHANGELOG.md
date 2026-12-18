# Changelog

## Unreleased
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
