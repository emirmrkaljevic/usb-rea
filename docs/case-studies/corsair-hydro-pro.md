# Corsair Hydro H100i / H115i / H150i Pro (1b1c:0c15, 0c13, 0c12)

Packets were written from what liquidctl's
[`asetek_pro.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/asetek_pro.py)
(`HydroPro`) driver sends and receives over USBXpress vendor control transfers on EP0 and bulk
OUT/IN transfers on endpoints `0x01` / `0x81`. The driver covers the sixth-generation Asetek
coolers sold by Corsair: H100i Pro (`1b1c:0c15`), H115i Pro (`1b1c:0c13`) and H150i Pro
(`1b1c:0c12`).

## What the wire traffic looks like

- **Connect and init:** zero-length vendor control OUT `clear_to_send` (`40 02 02 00 00 00 00 00`)
  and `flush_buffers` (`40 02 01 00 00 00 00 00`), default pump mode `32 01`, and firmware
  version query `aa` returning 7 bytes.
- **Status polls** (five short bulk OUT/IN exchanges per cycle):
  - `a9` -> 6 bytes: `liquid_temp = byte 3 + byte 4 / 10`.
  - `41 00` -> 6 bytes: `fan1_rpm` as `u16be` at bytes 4-5.
  - `41 01` -> 6 bytes: `fan2_rpm` as `u16be` at bytes 4-5.
  - `33` -> 4 bytes: `pump_mode` at byte 3 (`0` quiet, `1` balanced, `2` performance).
  - `31` -> 5 bytes: `pump_rpm` as `u16be` at bytes 3-4.
- **Fan fixed speed:** `42 <ch - 1> <duty>` (3 bytes, 32-byte reply).
- **Pump mode:** `32 <mode>` (2 bytes, 5-byte reply).
- **Fixed color** (2 packets): `56 02 <r> <g> <b> <r> <g> <b>` (the color is repeated twice)
  followed by `55 01`.
- **Pulse color** (3 packets): `56 01 <r> <g> <b>`, speed `53 37` (normal), then commit `52 01`.

## What usb-rea recovered

Running the capture with `fan <ch> <duty>`, `pump <mode>`, `color #<rrggbb>`, `pulse #<rrggbb>`
and `seen` observations for all five sensors recovered:

- The opening handshake: both zero-length USBXpress control OUT transfers and the `aa` firmware
  query with its expected reply.
- `fan` with channel `ch - 1` at byte 1 and duty at byte 2, generalizing to unseen channel 3
  (H150i Pro).
- `color` as a 2-packet transaction repeating the RGB bytes at offsets 2-4 and 5-7 before `55 01`,
  labelled directly with `#RRGGBB` hex colors.
- `pulse` as the full 3-packet transaction (`56 01 <r> <g> <b>`, `53 37`, `52 01`).
- All five status readings from the five distinct polls: split-decimal `liquid_temp`, `u16be`
  `fan1_rpm`, `fan2_rpm` and `pump_rpm`, and the 3-state `pump_mode` enum.
- A generated `driver.py` that emits exact wire bytes for unseen channels, duties and colors and
  parses unseen replies for all five polls.

## Fixes that came out of it

1. **Word modes matched before fallback linear numeric fits (`responses.py`):** `pump_rpm` rises
   with `pump_mode` (quiet -> balanced -> performance), so the fallback nonzero-bias linear pass
   claimed byte 3 of the `33` poll for `pump_rpm` before `name_mode()` ran, leaving `pump_mode`
   unnamed. Exact word-mode bijections now run right after exact numeric matches and before
   fallback linear/curve/level fits.
2. **Multi-value command steps kept out of background (`model.py`):** `Action.name` called
   `split_label()` instead of `split_values()`, so every sample of `pulse #rrggbb` (or
   `pulse r g b`) had a different `.name`. That bypassed `_command_step()` in `actions.py`,
   which then dropped the fixed `52 01` commit packet of `pulse` as a periodic background poll.
   `Action.name` now uses `split_values()`.
3. **Hex color labels (`model.py`):** `split_values()` now expands `#RRGGBB` tokens in action
   labels (such as `color #ff0000` or `led 1 #00ff88`) into three RGB values.

## Limits

- Multi-point fan curves (`0x40`), multi-color `shift`/`blinking` sequences and `alert` mode
  were not exercised.
- Pulse speed was captured at `normal` (`0x37`) only, so byte 1 of packet 2 is a constant rather
  than a speed parameter.

## Run it yourself

```bash
pytest tests/test_case_corsair_hydro_pro.py
```
