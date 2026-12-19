# Case study: Lian Li Uni SL (0cf2:a100)

A ground-truth check against liquidctl's
[`lianli_uni.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/lianli_uni.py)
(commit `292dc56`, GPL-3.0-or-later). I do not own the hub: I wrote a synthetic usbmon capture
from what that file describes, ran `usb-rea` on it and compared the generated driver against
liquidctl.

## The protocol

The Lian Li Uni SL controller (`0cf2:a100`, also `0cf2:7750`) uses 65-byte HID reports starting
with report ID `0xE0`:

* **Auto PWM mode** (channels 1..4): `e0 10 31 <0x11 << (ch - 1)> 00 ...` (`0x11`, `0x22`, `0x44`,
  `0x88`).
* **Fixed fan speed** (two packets, 100 ms gap):
  1. Disable PWM sync on the channel: `e0 10 31 <0x10 << (ch - 1)> 00 ...` (`0x10`, `0x20`,
     `0x40`, `0x80`).
  2. Set fixed speed: `e0 <ch + 31> 00 <speed_byte> 00 ...`, where `0%` sends `40` (`0x28`) and
     `1..100%` sends `int((800 + 11 * pct) / 19)`.
* **Fan RPM polling**: HID `GET_REPORT` Input report `0xE0` (setup `a1 01 e0 01 00 00 41 00`),
  returning a 65-byte report with four big-endian 16-bit RPM readings at bytes 1-2, 3-4, 5-6 and
  7-8.

The capture (`tests/test_case_lianli_uni.py`) records auto mode for all four channels, thirteen
fixed-speed changes across channels 1..4 and `0..100%`, and four `GET_REPORT` RPM polls (16
observations). Interrupt OUT endpoint `0x01` is assumed.

## What usb-rea recovered

* **Auto fan** (`e0 10 31 ?? 00 ...`): byte 3 inferred as lookup `1->0x11, 2->0x22, 3->0x44, 4->0x88`.
* **Fan speed** (2-packet transaction, 110 ms pause before packet 2):
  * Packet 1 (`e0 10 31 ?? 00 ...`): byte 3 inferred as `1 << round(ch * 1 + 3)` (`0x10 << (ch - 1)`).
  * Packet 2 (`e0 ?? 00 ?? 00 ...`): byte 1 inferred as `ch + 31`, and byte 3 inferred as a linear
    non-zero range with `0 -> 40` (`0x28`) in the override table.
* **GET_REPORT Input 0xe0** (65-byte control IN): all 4 replies paired and all 16 observations
  matched, naming `fan1` (bytes 1-2), `fan2` (bytes 3-4), `fan3` (bytes 5-6) and `fan4` (bytes
  7-8) as big-endian `u16` (`raw`).

The generated driver sends the exact two-packet fixed-speed sequence (including unseen speeds like
35% and 55%), sends the auto-mode mask, and decodes all four fan RPM channels from `GET_REPORT`.

## What it showed

Two fixes came out of this controller:

1. **HID replies and status reports longer than 64 bytes.** `responses.py` previously capped all
   IN replies at `MAX_REPLY = 64` to keep bulk data streams out. That dropped every 65-byte HID
   report (1-byte report ID + 64-byte payload), so `GET_REPORT Input 0xe0` was ignored and 0 of 16
   observations matched. `reply_size_ok()` now keeps the 64-byte cap on bulk IN while allowing
   interrupt and control IN replies and status reports up to 512 bytes.
2. **Near-intercept zero-off linear fits.** Because `0% -> 40` is only 1 below the non-zero linear
   intercept (`~41.6`), `_fit_linear` previously accepted an off-by-one full fit (`0.59 * x + 41`)
   that missed both `0%` and intermediate values like `50%`. When a full fit misses `0` and the
   non-zero samples fit a line exactly, `infer.py` now prefers that non-zero fit with `0` in the
   override table.

## Limits

* Integer floor division in liquidctl (`(800 + 11 * pct) // 19`) and rounding in the inferred
  linear formula can differ by 1 at a few unseen intermediate speeds.
* Other Uni hub variants (`AL`, `SL-Infinity`, `SL V2`, `AL V2`) use different PWM command bytes
  (`0x42`/`0x62`), different speed formulas, and RPM offset 2 on V2 hubs; each variant needs its
  own capture.
* `auto fan` byte 3 (`0x11 << (ch - 1)`) is inferred as a 4-entry lookup covering the four
  channels on the hub.
