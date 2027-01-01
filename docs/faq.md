# FAQ

## How is this different from Wireshark?

Wireshark, tshark and USBPcap capture USB traffic and dissect packets. usb-rea reads those captures (pcap or pcapng, from usbmon or USBPcap) and does the next step: it infers the command and protocol structure from labelled actions, then writes a Markdown report and a standalone pyusb driver. The same tools run as a headless CLI or as an MCP server (`usb-rea mcp`). It can also emit a Wireshark Lua dissector for the protocol it inferred, so you can keep using Wireshark on later captures.

The CLI and the inference details are in [usage](usage.md). MCP setup is in [mcp](mcp.md).

## Can I try it without hardware?

Yes. `pip install usb-rea && usb-rea demo --device fan` writes a synthetic capture, recovers the protocol, and generates a driver. `--device lamp` is a simpler 8-bit device; `--device lcd` is a pump cap screen; `--device dial` shows 32-bit values and packed bitfields.

## I only have a Windows vendor app

Capture with USBPcap or Wireshark ([step by step](capture-windows.md), or [from a Windows VM on Linux](capture-vm.md)), click each action with a short pause in between, then pass the actions in order with `--labels`. Markers with timestamps are better when you have them, and are required for handshake detection. If you cannot run usb-rea yourself, [open a device request](https://github.com/emirmrkaljevic/usb-rea/discussions/1) with a capture and I will run it and publish the result.

## Has someone already reverse engineered this device?

`usb-rea lookup 1e71:170e` (or the `ID 1e71:170e` form from `lsusb`, or a capture file) checks a VID:PID against an offline table of devices whose protocol an open-source project already implements. `--online` also asks [OpenDeviceDB](https://opendevicedb.org) (only the ID is sent, never the capture). The table is in [known devices](known-devices.md). A matching USB ID alone does not prove your unit speaks the same protocol; check the project's notes.

## What has been validated?

Synthetic devices, protocols documented by liquidctl and rivalcfg, public Wireshark captures, and a real AIO cooler LCD capture a user shared, where it found the same brightness command and image stream format the user had worked out by hand. Proof runs in CI: [validation](VALIDATION.md). Walk-throughs are in the [case studies](case-studies/README.md): a CRC8 and a rolling counter on the Hydro Platinum, a real Windows USBPcap of an ASUS TUF Gaming LC III LCD, the two parser bugs that capture found, and a Jungle Leopard 9.16" panel whose info reply broke a Linux driver.

## Can I capture on macOS?

macOS has neither usbmon nor USBPcap. Capture the vendor app on Windows (a VM with USB passthrough on a Linux host also works, see [capture-vm](capture-vm.md)). If the configurator is a web page that uses WebHID, you can tap its reports in the browser and convert the log to a pcap instead: [sayo-rea](https://github.com/storagebits/sayo-rea) by @storagebits does this with `tools/webhid-tap.js` and `tools/tap2pcap.py`. Such a capture only holds what the page sent and received, and endpoint numbers are made up.

To talk to a HID device from macOS, use `hidapi`. macOS does not let `pyusb` claim a HID interface, so take the field layout from the report and send it with `hidapi`.

## Which kinds of USB devices does it work on?

It is aimed at gadgets with a vendor-specific or HID command protocol: coolers, LCDs, RGB controllers, mice, keypads, headsets. Standard classes such as UVC cameras, USB audio and mass storage already have drivers, and usb-rea does not decode their class protocols, though vendor commands sent beside them can be analysed like any other. There is no measured success rate per device class; what has been checked is listed in [validation](VALIDATION.md).

## What does it not handle?

- **Unlabelled traffic.** Naming commands needs to know which action produced which packets: timestamped markers or `--labels`. Without either, `usb-rea report` and `usb-rea infer` give a blind overview instead: host-to-device messages grouped by channel and first bytes, constant and varying bytes, candidate rolling counters and checksums, and repeated periodic polls. These are hypotheses, and nothing is named after a setting.
- **Encryption and challenge-response.** A captured handshake can be replayed and session tokens copied from replies, but a cipher or a computed response cannot be recovered from a capture.
- **Complex state machines and error recovery.** Handshakes and some state-gated commands are inferred; retries and error paths the capture never showed are not.
- **Firmware and hardware revisions.** A protocol is inferred from the unit you captured. Another firmware version or revision with the same USB ID may differ.
- **Non-USB buses.** Laptop fans and keyboard lights driven by ACPI or the embedded controller, SMBus RGB and Bluetooth devices are out of scope.

## Is this legal?

Reverse engineering for interoperability is permitted (EU Directive 2009/24/EC Art. 6, US DMCA §1201(f)). usb-rea only analyzes traffic of devices you own and never redistributes vendor code.

## Does this work on Arch Linux?

Yes. Arch marks the system Python as externally managed, so install with pipx rather than `pip` on the system interpreter:

```sh
sudo pacman -S python-pipx wireshark-cli
pipx install usb-rea
sudo modprobe usbmon
```

`wireshark-cli` provides `dumpcap` and `tshark`, which `usb-rea capture` needs. pyusb comes in with the pipx package. If you run a generated driver with system Python, also install `python-pyusb`. Analysing an existing capture does not need usbmon or libusb.

## Does it work in WSL?

Partly. Analysing a capture works in WSL2 like on any Linux (`pipx install usb-rea` on Ubuntu, then `usb-rea report` or `usb-rea ui`). Live capture does not: the stock WSL2 kernel is built without usbmon (`# CONFIG_USB_MON is not set` in Microsoft's config-wsl), so there is nothing to record from inside WSL.

The simplest route is to run usb-rea directly on Windows, where `usb-rea capture` uses USBPcap next to the vendor app (see [Windows with USBPcap](capture-windows.md)). You can also capture on Windows and analyse the pcapng file in WSL. A custom WSL kernel with usbmon plus usbipd-win to attach the device should also work, but I have not tested that setup.
