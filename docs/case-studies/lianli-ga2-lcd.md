# Lian Li GA II LCD (0416:7395)

**Honesty note.** This is not a capture from my own hardware. The packets were written from
liquidctl's
[`ga2_lcd.py`](https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/ga2_lcd.py)
(`GA2LCD`) driver (GPL-3.0-or-later) at commit `292dc56`. They are synthetic interrupt
transfers, not a hardware capture. The whole run is a test in CI:
[`tests/test_case_lianli_ga2_lcd.py`](../../tests/test_case_lianli_ga2_lcd.py).

## The protocol, per the reference

* Writes are interrupt OUT reports.
* A command with no data is 7 bytes: `01 <cmd> 00 00 00 00 00`.
* A command with data is 64 bytes: `01 <cmd> 00 00 00 <length>`, then the data from byte 6.
* Fixed fan speed: command `8b`, data `00 <duty>`. Fixed pump speed: command `8a`, data `00 <duty>`.
* Status comes from the handshake command `81`. The reply is 64 bytes and starts with `01 81`,
  with length `07` at byte 5. Fan rpm is a big-endian 16-bit value at bytes 6-7, pump rpm is a
  big-endian 16-bit value at bytes 8-9, and the liquid temperature is byte 11 + byte 12 / 10.

## The "capture"

The handshake poll `01 81 00 00 00 00 00` is sent every half second, and each poll is followed by
its reply. Between the polls there are 14 labelled `fan <duty>` and `pump <duty>` actions. Some
replies are labelled with the fan rpm, pump rpm and liquid temperature they carry.

## What usb-rea recovered

| Command | Result |
|---|---|
| `fan` | `01 8b`, length `02` at byte 5, `00` at byte 6, and the duty percent at byte 7, padded to 64 bytes |
| `pump` | `01 8a`, length `02` at byte 5, `00` at byte 6, and the duty percent at byte 7, padded to 64 bytes |

The handshake poll was set aside as a background poll. Its reply decoded fan rpm and pump rpm as
big-endian 16-bit readings, and the liquid temperature as byte 11 plus byte 12 / 10.

The generated driver matches liquidctl for captured duties and for duties that were never
captured (fan 37, pump 63). It decodes an unseen handshake reply the same way liquidctl does.

## Limits

* Lighting commands (`83` for the pump, `85` for the fans) and the firmware version query
  (`86`) were not part of this capture.
* The screen is not covered. liquidctl says the panel is driven by H.264 video and does not
  implement it.

## Run it yourself

```bash
pytest tests/test_case_lianli_ga2_lcd.py
```
