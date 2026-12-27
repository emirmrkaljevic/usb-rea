# Corsair H110i GT (1b1c:0c04)

**Honesty note.** This is not a capture from my own hardware. The packets were written from
liquidctl's
[`coolit.py`](https://github.com/liquidctl/liquidctl/blob/292dc561361cfbc0cdee155c26662131fe160989/liquidctl/driver/coolit.py)
(`Coolit`) driver (GPL-3.0-or-later) at commit `292dc56`. They are synthetic interrupt reports, not
a hardware capture. The whole run is a test in CI:
[`tests/test_case_corsair_h110i_gt.py`](../../tests/test_case_corsair_h110i_gt.py).

## The protocol, per the reference

* A data package is `<sequence> <opcode> <command> <params>`. Sequence numbers run 1..31 and roll
  over to 1.
* A single package is sent with its length in front. liquidctl builds it in a 64-byte buffer and
  assigns the package into `buf[1:]`, which shrinks the buffer, so these writes are 5 bytes.
* Several packages go out together in one 64-byte report.
* `set_fixed_speed('fanN', duty)` rewrites both fans from stored state. For each fan it sends
  select (`06 10 <index>`), mode (`06 12 02`, fixed duty) and duty (`06 13 <byte>`,
  `fraction_of_byte(duty)` = `round(duty * 255 / 100)`). Then one 64-byte report selects the pump
  (`06 10 02`) and sets its rpm (`08 14 2e 09`, the quiet default).
* `get_status()` sends one 64-byte report with seven packages: read temperature, then select and
  read rpm for fan 1, fan 2 and the pump.

## The "capture"

21 labelled `fan1 <duty>` and `fan2 <duty>` actions, with some duties repeated and the other fan's
stored duty changing in between, so the stored duty of the other fan does not follow the label.
Between actions the status poll goes out twice. The sequence number keeps counting through the
polls and rolls over from 31 to 1 several times, including inside single transactions.

## What usb-rea recovered

* Two commands, `fan1` and `fan2`, each a 7-packet transaction.
* Byte 1 of every packet is a sequence counter, `+1` per packet, that wraps `1..31`, with offset
  `+1` because the capture starts at 2. The second sequence byte of the last packet (byte 5) is the
  same counter one step ahead.
* `fan1` duty in packet 3 as `round(duty * 2.55)`, and `fan2` duty in packet 6 as a near-linear fit
  within one of `fraction_of_byte`.
* The generated driver counts the sequence up across both commands and rolls over from 31 to 1,
  and writes the fan 1 duty byte exactly as liquidctl does for the duties it sends.

## What it fixed

Before, a sequence byte that rolls over early (31 to 1, not 255 to 0) was left `unknown`, because
the rollover breaks the constant step that counter detection looks for. When the byte counts up by
one from packet to packet inside a transaction and is seen rolling over from 31 to 1, it is now a
counter that wraps `1..31`, and the generated driver wraps it the same way.

## Limits

* Each action rewrites the other fan with its stored duty. That byte does not depend on the
  labelled duty, so it stays `unknown` and the driver repeats the byte from the first captured
  sample.
* The `fan2` duty fit is within one of `fraction_of_byte`, not exact on every duty.
* The status polls were not recognised as background polls here, so the status reply (temperature
  and rpm) is not decoded in this case study.

## Run it yourself

```bash
pytest tests/test_case_corsair_h110i_gt.py
```
