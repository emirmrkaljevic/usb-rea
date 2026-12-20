# Corsair Commander Pro (1b1c:0c10)

Packets were written from what liquidctl's
[`commander_pro.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/commander_pro.py)
driver sends and receives on 64-byte HID interrupt OUT (`EP 0x01`) and 16-byte HID interrupt IN
(`EP 0x81`) endpoints. The same protocol covers the Corsair Obsidian 1000D (`1b1c:1d00`) and
the LED subset of the Lighting Node Pro (`1b1c:0c0b`) and Lighting Node Core (`1b1c:0c1a`).

## What the wire traffic looks like

- **Initialization handshake:** four queries at startup:
  - `0x02` (`GET_FIRMWARE`) -> `00 <maj> <min> <patch>`
  - `0x06` (`GET_BOOTLOADER`) -> `00 <maj> <min>`
  - `0x10` (`GET_TEMP_CONFIG`) -> `00 <t1> <t2> <t3> <t4>`
  - `0x20` (`GET_FAN_MODES`) -> `00 <f1..f6>`
- **Status polls:**
  - `0x11 <probe>` -> `u16be / 100` at bytes 1-2 (temperature probes 1-4 in C).
  - `0x21 <fan>` -> `u16be` at bytes 1-2 (fan 1-6 RPM).
  - `0x12 <rail>` -> `u16be / 1000` at bytes 1-2 (`+12V`, `+5V`, `+3.3V` rails in V).
- **Commands** (each answered by a 16-byte `0x00` ACK):
  - Fixed fan speed: `[0x23, fan_idx, duty]` (0..100%).
  - Fan control mode: `[0x28, 0x02, fan_idx, mode]` (`0x00` off, `0x01` DC, `0x02` PWM).
  - Fixed LED color (5-packet transaction):
    1. `[0x37, ch]` (reset LED channel)
    2. `[0x34, ch]` (begin LED effect)
    3. `[0x38, ch, 0x01]` (hardware mode)
    4. `[0x35, ch, start_led, num_leds, 0x04, 0x01, 0x01, 0x00, 0xFF, r, g, b]` (effect)
    5. `[0x33, 0xFF]` (commit)
  - LED off (4-packet transaction): sends `0x37`, `0x34`, `0x38`, and `0x33 0xFF` without `0x35`.

## What usb-rea recovered

Running the capture with `seen` markers and action labels (`fan <ch> <duty>`, `fan1_dc/pwm/off`,
`led_color <ch> <r> <g> <b>`, `led1_off`) recovered:

- All four initialization handshake exchanges.
- Fixed fan speed (`0x23 <ch-1> <duty>`) and all three fan control modes.
- The 5-packet `led_color` sequence with `channel - 1` carried across packets 1-4, RGB bytes
  at offsets 9-11 of packet 4, and the `0x33 0xFF` commit in packet 5.
- The 4-packet `led1_off` sequence from a single captured sample.
- All seven sensor polls (`temp1`, `temp2`, `fan1_rpm`, `fan2_rpm`, `rail_12v`, `rail_5v`,
  `rail_3v3`) as exact zero-bias `u16be` readings at bytes 1-2.
- A generated `driver.py` that replayed the handshake, sent unseen channel/duty and channel/RGB
  sequences, and decoded unseen temperatures, fan RPMs, and voltage rails.

## Two fixes that came out of it

1. **Exact reading matches before correlated linear fits (`responses.py`):**
   When all three voltage rails (`+12V`, `+5V`, `+3.3V`) drifted slightly together across five
   poll cycles, `name_readings()` checked `seen` names in insertion order and let `rail_12v`
   claim byte 2 of the `+3.3V` reply with a coincidental nonzero-bias linear fit before `rail_3v3`
   was checked for its exact `u16be / 1000` match. `name_readings()` now runs an exact-match pass
   (split decimal, zero-bias scaled integer, PMBus LINEAR11) across all numeric `seen` names
   before falling back to arbitrary linear fits.
2. **Single-sample multi-packet fixed commands (`infer.py`):**
   `led1_off` sends a fixed 4-packet sequence (`0x37`, `0x34`, `0x38`, `0x33`) and is naturally
   captured once. `infer.py` previously truncated any multi-packet action with `len(ok) < 2` to
   its first packet, dropping packets 2-4. It now falls back to packet 1 only when multiple samples
   of an action disagreed on the transaction shape (`len(items) >= 2 and len(ok) < 2`).

## Limits

- Six-point temperature/RPM fan curves (`0x25`, twelve `u16be` values in one report) and chained
  multi-effect LED queues (up to eight `0x35` packets before `0x33 0xFF`) were not exercised in
  this capture.

## Run it yourself

```bash
pytest tests/test_case_corsair_commander_pro.py
```
