# Redragon / E-YOOSO X-39 PRO (36b7:fd13)

Packets were written from the protocol notes of
[x39ctl](https://github.com/DeoMatiz/x39ctl) (MIT), mainly
[`docs/protocol.md`](https://github.com/DeoMatiz/x39ctl/blob/main/docs/protocol.md) and the
packet builders in `src/x39ctl/transport.py`. They are synthetic frames in the documented format,
not a capture from the device. The test sends them as HID feature reports (SET_REPORT, report
type 3).

## What the wire traffic looks like

Configuration uses feature reports on the vendor collection (usage page `0xffa0`). A packet
starts with the report id and an opcode: `f5` enter/leave configuration mode, `f3` write,
`f2` read, `f1` commit.

- **Enter / leave configuration mode:** `02 f5 00 ...` and `02 f5 01 ...` (16 bytes).
- **Short register write:** `02 f3 <addr lo> <addr hi> <len> 00 00 00 <payload>`, with the
  payload starting at byte 8. The address is 16-bit little-endian.
  - DPI stage `i` of profile 0: address `0x42 + 4 + 6 * (i - 1)`, length 5, payload
    `01 <x lo> <x hi> <y lo> <y hi>`. Up to 16000 DPI the code is `DPI / 50`.
  - Active DPI stage of profile 0: address `0x42`, length 1, payload = stage - 1 (0-based).
  - LED record of profile 0: address `0x0449`, length 7, payload
    `R G B C1 <9 - brightness> C2 speed`.
- **Commit:** `02 f1 02 <mask>`. DPI writes are followed by masks `02` and `10`, single-profile
  LED writes by mask `10`.

Every action in the test is `enter`, the write, the commit packets, `leave`.

## What usb-rea recovered

- `dpi stage <n> <dpi>`: the stage number moves the address byte 2 (`6 * stage + 64`), and the
  DPI is `DPI / 50` in bytes 9 and 11. The generated packets match x39ctl for DPI values that
  were not captured (1200 and 2400).
- `active stage <n>`: byte 8 = stage - 1.
- `lighting #<rrggbb> <brightness>`: R, G, B at bytes 8-10 and the inverted brightness
  `9 - brightness` at byte 12.
- The commit packets `02 f1 02 02`, `02 f1 02 10` and the leave packet `02 f5 01` are kept as
  later packets of each command.
- Each write gets a note such as: `register-block write (X-39 PRO layout): little-endian address
  at bytes 2-3 = 0x0046, 0x004c, length at byte 4 = 5, payload at bytes 8-12`.

## Fixes that came out of it

- **Commit and mode packets shared by several commands (`actions.py`, `infer.py`):** the second
  DPI commit `02 f1 02 10` and the leave packet `02 f5 01` are sent once per action by every
  command, at a steady pace, so they were taken for periodic background polls and dropped. A
  fixed packet that every action sends once, at the same step counted from the end of the
  action and shortly after the packet before it, now stays part of the command, and a chain of
  such trailing packets is rescued from the end inwards.
- **Register-block writes (`infer.py`):** writes of the form opcode, address, length, payload
  are now pointed out in the report, with the address, length and payload bytes.

## Limits

- The enter packet `02 f5 00` at the start of every action is not part of the recovered
  commands.
- Only profile 0 and DPI values up to 16000 are in the test. Above 16000 the X-39 PRO stores
  `0x8000 | (code - 0xa0)`, which is not covered.
- Button maps and macros use the larger report `04` with 16-bit length fields and are not covered.

## Run it yourself

```bash
pytest tests/test_case_redragon_x39_pro.py
```
