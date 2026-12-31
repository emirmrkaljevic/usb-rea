# usb-rea

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-emirmrkaljevic-usb-rea-5853b4d5/badge.svg)](https://www.tensorblock.co/mcp/servers/github-emirmrkaljevic-usb-rea-5853b4d5)

<!-- mcp-name: io.github.emirmrkaljevic/usb-rea -->

[![ci](https://github.com/emirmrkaljevic/usb-rea/actions/workflows/ci.yml/badge.svg)](https://github.com/emirmrkaljevic/usb-rea/actions/workflows/ci.yml) ![license](https://img.shields.io/badge/license-MIT-blue) [![usb-rea MCP server](https://glama.ai/mcp/servers/emirmrkaljevic/usb-rea/badges/score.svg)](https://glama.ai/mcp/servers/emirmrkaljevic/usb-rea)

usb-rea reads a USB capture (pcap or pcapng, from usbmon or USBPcap) and does the step after Wireshark: it infers the command and protocol structure from labelled actions, then writes a Markdown report and a standalone pyusb driver. I built it for gadgets that only ship a Windows vendor app, such as a case LCD, an RGB controller, a mouse or a "smart" lamp. No hardware is needed to try it.

![usb-rea local browser interface: capture, protocol and device control](https://raw.githubusercontent.com/emirmrkaljevic/usb-rea/main/docs/ui-demo.gif)

From captures of the NZXT Kraken X (1e71:170e) fan command, it recovers `02 4d <channel> 00 <duty>` byte for byte, as liquidctl's `kraken2.py` sends it, and the generated driver emits identical packets for duty values it never saw. The same holds for the SteelSeries Rival 100 DPI, polling and RGB tables from rivalcfg. Those checks run in CI; details are in [validation](docs/VALIDATION.md).

## Install

```sh
pip install usb-rea
```

Works on Linux and Windows (including live capture via `usbmon` on Linux or `USBPcap` on Windows, and cross-OS driver ZIP export in `usb-rea ui`). Run `usb-rea doctor` to check local capture tools, backends and permissions. On Arch Linux, use `pipx install usb-rea`; the [FAQ](docs/faq.md) has the packages for capture.

## How it looks from the CLI

Prefer the terminal? Run `usb-rea ui` for the browser interface above, or use the CLI directly:

![usb-rea CLI demo: capture labelled clicks, get the protocol and a working driver](docs/demo.gif)

## Example

```sh
usb-rea demo --device fan
```

```
mode         100%  0x5a | counter (+1 per message) | 0x30 | lookup 1→0x11, 2→0x22, 3→0x47 | 0x00 | 0x00 | u16le crc16_modbus(bytes[0:6])
fan          100%  0x5a | counter (+1 per message) | 0x10 | u16be round(value * 1 + 0) | 0x00 | u16le crc16_modbus(bytes[0:6])
color        100%  0x5a | counter (+1 per message) | 0x20 | RGB bytes | u16le crc16_modbus(bytes[0:6])
  color only sent while mode 3: the driver sets it first
```

It writes a synthetic capture of a fan controller, recovers the protocol and the replies, and writes `report.md` (every claim linked to Wireshark frame numbers) plus a working pyusb driver. `--device lamp` is a simpler 8-bit device; `--device lcd` is a pump cap screen; `--device dial` shows 32-bit values and packed bitfields.

Add `--try` to the fan demo and usb-rea then loads the driver it just wrote and drives a simulated fan with it: it opens a session with a fresh token, sets the speed and a color (switching to turbo first, as the vendor app did) and reads the status back. The simulated fan follows the real protocol rather than the inferred one, so a wrong CRC, token or mode byte is rejected.

On a real device, label each click in the vendor app, then infer:

```sh
lsusb                                                     # find your device's VID:PID, e.g. 04b8:0131
sudo modprobe usbmon
usb-rea capture start -o lamp.pcapng --device 04b8:0131   # records only that device's bus
usb-rea mark -m lamp.pcapng.actions.json "brightness 0%"   # then click it; 3+ values per setting
usb-rea capture stop
usb-rea report lamp.pcapng -o report.md
usb-rea scaffold lamp.pcapng -o lamp_driver.py
```

A capture without `--device` contains every USB device on the computer. usb-rea then lists them and picks the one that received commands around your marks, or asks you to choose with `--device VID:PID`.

Captured on Windows with USBPcap and no markers? List the actions in order and usb-rea splits the traffic at the pauses. The full CLI, including markers, replies, handshakes, image streams and HID, is in [usage](docs/usage.md).

Before you capture, `usb-rea lookup 1e71:170e` (or the `ID 1e71:170e` form from `lsusb`) checks a VID:PID against devices whose protocol an open-source project already implements. The offline table is in [known devices](docs/known-devices.md).

## Limitations

Status: alpha (v0.7.28, [on PyPI](https://pypi.org/project/usb-rea/)). It is validated on synthetic devices, on protocols documented by liquidctl, rivalcfg, turing-smart-screen-python, linux-thermalright-lcd-control and HeadsetControl, on public Wireshark captures, and on a real AIO cooler LCD capture a user shared. Linear fits must survive leave-one-out cross-checks; otherwise usb-rea falls back to a lookup table and says so. A matching USB ID alone does not prove your unit speaks the same protocol.

How this differs from Wireshark is in the [FAQ](docs/faq.md).

Reverse engineering for interoperability is permitted (EU Directive 2009/24/EC Art. 6, US DMCA §1201(f)). usb-rea only analyzes traffic of devices you own and never redistributes vendor code.

Have a Windows-only device? [Open a device request](https://github.com/emirmrkaljevic/usb-rea/discussions/1) with a capture and I will run it and publish the result.

## Docs

**Getting started**

- [Usage](docs/usage.md)
- [MCP server](docs/mcp.md)
- [FAQ: Wireshark, Arch Linux and more](docs/faq.md)

**Capturing**

- [Windows with USBPcap](docs/capture-windows.md)
- [Windows VM on Linux](docs/capture-vm.md)

**Results**

- [Known devices](docs/known-devices.md)
- [Validation](docs/VALIDATION.md)
- [Case studies](docs/case-studies/README.md)
- [Press](docs/press/README.md)

MCP Registry name: `io.github.emirmrkaljevic/usb-rea`

## License

MIT

<p align="center"><a href="https://skintoscan.com/#packages"><img src=".github/assets/skintoscan-support.svg" width="684" alt="Support my open-source work: get a SkinToScan pack"></a><br><sub>If you find this useful, you can support me by getting a SkinToScan pack, my other project. It's a one-time purchase that directly funds my open-source work.</sub></p>
<p align="center"><a href="https://skintoscan.com/checkout/?add-to-cart=138"><img src=".github/assets/skintoscan-pack-1.svg" width="220" alt="Buy Single Picture Check, €4.49"></a> <a href="https://skintoscan.com/checkout/?add-to-cart=139"><img src=".github/assets/skintoscan-pack-5.svg" width="220" alt="Buy 5 Picture Pack, €19.99 (popular)"></a> <a href="https://skintoscan.com/checkout/?add-to-cart=140"><img src=".github/assets/skintoscan-pack-15.svg" width="220" alt="Buy 15 Picture Pack, €54.99"></a></p>
