# NZXT Control Hub (1e71:2022)

**Honesty note.** This is not a capture from my own hardware. The packets were written from
liquidctl's
[`control_hub.py`](https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/control_hub.py)
(`ControlHub`) driver (GPL-3.0-or-later) at commit `292dc56`. They are synthetic interrupt
transfers, not a hardware capture. The whole run is a test in CI:
[`tests/test_case_nzxt_control_hub.py`](../../tests/test_case_nzxt_control_hub.py).

## The protocol, per the reference

* Writes are interrupt OUT reports, padded with zeros to 64 bytes.
* Fixed fan duty (`_write_fixed_duty`): `62 01 <1 << channel>` and the duty percent at byte
  `3 + channel`, so fan 1 is byte 3 and fan 5 is byte 7.
* Fixed colour: `26 04 <channel byte> 00`, then the colour 24 times in GRB order. That packet is
  76 bytes, longer than the usual 64. The channel bytes are led1 `02`, led2 `01`, led3 `04`,
  led4 `08`, led5 `10`.
* After a fixed colour, liquidctl applies it: `26 06 <channel byte> 00 01 00 00 18 00 00 80 00 32
  00 00 01 00 00`, padded to 64 bytes.
* The status report starts with `67 02`. Fan control modes are at byte 16, fan rpm as
  little-endian 16-bit values from byte 24, fan duty from byte 40, and the noise level at byte 56.

## The "capture"

Initialisation writes, then 15 labelled `fan <n> <duty>` actions covering all five fans, then 25
labelled `led <n> color <r> <g> <b>` actions covering all five LED channels. Status reports arrive
every half second. Some of them are labelled with the fan rpm, fan duty and noise values they
carry.

## What usb-rea recovered

| Command | Result |
|---|---|
| `fan` | `62 01`, the channel as `1 << (fan - 1)` in byte 2, and the duty at byte `3 + (fan - 1)` |
| `led color` | a 76-byte packet `26 04` with the channel lookup 1 -> `02`, 2 -> `01`, 3 -> `04`, 4 -> `08`, 5 -> `10`, and g r b repeated in every triplet from byte 4 to byte 75 |
| `led color` packet 2 | `26 06`, the apply constants, and the channel byte |

The status report decoded fan 1 to 3 rpm as `u16le`, all five fan duties, and the noise level.

The generated driver matches liquidctl for all five fans, a duty that was never captured (37),
all five LED channels, and a colour that was never captured. It decodes an unseen status report
the same way liquidctl does.

## Limits

* Byte 2 of the apply packet is described as `xor8` of the first packet from byte 2 to the end.
  That is not a checksum in the protocol. It comes out equal to the channel byte only because the
  24 repeated GRB triplets cancel in an XOR, so the driver still writes the right channel byte.
* Fan 4 and fan 5 rpm were 0 in this capture (no fan connected there), so those two rpm fields
  were not decoded. The fan control mode bytes were constant and stayed constants.
* Animated colour modes (`2a 04`) were not part of this capture.

## Run it yourself

```bash
pytest tests/test_case_nzxt_control_hub.py
```
