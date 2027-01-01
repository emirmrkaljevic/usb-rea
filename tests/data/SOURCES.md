# Public USB captures used in tests

These files are **not** stored in this repository (their redistribution terms are not stated), so
`tests/test_public_pcaps.py` downloads them on demand into `~/.cache/usb-rea/pcaps/`, verifies the
sha256, and skips if offline.

| File | Source | Link type | What we check |
|---|---|---|---|
| `usb_memory_stick.pcap` | Wireshark SampleCaptures, "USB with Linux encapsulation (DLT 189)", https://wiki.wireshark.org/SampleCaptures | 189 usbmon | VID:PID from GET_DESCRIPTOR; every bulk OUT is a Mass Storage CBW (`USBC`), bulk IN status is CSW (`USBS`) |
| `usb_u3v_sample.pcapng` | Wireshark SampleCaptures, "USB with USBPcap encapsulation", same page | 249 USBPcap | VID:PID; every bulk OUT command starts with the USB3 Vision prefix `U3VC` |

## Stored here

| File | Source | Link type | What we check |
|---|---|---|---|
| `gt6801-real-payloads.json.gz` | Anonymized GT6801 scanner command bytes for four DPI settings, without timestamps or personal data. Only these commands are stored; `tests/test_sane_firmware.py` builds a synthetic capture with synthetic image and firmware data | — | SANE firmware lookup, multi-pass scanner replay and PNG output |
| `asus-tuf-lc3-lcd.pcap.gz` | A real capture of an ASUS TUF Gaming LC III AIO with LCD (0B05:1C7B) under the vendor app on Windows, shared by its owner in [liquidctl#936](https://github.com/liquidctl/liquidctl/issues/936), who agreed to a trimmed copy being kept as a test | 249 USBPcap | VID:PID from the GET_DESCRIPTOR reply in USBPcap's "complete" record; brightness command on EP 0x01 (byte 4); 320x320 JPEG stream on EP 0x03 with `08 nn 00 80` / `08 ii 00 00` headers |

The stored copy keeps only this device's packets: the setup, the first 8 frames and two frames on
each side of the 4 brightness changes (589 packets). The JPEG headers stay, but the image data in
every frame is zeroed (only the end marker is kept), so nothing shown on the screen is in the file.
Timestamps are shifted to start at a fixed date and IRP ids are replaced with counters.

## Frames written into a test

`tests/test_case_sayo_o3c.py` holds eight 1024-byte frames (the brightness and speed writes) taken from
`capture/o3c.pcap` in https://github.com/storagebits/sayo-rea, under this license:

```
MIT License

Copyright (c) 2026 storagebits

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
