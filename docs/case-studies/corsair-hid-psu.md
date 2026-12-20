# Corsair HX1200i HID PSU (1b1c:1c08)

Packets were written from what liquidctl's
[`corsair_hid_psu.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/corsair_hid_psu.py)
and [`pmbus.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/pmbus.py) drivers send
and receive on 64-byte HID interrupt endpoints (`EP 0x01` OUT, `EP 0x81` IN). The same protocol
covers the Corsair HXi and RMi PSU families (`1b1c:1c05..1c0d`, `1c1e`, `1c1f`, `1c23`, `1c27`).

## What the wire traffic looks like

- **Handshake:** before status queries return real data, the host sends `[0xFE, 0x03, 0x00...]` and
  reads back a 64-byte reply echoing `0xFE 0x03` followed by the model string (`HX1200i`).
- **Status polls:** `[0x03, cmd, 0x00...]` (slave address `0x02 | READ 0x01`, PMBus command code)
  followed by a 64-byte reply echoing `out[0:2]`:
  - `0x88` (`READ_VIN`), `0x8D` (`READ_TEMPERATURE_1`, VRM), `0x8E` (`READ_TEMPERATURE_2`, case),
    `0x90` (`READ_FAN_SPEED_1`), and `0xEE` (total output power): 16-bit little-endian PMBus
    **LINEAR11** floats at bytes 2-3 (5-bit signed exponent in bits 15-11, 11-bit signed mantissa
    in bits 10-0, value = `mantissa * 2**exponent`).
  - `0xD1` (total uptime in seconds): `u32le` at bytes 2-5.
  - `0xF0` (fan control mode): `0x00` hardware, `0x01` software.
  - `0xD8` (+12V OCP mode): `0x01` single-rail, `0x02` multi-rail.
- **Commands:** `[0x02, cmd, value, 0x00...]` (`0x02 | WRITE 0x00`) with an echoed reply:
  - Fixed fan speed sends two packets: `[0x02, 0xF0, 0x01]` (software fan control) followed by
    `[0x02, 0x3B, duty]` (`FAN_COMMAND_1`, 30..100%).
  - Hardware fan control sends `[0x02, 0xF0, 0x00]`.
  - +12V OCP mode sends `[0x02, 0xD8, 0x01]` or `[0x02, 0xD8, 0x02]`.

## What usb-rea recovered

Running the capture with `seen` markers and action labels (`fan 30`..`fan 100`, `fan_hardware`,
`ocp_single`, `ocp_multi`) recovered:

- The `0xFE 0x03` opening handshake.
- All four commands, including the two-packet `fan` sequence (`02 f0 01` + `02 3b <duty>`).
- All five PMBus LINEAR11 sensor polls (`vin`, `vrm_temp`, `case_temp`, `fan_rpm`, `output_power`),
  the `u32le` `total_uptime` reading, and the `fan_mode` and `ocp_mode` enum polls.
- A generated `driver.py` that matched unseen values across different LINEAR11 exponent bands
  (`115.0 V`, `2200 rpm`, `950.0 W`, `55.5 C`, `42.25 C`), an unseen `total_uptime` (`9,500,000 s`),
  and an unseen fan duty (`62%`).

## Two fixes that came out of it

1. **PMBus LINEAR11 decoding (`infer.py`, `responses.py`, `report.py`, `scaffold.py`):**
   Readings encoded as PMBus LINEAR11 shift their 5-bit exponent whenever a measurement crosses a
   power-of-2 boundary (such as fan RPM crossing 1024 or temperature crossing 32 C), so no linear
   integer fit can match them. Meanwhile a steady AC rail (228.5-232.0 V) kept byte 3 at `0xF3`
   and was previously misfit as a 1-byte linear formula with a `-768` bias. `responses.py` now
   recognizes exact 16-bit LE PMBus LINEAR11 readings (including when the high byte stayed
   constant during capture) ahead of linear regression while leaving plain `0..1023` integers as
   `u16le`, and `scaffold.py` emits the bit-level LINEAR11 decoder in `driver.py`.
2. **32-bit readings with constant upper bytes (`responses.py`):**
   During a short capture of a PSU that has been powered on for weeks (`4,823,000..4,823,039 s`),
   only the lowest byte of the `u32le` uptime changes while bytes 3-5 stay constant (`d7 49 00`).
   `name_readings()` previously required at least three varying bytes to offer a `u32` candidate.
   It now also offers 4-byte `le`/`be` candidates for exact zero-bias matches when 1-2 low bytes
   vary and at least one of the upper two bytes is a non-zero constant, keeping `u16` readings
   next to `00 00` padding untouched.

## Limits

- Per-rail queries (`PAGE 0/1/2` followed by `READ_VOUT`, `READ_IOUT`, `READ_POUT`) share the same
  read opcodes (`03 8b`, `03 8c`, `03 96`) and depend on the preceding `PAGE` write (`02 00 <rail>`).
  Stateful page-switched reads are not modelled automatically yet.

## Run it yourself

```bash
pytest tests/test_case_corsair_hid_psu.py
```
