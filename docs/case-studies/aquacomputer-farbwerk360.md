# Aquacomputer Farbwerk 360 (0c70:f010)

Packets were written from liquidctl's
[`aquacomputer.py`](https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/aquacomputer.py)
(`Aquacomputer`, Farbwerk 360 entry) driver (GPL-3.0-or-later). They are synthetic HID reports, not
a hardware capture.

## What the wire traffic looks like

- **Unsolicited 182-byte (`0xb6`) HID interrupt IN status reports** every second on endpoint
  `0x81`, with big-endian `u16` temperature readings (`* 0.01 C`):
  - hardware temperature sensors 1-4 at `0x32`, `0x34`, `0x36`, `0x38`.
  - software (virtual) temperature sensors 1-16 at `0x3a`, `0x3c`, ..., `0x58`.

## What usb-rea recovered

- The 182-byte status report (1000 ms period) with all 20 labelled sensors named: four hardware
  temperature sensors (`sensor1_temp`..`sensor4_temp`) and sixteen software temperature sensors
  (`soft_sensor1_temp`..`soft_sensor16_temp`), all decoded as `u16be` divided by 100.
- A generated driver whose `read_status_report_1()` decodes an unseen status report to within 0.01 C on
  every sensor.

## Limits

- Disconnected temperature sensors report `0x7fff`; checking for that sentinel is left to callers.
- RGB control is not reverse engineered in liquidctl, so it is not part of this capture.

## Run it yourself

```bash
pytest tests/test_case_aquacomputer_farbwerk360.py
```

## What it fixed

Because the Farbwerk 360 capture has only device-to-host status reports and no host-to-device
command packets, `pipeline.analyze()` previously left `device = None` and dropped the device's
`VID:PID`. Target device selection now falls back to device-to-host traffic when there is no
host-to-device data.
