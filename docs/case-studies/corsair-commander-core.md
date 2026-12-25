# Corsair Commander Core (1b1c:0c1c)

Packets were written from what liquidctl's
[`commander_core.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/commander_core.py)
(`CommanderCore`) driver sends and receives over HID interrupt endpoints `0x01` (96-byte OUT
reports, byte 0 always `0x08` after report ID `0x00`) and `0x81` (96-byte IN replies starting
with `00 <cmd[0]> 00`).

## What the wire traffic looks like

- **Initialization handshake**:
  - Wake: `08 01 03 00 02` -> `00 01 00`.
  - Get firmware: `08 02 13` -> `00 02 00 <major> <minor> <patch>`.
- **Endpoint-based reads and writes** (3-packet open / transfer / close transactions):
  - Open endpoint: `08 0d 00 <mode...>` -> `00 0d 00`.
  - Read initial: `08 08 00 01` -> `00 08 00 <data_type: 2B> <payload...>`.
  - Write: `08 06 00 <len: u16le> 00 00 <data_type: 2B> <payload...>` -> `00 06 00`.
  - Close endpoint: `08 05 01 00` -> `00 05 00`.
- **Speed polls** (mode `0x17`, data type `06 00`): `<count=7>` followed by seven `u16le` RPM
  values (pump, fan1..fan6).
- **Hardware speed mode** (mode `60 6d`, data type `03 00`): `<count=7>` followed by seven mode
  bytes (`0x00` fixed percent, `0x02` curve percent).
- **Fixed duty writes** (mode `61 6d`, data type `04 00`): `<count=7>` followed by seven `u16le`
  duty values (`0..100`).
- **Sleep**: `08 01 03 00 01` -> `00 01 00`.

## What usb-rea recovered

Running the capture with `fan1_mode fixed`, `fan1_mode curve`, `pump`, `fan1`, `fan2`,
`sleep` and `seen` RPM observations recovered:

- The 2-step wake and firmware handshake (`08 01 03 00 02` and `08 02 13`).
- All five 3-packet endpoint transactions (`open -> write -> close`): `fan1_mode fixed`,
  `fan1_mode curve`, `pump`, `fan1` and `fan2`, with `u16le` duty fields at the right channel
  offsets, plus the single-packet `sleep` command.
- The periodic `08 08 00 01` speed poll and all three `u16le` RPM readings (`pump_rpm`,
  `fan1_rpm`, `fan2_rpm`).
- A generated `driver.py` that replays the wake/firmware handshake, emits exact 96-byte
  3-packet transactions for unseen duties and modes, and decodes unseen RPM replies.

## Limits

- Multi-packet reads (`08 08 00 02` / `08 08 00 03`), multi-point temperature/duty fan curves
  (mode `62 6d`), and temperature endpoint polls (mode `0x21`, which share the same `08 08 00 01`
  read packet after a different open packet) were not exercised in this capture.

## Run it yourself

```bash
pytest tests/test_case_corsair_commander_core.py
```
