# ASUS Aura LED Controller (0b05:19af, 0b05:1939, 0b05:18f3)

Packets were written from liquidctl's
[`aura_led.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/aura_led.py)
(`AuraLed`) driver (GPL-3.0-or-later). They are synthetic 65-byte HID interrupt OUT/IN frames
(report id `0xec`), not a hardware capture.

## What the wire traffic looks like

- **Initialization handshake:** firmware query `ec 82 ...` -> 65-byte reply `ec 02 <ASCII version>...`,
  followed by `end_direct` (`ec 35 00 00 00 00 ...`).
- **Single-channel effect-mode lighting (5 packets per command):**
  1. `start_seq1`: `ec 35 <channel_type> 00 00 <mode>` (`0` for RGB bus `led1`, `1` for ARGB bus `led2`..`led4`).
  2. `start_seq2`: `ec 36 00 <channel_id> 00` followed by `rgb_offset * 3` zero bytes and `R G B`:
     - `led1`: `channel_id = 0x01`, RGB at bytes 5-7
     - `led2`: `channel_id = 0x02`, RGB at bytes 8-10
     - `led3`: `channel_id = 0x04`, RGB at bytes 11-13
     - `led4`: `channel_id = 0x08`, RGB at bytes 14-16
  3. `end_seq2`: `ec 3f 55 00 00 ...`
  4. `end_seq1`: `ec 35 00 00 01 05 ...`
  5. `end_seq2`: `ec 3f 55 00 00 ...`

## What usb-rea recovered

- The firmware query handshake (`ec 82` -> `ec 02 ...`).
- `led1 static #<rrggbb>`: 5-packet transaction with RGB at bytes 5-7 of packet 2 and all three
  trailing commit packets (`end_seq2`, `end_seq1`, `end_seq2`) preserved.
- `led1 mode <code>`: 5-packet transaction with the mode code at byte 5 of packet 1.
- `argb static <ch> #<rrggbb>`: 5-packet transaction with `channel_id = 1 << (ch - 1)` at byte 3
  of packet 2 and per-channel RGB slots at stride 3 (`bytes 8-10`, `11-13`, `14-16`).
- Generated packets match `aura_led.py` byte for byte on unseen colors, modes, and ARGB channels.

## Fixes that came out of it

- **Repeated trailer chains (`infer.py`):** `end_seq2` appears twice in every command's trailing
  commit sequence (`end_seq2 -> end_seq1 -> end_seq2`). `_trailers()` now walks back through
  short-gap `bg` chains to verify they are anchored to a non-background command packet instead of
  requiring every copy's immediate predecessor to be non-background.
- **Multi-byte per-channel slots (`infer.py`):** `_slots()` previously required exactly one active
  byte per channel. It now handles multi-byte per-channel records (such as RGB triplets at stride 3).

## Limits

- `end_direct` (`ec 35 00 00 00 00 ...`) has the same payload as `led1 mode 0` (`off`), so it is
  not kept as a separate handshake step.
- Direct-mode per-LED streaming (`ec 40`) and `sync` multi-channel writes are not covered in this
  test.

## Run it yourself

```bash
pytest tests/test_case_asus_aura_led.py
```
