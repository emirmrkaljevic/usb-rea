# Case study: EPOS | Sennheiser GSP 370 (1395:009a)

A ground-truth check against HeadsetControl's
[`sennheiser_gsp370.hpp`](https://github.com/Sapd/HeadsetControl/blob/master/lib/devices/sennheiser_gsp370.hpp)
(GPL-3.0). I do not own the headset: I wrote a synthetic usbmon capture from what that file
describes, ran `usb-rea` on it and compared the generated driver against HeadsetControl.

## The protocol

The GSP 370 dongle (`1395:009a`) exposes device settings over its CDC ACM serial interface
(interface 4, 921600 baud), carried as USB bulk OUT/IN transfers with Bluetooth-HCI-style vendor
frames (opcode `0xFCxx`):

* Command: `01 <opcode> fc <param_len> <params...>`
* Reply: `04 0e <len> 01 <opcode> fc <status> <values...>`
* Unrelated dongle events (`04 e9 00`, `04 e8 00`) can arrive on the IN pipe while waiting for a
  reply.
* **Battery poll** (opcode `0x9C`, no params): returns an 8-byte online reply
  `04 0e 05 01 9c fc 00 <pct>` (`pct` 0..100), or a shorter 7-byte offline reply
  `04 0e 04 01 9c fc 0c` (status `0x0C`, no battery byte) when the headset is switched off.
* **Sidetone** (two commands, 100 ms gap): a prepare command (`0xA1` for level 0, `0xA0` for
  non-zero levels), followed by `0xA2 <dev_level>` where `0` maps to `0x00` and `1..128` maps
  linearly to `0x06..0x10` (`6 + (level - 1) * 10 // 127`, leaving a gap between `0x00` and
  `0x06`).

The capture (`tests/test_case_sennheiser_gsp370.py`) records ten battery polls (seven online, three
offline, with `04 e9 00` and `04 e8 00` events interleaved before three replies) and eight
sidetone changes across `0..128`. Bulk endpoints `0x02` OUT and `0x82` IN are assumed.

## What usb-rea recovered

* **Sidetone** (2-packet transaction, 110 ms pause before packet 2):
  * Packet 1 (`01 ?? fc 00`): byte 1 inferred as an on flag (`0xa0` if `value != 0`, else `0xa1`).
  * Packet 2 (`01 a2 fc 01 ??`): byte 4 inferred as a linear non-zero range (`round(value * 0.07874 + 5.92126)`) with `0 -> 0x00` in the override table, so unseen intermediate levels work without failing a lookup.
* **Battery poll** (`01 9c fc 00`, every 1 s):
  * All 10 of 10 queries paired: 7 online 8-byte replies with `battery` named at byte 7 (`u8 = raw`), and 3 shorter 7-byte offline replies (`04 0e 04 01 9c fc 0c`) set aside as `absent` (`battery unavailable`).
  * Unrelated `04 e9 00` and `04 e8 00` IN events flagged with `skip_other = True`.

The generated driver sends the exact two-packet sidetone sequence (including for unseen levels like
50), skips interleaved `04 e9 00` / `04 e8 00` events when polling battery, decodes online
percentages, and returns `battery = None` (`ok = True`, `absent = "battery unavailable"`) on the
7-byte offline reply.

## What it showed

Two fixes came out of this headset:

1. **Shorter absent replies and unrelated IN packets before replies.** Before, `pair()` only kept
   IN transfers matching the dominant 8-byte reply length, dropping all three 7-byte offline
   replies so `find_absent()` never saw them and `seen battery unavailable` went unmatched.
   `pair()` now pairs alternate-length replies that share constant header bytes with the dominant
   replies, `find_absent()` records the alternate length, `parse()` checks `absent` before
   rejecting short packets, and `_query()` skips unrelated IN packets when `skip_other` is set.
2. **Zero-off with a linear non-zero range.** Because `0 -> 0x00` jumps to `1 -> 0x06`, a plain
   linear fit over all points failed and `sidetone [packet 2]` fell back to a fixed lookup table
   that rejected unseen levels. `infer.py` now fits the linear range over non-zero values when `0`
   maps to a distinct off byte and keeps `0` in the field's override table.

## Limits

* The dongle uses CDC ACM serial framing (including baud rate setup and a 500 ms settle time on
  open); this capture models the bulk OUT/IN data stream directly rather than the CDC ACM
  `SET_LINE_CODING` control transfers.
* Integer floor division in HeadsetControl (`6 + (level - 1) * 10 // 127`) and rounding in the
  inferred linear formula can differ by 1 at a few intermediate levels (captured levels are sent
  as captured).
