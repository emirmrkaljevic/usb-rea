# Changelog

## Unreleased
- Reports now start with a plain-language summary of the recorded actions, missing actions and the next step for exporting a driver.
- Scanner setup packets with adjacent 16-bit image dimensions are now split into separate fields, so generated drivers also send higher resolutions such as 300 DPI correctly when only lower resolutions were recorded.
- Imported captures without a device sidecar now keep the actions from before and after a single replug together, including scanners that upload firmware before restarting.
- Captures whose end was cut off now keep all complete packets and show a warning, including when recordings from several Windows USB hubs are merged. Damaged captures show a clear error, and padding is removed from pcapng Simple Packet Blocks.

## v0.11.1 (2027-01-01)
- Added a XuanFang / Turing Smart Screen revision B case study covering the HELLO handshake, brightness, orientation, LED color and big-endian RGB565 images.
- Settings that fall into two groups are now recorded as lookup tables instead of a rounded linear formula, so generated drivers no longer invent codes for unknown settings.
- Imported captures without a device sidecar now combine reconnects that report the same VID:PID on the same USB bus, including a matching first connection recorded before the device was unplugged. Identical devices active at the same time remain separate.

## v0.11.0 (2027-01-01)
- Capture start now tells users when a device may load firmware from the computer (unplug and plug back in after recording starts), and capture stop confirms when a re-plug and firmware upload were recorded or warns plainly if bulk data was captured without firmware.
- Firmware uploads captured from a device (vendor control OUT memory writes with wIndex offsets, or bulk OUT) are extracted locally into `firmware.bin` next to generated scripts and inside export bundles, along with paired verify reads and boot requests, without ever embedding firmware bytes in source code.
- Generated scripts for bulk-IN data devices (such as scanners) now include a `scan.py` CLI (`--dpi`, `--out`, `--firmware`, `--raw`), automatic `firmware.bin` upload, bulk IN reading, and a zero-dependency pure-Python PNG writer (falling back to raw `.bin` with a note when dimensions cannot be inferred).
- Added `usb-rea bundle --os windows|linux` and updated the browser export popover to produce ready-to-run Windows (`scan.py`, `firmware.bin`, interactive `run.bat`, step-by-step Zadig `README-windows.txt`) and Linux (`scan.py`, `firmware.bin`, udev rule, `README.txt`) ZIP packages.
- If a capture has no firmware upload, `bundle` and `scaffold` now copy the device's firmware from the local SANE installation, or accept `--firmware PATH`. GT6801 scanners use SANE's firmware download procedure when the upload itself was not captured.
- Generated GT6801 scanner programs replay calibration scans and restore start, ready and stop commands that were treated as background traffic. Older captures without a device ID can recover it from the connected scanner, local SANE firmware, or `--device VID:PID`.
- Fixed control reply reads that requested zero bytes on Linux captures.

## v0.10.5 (2027-01-01)
- Firmware uploads sent as sequences of smaller vendor control OUT memory writes (such as 64-byte GT6801 scanner firmware blocks) are now detected and summarized in the report, and their paired verification reads are excluded from command/reply inference.
- Generated drivers now emit a `ctrl_transfer` firmware upload placeholder when the captured firmware upload used vendor control OUT transfers.
- Devices that reconnect at a new USB address (or a new PID from the same vendor) mid-capture now keep all actions grouped together instead of dropping later actions as differently shaped.
- Opening a capture file in the browser interface now loads its `.devices.json` sidecar and falls back to the saved device name.
- Long runs of identical constant padding bytes (such as trailing `0x00` bytes in 64-byte packets) are collapsed into one row in `report.md`.
- Multi-packet transactions now start `report.md` with a "Where the setting is" summary showing which packet(s) and byte ranges scale with the labeled value.
- Multi-byte little-endian fields (such as 16-bit DPI, bytes-per-line, and scan height) are preferred when the high byte changes with the value or sits next to other `u16le` fields.
- Calibration and search loops (runs of same-opcode packets stepping per scan without correlating with the label) and constant fixed setup sequences are summarized in `report.md` instead of generating spurious lookup or cross-packet checksum claims, and generated drivers replay them cleanly.

## v0.10.4 (2027-01-01)
- The VID:PID and name saved at `capture start --device` are used by report, scaffold, dissector, the browser interface and the MCP server when the capture has no descriptors, also when the device reconnects and gets a new address.
- A device whose VID:PID is not known is shown as `bus.addr (VID:PID unknown)`, and replugging is only mentioned as optional.
- `capture start --device` confirms that the device was saved, and warns right away if the device list could not be saved, if several connected devices share the VID:PID, or if the chosen device is a hub.
- Large host-to-device uploads, such as firmware uploaded to a scanner, are listed in the report as "Firmware or data upload" and left out of the command analysis. The generated driver gets a placeholder for loading a firmware file you provide.
- The generated driver no longer writes 0x0000 as a VID or PID.
- docs/usage.md says that replugging is not needed with `--device`, and that labels can be `dpi 50` or `50 DPI scan`.

## v0.10.3 (2026-12-31)
- New `--device` option on `capture start`, `report`, `scaffold`, `dissector`, `panel` and the MCP tools. It takes a VID:PID such as `04b8:0131` or a bus.addr such as `1.4`; a plain device address still works for analysis.
- On Linux, `capture start --device VID:PID` records only the USB bus that device is on. The connected devices are saved next to the capture, so they can be named even when the capture has no descriptors.
- When no device is given, usb-rea leaves out address 0 and hubs and prefers the device that received commands around your marks. It says which device it used and how to pick another, and asks you to pass `--device` when it cannot tell.
- A device whose VID:PID is not known is shown as `bus.addr (VID:PID unknown, replug the device during capture to record it)` instead of `0000:0000`.
- The browser interface asks "Which device is yours?" and lists the devices in the recording with their names.
- Labels with the number first or in the middle, such as "50 DPI scan" or "scan at 75 dpi", are grouped as one setting.
- Large bulk IN transfers (scan or print data) are summarized as data transfers instead of being decoded byte by byte.
- A note that repeats many times is shown once with a count, and the report explains low confidence at the top.
- The Linux real-device workflow in the README and docs/usage.md now starts with `lsusb` and uses `--device VID:PID`.

## v0.10.2 (2026-12-31)
- Live capture no longer fails silently. Before recording, usb-rea checks that usbmon is loaded and readable on Linux, and that USBPcap is installed and has root hubs on Windows, and explains how to fix it when not.
- On Windows, live capture records all USB root hubs when no bus is chosen, so devices on any hub are captured.
- If the capture tool exits right away, its error message is shown.
- When a recording stops with no USB device traffic, the CLI, the browser interface and the MCP server say that nothing was recorded and list what to try.
- `usb-rea doctor` also checks whether live capture can work.

## v0.10.1 (2026-12-31)
- Security hardening: on Windows, USBPcapCMD.exe is located only in the standard USBPcap install folders or absolute PATH entries, never in the current folder.
- On Windows, `usb-rea capture stop` checks that the saved process is still the USBPcapCMD.exe that usb-rea started before stopping it.
- Example commands in the README files of exported driver bundles use sanitized command names.
- The local browser interface shows a generic message when a capture cannot be analyzed, and logs details only on the local console.
- GitHub Actions workflows are pinned to commit SHAs.

## v0.10.0 (2026-12-31)
- Windows support. Live capture in `usb-rea capture` and `usb-rea ui` now starts and stops USBPcapCMD.exe cleanly, finds the USBPcap root hubs and explains what to install when USBPcap is missing.
- Export driver in `usb-rea ui` opens a small panel where you pick Linux or Windows and download a ready zip: the driver plus udev rules and a README for Linux, or the driver plus `run.bat` and `README-windows.txt` for Windows. A capture made on one system can be exported for the other. The driver library choice moved under Advanced.
- Generated pyusb drivers fall back to `libusb-package` when no system libusb is found, and USB errors now say what to do on each OS.
- New `usb-rea doctor` command checks capture tools, USB backends and permissions on Linux and Windows.
- Generated files are always written as UTF-8, and console output no longer crashes on Windows code pages.
- CI now runs the full test suite and a wheel smoke test on Windows, plus ruff and security checks.
- Added Linux udev rules for pyusb and hidapi devices: generate them with `usb-rea udev` or download `udev.rules` from the local browser interface.

## v0.9.1 (2026-12-30)
- Security hardening for the local browser interface and the standalone control panel: gzip decompression is size-limited in the CLI, MCP server and UI, and nested gzip uploads are rejected by the UI.
- `usb-rea ui --host` now refuses non-local addresses unless `--allow-remote` is passed, and prints a warning when it is.
- The standalone control panel rejects missing Host headers, accepts IPv6 loopback (`[::1]`) and sends the same security headers as the main UI.
- Malformed request framing, non-ASCII session tokens and unusual upload file names are handled with clean errors. Local temporary paths are no longer shown in UI errors or exported reports.
- The update-check cache is written atomically with private permissions and does not follow a symlinked cache directory. Local servers close stalled connections after 30 seconds. Large `--pcap` files and markers sidecars are checked for size before reading.

## v0.9.0 (2026-12-30)
- Added a generated device control panel inside `usb-rea ui` (switch between `Protocol` and `Control` views) with sliders, mode buttons and color pickers built directly from inferred commands, a `Dry run` toggle with live packet preview, and export of a standalone control panel script (`usb-rea panel`).
- Added an optional `hidapi` driver backend (`--backend hidapi` on `usb-rea scaffold` and `usb-rea panel`, `backend="hidapi"` on the `scaffold_driver` MCP tool, and an inline `pyusb` / `hidapi` toggle in `usb-rea ui`) for HID interrupt and Feature report devices while keeping `pyusb` as the default.
- Added a non-blocking, offline-safe update check against PyPI (24-hour cache, short timeout, opt-out via `USB_REA_NO_UPDATE_CHECK=1`, stderr-only in interactive CLI and a dismissible one-line banner in `usb-rea ui`). Existing installations continue working unchanged if offline or not updated.

## v0.8.0 (2026-12-30)
- Added a local, offline browser interface, `usb-rea ui`: record live USB traffic and label your actions, or open `.pcap`, `.pcapng` and `.gz` capture files. The inferred protocol is shown in plain language, each command expands to show its bytes, and you can export the driver, report and Wireshark dissector.
- The browser interface includes a search across 50 documented devices in 7 categories and 8 technical device drawings: fan, lamp, mouse, headset, LCD, power supply, keypad and generic USB.
- Compressed captures (`.pcap.gz` and `.pcapng.gz`) can now be read directly, and invalid markers files produce shorter error messages.

## v0.7.30 (2026-12-27)
- Labels and file names are now escaped in generated drivers, Wireshark dissectors and reports. Upgrading is recommended.
- Release workflow: the mcp-publisher download is pinned to v1.8.45 and checked against its sha256. The CI workflow token is limited to reading repository contents.

## v0.7.29 (2026-12-27)
- Security: `capture stop` and the `capture_stop` MCP tool no longer read a PID file from the working directory. The MCP server stops the capture process it started itself, and the CLI keeps its state in a private per-user runtime directory (`$XDG_RUNTIME_DIR/usb-rea` or a `0700` temp directory) and only signals a positive PID that still belongs to the dumpcap / tshark / USBPcapCMD process it launched. Symlinked state files are not followed.
- Case study: SteelSeries Rival 110 / Rival 106 (`1038:1729`, `1816`), written from rivalcfg (`rival110.py`). Both sensitivity presets in 32-byte padded reports, polling rate lookup, LED colour, light effect, button 6 mode and save.
- Case study: SteelSeries Aerox 3 (`1038:1836`), written from rivalcfg (`aerox3.py`). TrueMove Core sensitivity, polling rate lookup, three LED zones at different offsets, LED brightness and save.
- Case study: Lian Li GA II LCD (`0416:7395`), written from liquidctl (`ga2_lcd.py`). Fan and pump duty in framed commands, and the handshake status with fan rpm, pump rpm and liquid temperature.
- Case study: NZXT Control Hub (`1e71:2022`), written from liquidctl (`control_hub.py`). Fan duty with a channel bit, 76-byte fixed colour packets with 24 GRB repeats and a channel lookup, the apply packet, and the status report with fan rpm, fan duty and noise.
- Case study: SteelSeries Prime (`1038:182e` and family), written from rivalcfg (`prime.py`). Sensitivity as `dpi / 50` in u16le, polling rate lookup, wheel LED colour with a fixed suffix, wheel brightness as u16le, and save.
- Case study & inference: Corsair H110i GT (`1b1c:0c04`), written from liquidctl (`coolit.py`). 7-packet fan duty transactions; a sequence counter that rolls over from 31 to 1 is now recovered as a counter that wraps `1..31` instead of staying unknown, and the generated driver wraps it the same way.
- Case study & pipeline: Aquacomputer Farbwerk 360 (`0c70:f010`), written from liquidctl (`aquacomputer.py`), with 182-byte periodic status report and 20 temperature sensors (4 hardware, 16 software). Fixed `pipeline.analyze()` device selection to fall back to IN traffic on read-only captures with no OUT packets so `VID:PID` is preserved.
- Case study: SteelSeries Rival 100 / Rival 105 (`1038:1702` and family), written from rivalcfg (`rival100.py`). 8-step non-linear DPI lookup tables for both presets, polling rate lookup, LED colour, light effect, button 6 mode and save.
- Case study: SteelSeries Rival 600 (`1038:1724`, `172e`), written from rivalcfg (`rival600.py`). Sensitivity presets as `dpi / 100 - 1` with fixed `00 42` suffix, polling rate lookup, wheel and logo 37-byte `rgbgradient` Feature reports with duplicated RGB triplets, and save.
- Case study: Aquacomputer Octo (`0c70:f011`), written from liquidctl (`aquacomputer.py`). Eight fixed fan speeds as `u16be` centi-percent in a 1631-byte Feature report with CRC-16/USB, and the 327-byte status report with 36 named sensors.
- Case study: SteelSeries Rival 300 / Rival (`1038:1710` and the Rival 300 family), written from rivalcfg (`rival300.py`). Sensitivity presets as `dpi / 50`, polling rate lookup, logo and wheel colours, logo light effect and save.
- Case study: Aquacomputer Quadro (`0c70:f00d`), written from liquidctl (`aquacomputer.py`). Four fixed fan speeds as `u16be` centi-percent in a 961-byte Feature report with CRC-16/USB, and the 220-byte status report with 21 named sensors including flow.
- Inference: a byte of a 16-bit value that keeps some bits constant over the captured range (Aquacomputer Quadro fan duty * 100 as u16be) is no longer taken for a packed bitfield, and when both byte orders follow the value exactly (the swapped bytes of duty * 100 fall on `65535 - 614 * duty` for duties that are multiples of 5), the order whose high byte moves less is chosen.
- Case study: NZXT E-series PSU (`7793:5911`, `5912`, `2500`), written from liquidctl (`nzxt_epsu.py`). 23 periodic PMBus/HID polls across 5 rails with 17 decoded sensor readings (LINEAR11 temp/fan/current/power and ULINEAR16 rail voltages).
- Responses: recognize 16-bit power-of-two fixed-point / PMBus ULINEAR16 scales (`2^4..2^14`, e.g. `raw / 4096`) in the exact zero-bias pass, including readings whose high byte stays constant across a narrow voltage band.
- Case study: ASUS ROG Ryujin II / III (`0b05:1988`, `1bcb`, `1aa2`, `1ade`, `1ada`), written from liquidctl (`asus_ryujin.py`). Firmware handshake, 4 periodic status polls with 10 decoded sensor readings, read-modify-write `pump` / `pump_fan` duty, and `0..255` scaled `external_fans` duty.
- Background detection: recover periodic status polls that are also reused inside read-modify-write commands by checking outside-action copies when the combined rhythm is disturbed, keeping the in-action copies attached to the command.
- Case study: ASUS Aura LED Controller (`0b05:19af`, `0b05:1939`, `0b05:18f3`), written from liquidctl (`aura_led.py`). Firmware handshake, 5-packet effect-mode transactions with repeated commit trailer, one-hot channel IDs, and stride-3 per-channel RGB slots.
- Inference: rescue repeated trailing commit packets anchored to a command packet (such as `end_seq2 -> end_seq1 -> end_seq2` on ASUS Aura LED), and generalize per-channel slot detection to multi-byte records such as per-channel RGB triplets.
- Background / blind analysis: treat consecutive host->device packets within the poll window as one burst so chains of fixed commit/leave packets attached to a varying write are not flagged as periodic polls.
- Background / inference: keep shared leading enter/unlock packets (such as X-39 PRO `02 f5 00`) across bracketed multi-command transactions, and attach `register-block write` notes on later steps of multi-packet commands too.
- Checksums: add `sub55_sum8` (`(0x55 - sum(data)) & 0xff`, used by Compx / Redragon M693-RGB frames and records), including generated drivers and Wireshark Lua dissectors.

## v0.7.28 (2026-12-24)
Budget gaming mouse case studies and register-block write notes, blind analysis for captures without markers or labels, 15 lookup IDs, and the NZXT Kraken X2, Corsair Hydro Pro, Gigabyte RGB Fusion 2.0 and SayoDevice O3C case studies.
- Blind analysis: `usb-rea report` and `usb-rea infer` without a markers sidecar and without
  `--labels` give a structural overview instead of an error: host-to-device messages grouped by
  channel and first bytes, constant and varying bytes, candidate rolling counters and checksums,
  and repeated periodic polls, all labelled as hypotheses. An explicit missing `--markers` file
  still fails.
- Case study: Redragon / E-YOOSO X-39 PRO (`36b7:fd13`), written from x39ctl (`protocol.md`).
  Register-block writes `02 f3 <addr le> <len>` with the payload at byte 8, DPI stage address
  following the stage number, 0-based active stage, inverted LED brightness.
- Case study: Redragon M693-RGB (`25a7:fa7b`, `25a7:fa7c`), written from redragon-mouse-linux
  (`PROTOCOL.md`). 17-byte WriteEEPROM frames, polling rate divisor, 0-based active DPI stage,
  5-packet DPI table write, lighting, button slots whose address follows the slot number.
- Case study: Attack Shark X11 (`1d57:fa55`, `1d57:fa60`), written from attackshark-x11-linux
  (`docs/PROTOCOL.md`). Polling rate with its complement byte, active DPI stage with a 16-bit
  big-endian sum checksum, lighting colour and brightness.
- Inference: note register-block writes (address, length, payload) on the command.
- Background: a fixed step sent once per action, at the same position from the end, by several
  commands (such as the X-39 PRO commit and leave packets) is kept instead of being dropped as a
  periodic poll, and a trailer that follows such a step is recovered too.
- Checksums: a byte that is the bitwise complement of another varying byte is not taken for a
  checksum, and a 16-bit big-endian sum checksum whose high byte is constant and nonzero is
  recognised.
- Lookup: add Attack Shark X6/X11/X11 SE, Ajazz AJ159/AJ159P and Redragon M693-RGB / X-39 PRO IDs
  (15 IDs, 346 in total).

- Case study: NZXT Kraken X42/X52/X62/X72 (`1e71:170e`), written from liquidctl (`kraken2.py`).
  Unsolicited 500 ms HID IN status reports, instantaneous fan/pump duty, mixed GRB logo + 8x RGB
  ring lighting, 2-packet `fading` with `#RRGGBB` labels, and `spectrum_wave` speed.
- Replies: match exact word-mode readings (e.g. `pump_mode` quiet/balanced/performance) before
  fallback nonzero-bias linear numeric fits, so a correlated sensor such as `pump_rpm` does not
  steal a mode byte.
- Labels: accept `#RRGGBB` hex color tokens in action labels (`color #ff0000`, `led 1 #00ff88`).
- Background: `Action.name` now uses `split_values()` so fixed steps of multi-value commands
  (such as the trailing `52 01` commit packet of a `pulse` RGB transaction) are recognized by
  `_command_step()` and not dropped as periodic background polls.
- Case study: Corsair Hydro H100i/H115i/H150i Pro (`1b1c:0c15`, `0c13`, `0c12`), written from
  liquidctl (`asetek_pro.py`). USBXpress handshake, five bulk status polls, per-channel fan duty,
  duplicated-RGB fixed color and 3-packet pulse color.
- Background: a repeated run of channel writes whose byte counts up by one (Gigabyte RGB Fusion 2.0
  reset, `cc 20 00` ... `cc 27 00`) is no longer taken for a poll with a sequence number.
- Case study: Gigabyte RGB Fusion 2.0 (`048d:5702`, `048d:8297`), written from liquidctl
  (`rgb_fusion2.py`). 64-byte HID feature reports, channel address and bit mask, BGR color bytes,
  the `cc 28 ff` apply report and the 9-report reset.
- Case study: SayoDevice O3C (`8089:0009`), the real capture behind the `sum16w_le` checksum.

## v0.7.27 (2026-12-23)
16-bit word-sum checksums, non-adjacent split-decimal readings, zero-length vendor control OUT in handshakes, a fix for long descriptor hex passed to `usb-rea hid`, the Asetek 690LC case study, and docs updates (safety and udev notes, validation, FAQ, press, TensorBlock badge).
- `usb-rea hid` and the `hid_descriptor` tool: a long descriptor hex string no longer fails with
  `File name too long`; text that is neither a file nor hex gets a short error from the CLI.
- Checksums: recognise a 16-bit little-endian word sum (`sum16w_le`), including one stored in the
  middle of the frame it covers, in `report`, generated drivers and Wireshark dissectors. Reported by
  [@storagebits](https://github.com/storagebits/sayo-rea) from a SayoDevice O3C capture.
- Case study: Asetek 690LC / EVGA CLC (`2433:b200`), written from liquidctl (`asetek.py`).
  USBXpress zero-length vendor control OUT handshake and transaction prefix, bulk OUT/IN fan,
  pump and LED commands, and 32-byte status replies with non-adjacent split-decimal liquid
  temperature; it is the case that showed the two fixes below.
- Replies: decode non-adjacent split-decimal readings (`byte offset + byte frac_offset / 10|100`)
  in `responses.py`, `report.py` and generated `driver.py` drivers, including when the whole-number
  byte stayed constant during a short capture.
- Handshakes and transactions: keep zero-length vendor control OUT transfers (such as USBXpress
  `clear_to_send` and `flush_buffers`) in handshakes and as begin-transaction prefixes while
  continuing to filter standard/class enumeration requests and bulk keepalives.
- Docs: safety and permissions notes for `replay` and generated drivers, and a udev rule so a
  driver can run without root, in `docs/usage.md`; `docs/VALIDATION.md` now matches the
  hardware captures covered in the README and lists the SayoDevice O3C case.
- Docs: FAQ entries on capturing on macOS and from WebHID configurators, which USB device
  classes usb-rea targets, and what it does not handle.
- Docs: TensorBlock MCP Index badge in the README, and the systemadministration.net article
  added to the press list.

## v0.7.26 (2026-12-20)
PMBus LINEAR11 float decoding, CRC-16/USB checksums, constant-upper-byte u16/u32 readings, >64-byte HID replies, exact-first reading matching, single-sample multi-packet fixed commands, distinct-off linear ranges, shorter offline replies, and five case studies (Corsair Commander Pro, Corsair HX1200i, Aquacomputer D5 Next, Lian Li Uni SL, Sennheiser GSP 370).
- Case study: Corsair Commander Pro (`1b1c:0c10`), written from liquidctl (`commander_pro.py`).
  64-byte HID OUT / 16-byte HID IN exchanges with the 4-step init handshake, per-channel fan duty
  and DC/PWM/off modes, 5-packet LED color transactions, 4-packet single-sample `led1_off`, and
  seven `u16be` sensor polls (temperatures, fan RPMs, and `+12V`/`+5V`/`+3.3V` rails); it is the
  case that showed the two fixes below.
- Inference: preserve all packets of a single-sample fixed multi-packet command (such as a
  4-packet reset/begin/state/commit sequence) instead of truncating to packet 1; only fall back to
  packet 1 when multiple samples of an action disagreed on the transaction shape.
- Replies: run an exact-match pass (split decimal, zero-bias scaled integer, PMBus LINEAR11) across
  all numeric `seen` names in `name_readings()` before falling back to arbitrary linear fits, so an
  earlier correlated sensor cannot steal a reply byte from the sensor that owns it.
- Case study: Corsair HX1200i HID PSU (`1b1c:1c08`), written from liquidctl (`corsair_hid_psu.py`).
  64-byte HID interrupt exchanges with the `0xFE 0x03` handshake, two-packet fixed fan duty,
  hardware fan / OCP mode switches, `u32le` total uptime, and five PMBus LINEAR11 sensor polls;
  it is the case that showed the two fixes below.
- Replies: decode 16-bit LE PMBus LINEAR11 floating-point readings (5-bit signed exponent, 11-bit
  signed mantissa) in `responses.py`, `report.py` and generated `driver.py` drivers, including
  readings whose high byte stayed constant during capture, while leaving plain `0..1023` integers
  as `u16le`.
- Replies: decode 32-bit (`u32le`/`u32be`) readings whose upper bytes stayed constant during a
  short capture (such as a PSU uptime counter) as exact zero-bias `u32` fields when at least one
  of the upper two bytes is a non-zero constant.
- Case study: Aquacomputer D5 Next (`0c70:f00e`), written from liquidctl. Unsolicited 158-byte
  HID interrupt status reports (`liquid_temp`, `+12V`, `+5V`, fan RPM and pump voltage/current/
  power/RPM) and 809-byte HID Feature `SET_REPORT 0x03` pump/fan speed commands protected by
  `crc16_usb`; it is the case that showed the two fixes below.
- Checksums: add `crc16_usb` (poly `0x8005`, init `0xFFFF`, reflected, xorout `0xFFFF`) to
  `checksums.py` and the Wireshark Lua dissector generator.
- Replies: decode 16-bit (`u16be`/`u16le`) readings whose high byte stayed a non-zero constant
  during a short capture (such as `+12V` or `+5V` rails) as zero-bias 16-bit readings instead of
  1-byte fields with a hardcoded `-256 * hi` bias.
- Case study: Lian Li Uni SL (`0cf2:a100`), written from liquidctl (`292dc56`). 65-byte HID
  reports (`0xe0`), auto PWM mode masks, two-packet fixed fan speed (`0x10 << (ch - 1)` + `0 -> 40`
  off byte with linear non-zero scaling), and 65-byte `GET_REPORT` Input `0xe0` returning four
  `u16be` fan RPMs; it is the case that showed the two fixes below.
- Replies: allow interrupt and control IN replies and unsolicited status reports up to 512 bytes
  (covering 65-byte HID reports with Report IDs and multi-hundred-byte HID status reports) while
  keeping the 64-byte cap on bulk IN transfers.
- Inference: when a full linear fit misses `0` via the off-by-one slack and the non-zero samples
  fit a line exactly, prefer the exact non-zero linear fit with `0` in the override table.
- Case study: EPOS | Sennheiser GSP 370 (`1395:009a`), written from HeadsetControl. CDC ACM
  serial over USB bulk with Bluetooth-HCI-style vendor frames, two-packet sidetone (`0xA1`/`0xA0`
  prepare + `0xA2` with `0` off and linear `6..16` non-zero range), battery poll with a shorter
  7-byte offline reply, and interleaved unsolicited dongle events (`04 e9 00`, `04 e8 00`); it is
  the case that showed the two fixes below. Lookup: 331 known IDs.
- Inference: when `0` sends a distinct off byte (such as `0x00`) and non-zero values scale
  linearly across a minimum-on..max-on range, `infer.py` now fits a linear `value` field with
  `0` in its override table instead of falling back to a fixed lookup table.
- Replies: `pair()` now pairs shorter/alternate-length replies that share constant header bytes
  with the dominant reply so `find_absent()` can recognize shorter offline/error replies, and
  `_query()` skips unrelated IN packets when they appeared before replies in the capture.

## v0.7.25 (2026-12-18)
Inner-header checksums, channel-wide counters shared between commands and polls, non-linear stepwise thresholds, multi-state offline replies, GET_REPORT poll read-backs, and four HeadsetControl case studies (Sony INZONE H5, SteelSeries Arctis Nova Pro Wireless, Arctis 1/7P/7X, Logitech G930).
- Case study: Sony INZONE H5 (`054c:0ebf`), written from HeadsetControl. 64-byte zero-padded HID
  reports wrapping Sony vendor HCI frames with sidetone, mic volume, battery/charging and chatmix
  polls, a shared `+1` transaction counter, inner `sum8` checksums, and `0xff` offline sentinels;
  it is the case that showed the three fixes below. Lookup: 330 known IDs.
- Inference: checksum detection now also checks inner payload slices starting after a longer outer
  header (byte 3+, such as HID + vendor HCI framing where `sum8` covers `bytes[6:off]`) once
  standard whole-packet spans fail and at least three distinct checksum values are seen.
- Background polls: `_counter_candidates` now finds counter-bearing polls whose checksum sits
  inside a zero-padded HID report (not just at byte `n - 1`) or whose `+1` transaction counter is
  shared across commands and other polls on the same channel, and `find_background` groups
  counter-bearing polls that share a poll cycle.
- Counters: when commands and background polls share one `+1` transaction counter on the same
  endpoint, `pipeline.py` and `analyze_responses` now detect the counter across all channel
  messages together so irregular interleaving no longer hides it from commands or poll requests.
- Case study: SteelSeries Arctis Nova Pro Wireless (`1038:12e0`, `1038:12e5`), written from
  HeadsetControl. Sidetone, lights, non-uniform inactive time steps, presets, two-packet 10-band
  equalizer, and battery poll with a 3-state status byte (`01` offline, `02` charging, `08`
  online); it is the case that showed the two fixes above. Lookup: 329 known IDs.
- Inference: threshold-step commands with non-uniform thresholds (such as inactive time buckets
  0, 1, 5, 10, 15, 30, 60 minutes mapped to 0..6) are now marked `stepwise` directly on the
  lookup field. Before, `_steps` was only checked when a linear fit came within off-by-one, so
  non-linear threshold tables stayed plain lookups and rejected unseen intermediate values.
- Replies: an offline/absent reply is now also found when the status byte takes more than one
  value while the device is on (e.g. `0x01` offline, `0x02` charging, `0x08` online, as on the
  Arctis Nova Pro Wireless). Before, `find_absent` required exactly one other value in that byte,
  so a multi-state status byte was missed; single-other-value error/header bytes are still tried
  first, and a multi-value byte is only taken when it is not the reading itself or monotone with it
  (or is explained by another observed flag/mode such as charging).
- Replies: the message a device sends when there is nothing to read is now found when the app
  shows the same word for another reason too. A G933 that is off answers with an error (byte 2 =
  `ff`), and below 3150 mV the app also calls the battery unavailable for normal replies. That
  message was only looked for in a byte marking every reply shown with the word, so it was missed
  and the driver read the error replies as battery replies. A byte that marks two or more of them,
  and never a reply shown with a number, is now taken; the other replies keep the word and give the
  battery its cut, and each observation points to the reason found for it (`absent.seen` lists the
  times the message explains).
- Case study: SteelSeries Arctis 1 Wireless (1038:12b3), Arctis 7P and 7X, written from
  HeadsetControl. Sidetone, inactive time capped at 90 and the battery poll with the offline reply
  set aside; nothing had to be fixed. Lookup: 326 known IDs.
- Replies: a poll that gets no IN transfer of its own, but is followed every time by the same
  control read (a feature report the app writes and then reads back with GET_REPORT), now has that
  read as its reply. Before, the read was decoded on its own, and the driver read the report
  without sending the poll first, so a device that only fills the report after the request got
  stale data. The driver now sends the poll and then reads the report; the report shows the read
  setup on the reply line.
- Case study: Logitech G930 (046d:0a1f), written from HeadsetControl. Sidetone and the battery poll
  read back with GET_REPORT, raw byte 44..91 named with the floor and the clamp; it is the case that
  showed the read-back fix above. Lookup: 327 known IDs.

## v0.7.24 (2026-12-17)
Readings the app holds at its ends or shows as unavailable, replies set aside when there is nothing to read, pauses kept between packets, fixed opening packets kept out of polls, and a ROCCAT Elo 7.1 Air case study.
- Background polls: a fixed packet that opens (or closes) every action of one command is no
  longer taken for a poll. A lights change that sends the same first packet each time and then
  waits before the next one looked like a lone poll when the clicks fell at a steady pace, and
  every action lost it. A message sent once in every action of one name, at the same place among
  several, and never outside those actions, is now a step of that command.
- Drivers: a pause the app always leaves between the packets of one action is now kept. Some
  devices drop a packet sent right after another, and the app waits (75 ms for the ROCCAT Elo 7.1
  Air) before each one; the driver wrote them back to back. When the shortest pause before a later
  packet is 50 ms or more, the step gets a `wait` (in the JSON and the driver), the report notes
  it, and the driver sleeps that long before the packet.
- Replies: a reading the app holds at its ends is now named, with the clamp. The Arctis 9 app maps
  battery bytes `0x64` to `0x9a` to 0 to 100 and shows 100 above and 0 below; no line went through
  those, so the battery was left unnamed, and without them the driver read `0xa0` as 111. When
  nothing fits, the observations at an end value are set apart where the app may have held it, a
  fit on the rest is taken when it explains them, and the reading gets `clamp`; the report says
  `held within 0..100` and the driver holds the value the same way.
- Replies: a reading the app shows as a word past one end is now named, with that cut. Below its
  lowest calibration point the G535 app calls the battery unavailable; `seen battery unavailable`
  markers made the name one seen both as a number and as a word, and the battery was left unnamed,
  while without them the driver said 0 there. The number is now named from the other markers, and
  when every raw value seen with the word lies past one end of those seen with a number, the
  reading gets `blank`, the report says where, and the driver returns None past it.
- Replies: a reply that is another message while there is nothing to read is now set aside. A
  HID++ headset that is off answers the battery query with an error, byte 2 = `ff`, and the app
  shows the battery as unavailable. Those replies were decoded with the others, so byte 2 became a
  reading and the G933 battery was left unnamed. A word the app showed where it usually shows a
  number (`seen battery unavailable`) now points to the byte that marks such replies; they are left
  out before the bytes are read, the reply gets `absent`, the report notes it, and the driver
  returns None for the named readings.
- Case study: ROCCAT Elo 7.1 Air (1e7d:3a37), written from HeadsetControl. Inactive time as
  big-endian seconds and lights as four reports 75 ms apart; both fixes above came from it. Lookup:
  322 known IDs.

## v0.7.23 (2026-12-11)
Calibration curves for a battery read off the voltage, values moved to the next one the device knows, caps above the capture, and Logitech G933 and G535 case studies.
- Replies: a byte is no longer named after what the app showed when the app showed values far
  apart while that byte stayed the same. The high byte of a big-endian voltage moves once per 256
  mV, and a line of one raw step per 20 or 30 percent fitted it within one, so a battery reading
  was taken by the high byte, or left unnamed because it fitted both the high byte and the whole
  16-bit number. The report also writes a whole-number division with an offset as
  `(raw - 3000) // 12` instead of `raw - 3000 // 12`.
- Inference: a level the device caps at its top step is now capped above the highest captured
  level too. The Arctis Nova 7 mic volume is `level // 16` and stops at 7 from 128 up; 128 was
  captured and sent as 7, but the driver sent 8 for 144 and 15 for 255. The field now has a `cap`
  (in the JSON and the driver), the report shows `min(..., 7)`, and the note no longer says that
  values above the capture are not capped.
- Background polls: a message repeated in several actions of one command is no longer taken for a
  poll when the other actions of that command send it with other bytes. A sidetone the headset
  caps at 100 sends the same message for 100, 110, 120 and 128; clicked about once a second, those
  four copies looked like a poll every few seconds and the four actions lost their data.
- Inference: a level sent as it is up to a cap (`min(level, 100)`) is now fitted as `level` with
  a cap, like a power-of-two step. No line fitted the captured levels above 100, so the byte was a
  lookup of the captured levels and the driver refused any other level.
- Replies: a battery the app reads off the voltage through calibration points is now named. The
  G933 app shows 100 at 4100 mV, 80 at 3950, 60 at 3850 and so on, straight between two points with
  the fraction dropped; no formula fits that, so `seen battery` markers left the voltage unnamed.
  When no formula and no bit group fits, usb-rea now takes the fewest captured points that give
  every value shown, each stretch between two points holding a captured value it gets right. The
  report lists the points, JSON/MCP fields get `curve`, and the driver returns the same percentage.
- Inference: a value the device moves up (or down) to the next one it knows is now taken that
  way. The G535 only knows 0, 1, 2, 5, 10, 15 and 30 minutes of inactive time and sends 7 as 10
  and 45 as 30; the byte was a lookup of the captured times and the driver refused any other
  time. A byte that is the value itself for two or more captured values, and the next of the
  bytes seen for every other one, now sends the next known value for any value, and the report
  lists the values the device knows.
- Replies: calibration points may now lie between two captured values. The G535 app's points are
  4175, 3817, 3766, 3730 and 3664 mV, none of them among voltages captured every 10 mV, so no
  curve through captured points fitted and the battery was left unnamed. Points are now whole
  numbers anywhere in a gap; of the fewest that fit, round percentages and captured points come
  first, and the report notes the points that are a guess. The G535 driver now reads the battery
  right for every captured voltage and for 983 of the 990 voltages from 3310 to 4299 mV, one off
  for the rest.
- Case study: [Logitech G535 (046d:0ac4)](docs/case-studies/logitech-g535.md), written from
  HeadsetControl's `logitech_g535.hpp`. The generated driver matches HeadsetControl for every
  sidetone level and every inactive time, and the battery within one. Lookup: 321 known IDs.
- Case study: [Logitech G933 (046d:0a5b)](docs/case-studies/logitech-g933.md), written from
  HeadsetControl's `logitech_g633_g933_935.hpp`. The generated driver matches HeadsetControl for
  every sidetone level and both light states, and the battery reply names the battery (read
  off the voltage) and the charging bit. Lookup: 320 known IDs (the G633, G635, G733, G933 and G935).

## v0.7.22 (2026-12-10)
Readings the app floors, threshold steps, shared preset bytes, and Arctis 9 and Arctis 7+ case studies.
- Replies: a flag byte is no longer read as the high byte of a 16-bit reading. A battery level
  next to a charging flag (0 or 1) changes more smoothly as one little-endian number than the
  other way round, so the two bytes became one `u16le` reading and the battery could not be
  named. A high byte with only two values now has to carry (the low byte wraps when it steps)
  before the bytes are joined.
- Replies: a byte with only two values (a 0/1 flag) no longer fits a named reading through the
  off-by-one slack. Any flag is within one of a nearly flat line, so `seen battery` markers
  matched the charging flag as well as the battery byte and the battery was left unnamed.
- Replies: a named reading fitted with a line now needs three or more different raw values. A
  flag that is 1 only below some battery level splits the levels shown, and a rounded line can
  always put its step there, so `seen battery` fitted the flag exactly as well as the battery
  byte, and neither was named.
- Inference: a level curve that no formula fits is now kept as a lookup table even when two
  neighbouring levels send the same byte, as long as the byte only rises (or only falls) with the
  level. A log sidetone curve was left as an unknown byte, and the generated `set_sidetone()`
  took no level and always sent 0x00.
- Replies: a reading the app scales with whole numbers and shows without the fraction is now
  fitted as such. The Arctis 9 shows the battery as `(raw - 100) * 100 // 54` and the chatmix dial
  as `raw * 100 // 19`; usb-rea took rounded lines that were within one of that but off by one for
  25 of the 55 battery bytes and 8 of the 20 dial steps. When a rounded line is not exact, a
  division `(raw - x0) * n // d` (n of 1, 10, 100 or 1000) that gives every shown value is taken
  if it is the only one. The report, JSON (`ratio`) and the driver use it.
- Inference: with one number in the label, a byte that two values share is now a lookup too. An
  equalizer preset can send 0x18 in one band for presets 0 and 3; that byte was left unknown and
  the driver sent 0x00 there. The Turing Smart Screen orientation command (width and height swap
  between 320 and 480) now matches the reference for all four orientations. The Wireshark
  dissector labels such a byte with every value that sends it (`0/3`).
- Inference: a level taken as a few steps by thresholds is now kept as steps. The Arctis 7+
  sends sidetone 0..128 as 0 below 26, 1 below 51, 2 below 76 and 3 above; usb-rea took
  `round(value * 0.029)` with the misses sent as captured, which was wrong for 24 of the 129
  levels and sent 4 for 121..127. A byte that only rises (or only falls) with the level, with
  three or more steps and two or more captured levels per step, now sends the step of the nearest
  captured level when a line misses any captured level other than a cap, and the report notes
  where a threshold lies between two captured levels.
- Case study: [SteelSeries Arctis 9 (1038:12c2)](docs/case-studies/steelseries-arctis-9.md),
  written from HeadsetControl's `steelseries_arctis_9.hpp`. The generated driver matches
  HeadsetControl for every inactive time and the captured sidetone levels, and the status reply
  names the battery, charging flag, game and chat volume. Lookup: 309 known IDs.
- Case study: [SteelSeries Arctis 7+ (1038:220e)](docs/case-studies/steelseries-arctis-7-plus.md),
  written from HeadsetControl's `steelseries_arctis_7_plus.hpp`. The generated driver matches
  HeadsetControl on all 129 sidetone levels, any equalizer setting in half steps and all four
  presets, and the status reply names the battery, charging flag, game and chat volume. Lookup:
  313 known IDs.

## v0.7.21 (2026-12-09)
Poll cycles, capped power-of-two steps, offset bytes no longer read as bits, and HyperX Cloud Alpha Wireless and Arctis Nova 7 case studies.
- Background polls: an app that asks several questions back to back every cycle (connected?,
  charging?, battery level) is now read as one poll cycle. Each query is a background poll with
  its own reply, so the battery reading gets named from `seen` markers. Before, none of the
  queries counted as background, because each one always had the others close by, and their
  replies, 20 ms apart once a second, were taken for a status report stream every 20 ms.
- Multi-packet commands: when the value 0 sends only the first packet of the usual transaction
  (sidetone 0 sends "sidetone off" but no level packet), that action now joins the fit instead
  of being ignored as differently shaped. The first packet then shows its on flag, and the
  report and the driver skip the later packets for 0. Before, the driver sent "on" plus a level
  packet of 0 for sidetone 0.
- Status reports: a stream with long pauses between short bursts is no longer a status report
  stream. It now has to span at most twice its median gap per report.
- Inference: a byte that is a plain number plus an offset is no longer read as a bitfield. EQ
  gains -2..4 sent as `20 + gain` are 0x12..0x18, so only the low four bits changed and the byte
  was read as `0x10 | (gain + 4)`, which writes the wrong byte for any gain below -4. When the
  whole byte fits with whole numbers, a bitfield is now only kept if its own fit has no offset
  (a level in the low bits beside a constant flag bit, for example).
- Inference: a level divided by a power of two that the device caps at its top step is now
  fitted as such. The Arctis Nova 7 takes sidetone 0..128 as four steps, `level // 32` with 128
  kept at 3; usb-rea took `round(value * 0.028 - 0.1)`, which fits the captured levels but is off
  by one for 19 of 129 levels (3 instead of 2 for 95). Mic volume (`level // 16`, 8 steps) came
  out as `round(value * 0.06)`, off by one for 40 of 129 levels. The capped values are sent as
  captured, and the report says where the device stops.
- Report: a named reading keeps its own row in the reply table. Four or more neighbouring byte
  readings are shown as one `u8 readings` row, and that row also swallowed the ones named from
  `seen` markers, so a battery, game and chat volume next to a status byte did not show where
  each one was.
- Case study: [HyperX Cloud Alpha Wireless (03f0:098d)](docs/case-studies/hyperx-cloud-alpha-wireless.md),
  written from HeadsetControl's `hyperx_cloud_alpha_wireless.hpp`. The generated driver matches
  HeadsetControl on all 129 sidetone levels and reads the battery. Lookup: 306 known IDs.
- Case study: [SteelSeries Arctis Nova 7 Wireless Gen 2 (1038:227e)](docs/case-studies/steelseries-arctis-nova-7.md),
  written from HeadsetControl's `steelseries_arctis_nova_7.hpp`. The generated driver matches
  HeadsetControl on all 129 sidetone and mic volume levels and any equalizer setting, and the
  status reply names the battery, game and chat volume. Lookup: 308 known IDs.

## v0.7.20 (2026-12-08)
7-bit readings beside a flag bit, and a Corsair Void Wireless case study.
- Device responses: a number in the low 7 bits of a byte whose top bit is a flag, or in the
  high 7 bits of a byte whose low bit is a flag, is now named from `seen` markers. A battery
  percentage in bits 0-6 with a microphone-up bit in bit 7 (Corsair Void) was left unnamed
  because the whole byte is sometimes 128 higher than the percentage shown.
- Case study: [Corsair Void Wireless (1b1c:1b27)](docs/case-studies/corsair-void.md), written from
  HeadsetControl's `corsair_void_rich.hpp`. The generated driver matches HeadsetControl on all 129
  sidetone levels, and the driver reads the battery from bits 0-6 of the reply.

## v0.7.19 (2026-12-05)
Save packets after every command, integer map() scaling, on flags beside a level, poll replies between writes, channel numbers inside multi-value labels, and SteelSeries Rival 3 and Arctis 7 case studies.
- Labels: a channel number inside the name with two or more values after it (`led 1 color 255 0 0`)
  is now read as `led color` with the channel as the first value, the same as
  `led color 1 255 0 0`. Before, the label split into a command named `led 1 color 255 0` with
  the value 0, so every colour became its own command. The NZXT Smart Device V2 case study now
  checks both spellings.
- Inference: a value captured more than once no longer counts as extra evidence for a linear fit.
  Leave-one-out now drops every sample of a value together, and the off-by-one slack needs five
  distinct values. A polling rate captured as 1000, 125, 500, 250, 1000 Hz (bytes 01 04 02 03 01)
  came out as `round(value * -0.003 + 3.97)`; it is now a lookup table.
- Inference: a fit that is only right within one (vendor rounding, or a table that is nearly
  linear) now takes the candidate with the fewest misses instead of the first one, and the misses
  are kept: the report and the driver send those captured values exactly as captured and use the
  formula only for values in between. Before, a driver could send a different byte for a value
  that was in the capture.
- Case study: SteelSeries Rival 3 (1038:1824), written from rivalcfg's `rival3.py` (WTFPL). Zone
  colour with the zone as an argument, the polling rate as a lookup and the TrueMove Core DPI byte
  as a near-linear fit; the driver matches rivalcfg on every captured value, unseen zones and
  colours, and 73 of the 84 DPI table entries. The case study found the three fixes above.
- Transactions: a save or apply packet that the app sends after every command (the same bytes in
  every action) is now kept as the last packet of each command when every copy comes right after
  the action's own packet with the same short delay. Before, a packet seen in 80 % of the actions
  was always dropped as chatter, so the generated driver never sent the save.
- Inference: integer scaling such as `level * 18 // 128` (an Arduino-style `map()` from an app
  range to a device range) is now fitted exactly, as the line through the lowest and the highest
  captured value, with a -0.5 bias when the vendor code drops the fraction. It is tried after the
  plainest fits and before slopes with more decimals, and needs five distinct values. Before, a
  sidetone captured at nine levels came out as `round(value * 0.14)`, which fits those levels but
  writes 17 instead of 16 for 120.
- Inference: a byte that is one value for 0 and the same other value for every other level (three
  or more) is now an on flag beside the level: `0x01 if value != 0, else 0x00`. A sidetone sent
  as `06 35 01 00 <level>` and `06 35 00 00 00` for off left byte 2 unknown, and the driver sent
  the captured `01` for 0. The driver, the report and the Wireshark dissector know the flag.
- Device responses: a poll that comes after writes with no reply of their own (HID SET_REPORT),
  with no IN transfer in between, now gets its reply when the reply is closer to the poll than
  the poll is to the write before it. Before, the writes and the poll were one run with a single
  reply, the run was skipped, and a battery poll sent between settings lost its reading.
- Case study: SteelSeries Arctis 7 (1038:12ad), written from HeadsetControl's
  `steelseries_arctis_7.hpp` (GPL-3.0, no code copied). The save report after every setting, the
  sidetone level as `level * 18 // 128` with an on flag, inactive time, lights, and the battery from
  a poll sent between the settings; the driver matches HeadsetControl on all 129 sidetone levels.
  The case study found the four fixes above. `usb-rea lookup` knows the four Arctis 7 and Pro IDs
  that HeadsetControl drives with this class (a curated HeadsetControl set, 304 known IDs).

## v0.7.18 (2026-12-04)
Channel numbers in commands, fewer false session tokens and bitfields, an OpenRazer lookup set and an NZXT Smart Device V2 case study.
- Inference: a channel number in the label (`fan 2 60`) is now fitted where it shows up in the
  command: a byte with one bit set, picked by the channel (`1 << (value - 1)`, claimed when three or
  more different bits were seen), and a value written to a different byte for each channel at a
  fixed stride, with the other channels' bytes left 0. Before, the bit came out as a rounded
  `value * 1.5 - 1` and the duty bytes stayed unknown, so the generated driver never wrote the duty.
  The driver takes the channel and the value as two arguments; the dissector shows such bytes raw.
- Inference: a bitfield with a fractional scale is no longer taken when the whole byte fits with
  whole numbers. Captured duties 30, 50, 70 and 90 all share their two low bits and came out as
  bits 2-6 = `value / 4 - 0.5`, which writes 46 for 45.
- Handshake: a session token now needs at least two bytes that are neither 00 nor ff. A mostly
  zero firmware reply shared runs such as `01 00 00` with commands, and the driver would have
  copied a channel byte or a colour count from the live reply.
- Inference: an xor checksum over two copies of one value never changes, so it looked like a
  constant. The report now says when a constant byte equals the xor of the bytes before it and
  those bytes are copies of each other in every sample (Razer DPI with X = Y), with a ground-truth
  test against OpenRazer's `razer_chroma_misc_set_dpi_xy()`.
- Lookup: a curated OpenRazer set of 32 Razer mice and keyboards (300 known IDs, up from 268).
- New ground-truth case study and test: NZXT Smart Device V2 (1e71:2006), with packets written
  from what liquidctl's `smart_device.py` sends and fan reports modelled on a sample from its tests.
  The generated driver writes unseen fan duties per channel, LED colours and spectrum wave speeds
  byte-identical to the reference and decodes an unseen report with rpm and duty for each fan.
  `usb-rea lookup 1e71:2006` (and the other Smart Device V2 and RGB & Fan Controller IDs with
  three fans and two LED channels) links the write-up.

## v0.7.17 (2026-12-03)
Status reports the device sends on its own, readings split into a whole number and tenths, and an NZXT Kraken X53/X63/X73 case study.
- Device responses: status reports the device sends on its own (no query, a steady rhythm, such as
  a HID cooler reporting every 0.5 s) are now found and decoded as one stream. Before, each command
  took the next report as its "reply", so every report was split over the commands with a handful
  of samples each. Report section "Status report N (sent by the device on its own)", source
  `report` and `period_ms` in the JSON, `read_status_report_<n>()` in the generated driver.
- Named readings: a value shown with decimals is also tried as a whole-number byte followed by a
  byte of tenths or hundredths (`temp = byte 15 + byte 16 / 10`), which has to match every digit
  the app showed. Before, the whole-number byte alone took the name and the decimals were lost.
  A 16-bit reading is now also found when the smoothness guess grouped its bytes the other way.
- Inference: one value written to several bytes of a command (one duty per temperature step) is
  no longer read as a chain of sum/xor checksums or as a 32-bit number with a scale of 16843009.
  Each byte is the value, the report shows them as one row and notes the copies.
- New ground-truth case study and test: NZXT Kraken X53/X63/X73 (1e71:2007), with packets written
  from what liquidctl's `kraken3.py` sends and status reports modelled on a sample from its tests.
  The generated driver writes unseen pump duties and ring colours byte-identical to the reference
  and decodes an unseen status report. `usb-rea lookup 1e71:2007` links the write-up.

## v0.7.16 (2026-12-02)
Scan order from the test card, commands in zero-padded frames, and a Thermalright ALi LCD case study.
- Image streams: a command at the start of a frame whose last packet is zero padded to a whole
  packet is now found. The byte count no longer gives the command length, so it is taken from the
  bytes every frame starts with, within what the zero padding allows, ending on a whole pixel.
  A per-packet header whose bytes vary with no meaning no longer wins over such a command.
- Image streams: the test card now also gives the scan order (row or column first, and from which
  corner), and which of two sizes with the same byte count (320x240 or 240x320) the screen has.
  The generated `send_image()` turns an upright Pillow picture into that order. Report line
  "Scan order", `scan` in the stream JSON.
- Handshake: no checksum is claimed over bytes that are all zero (a reply padded with zeros fit
  `sum16` of nothing).
- New ground-truth case study and test: Thermalright ALi 480x480 HID LCD (0418:5304), with packets
  built by the code from linux-thermalright-lcd-control's `hid_devices.py`, `display_device.py`,
  `image_encoder.py` and `device_probe.py`. The generated driver replays the F5 handshake and sends
  an unseen picture byte-identical to the reference (apart from the top row the reference zeroes).
  `usb-rea lookup 0418:5304` links the write-up.

## v0.7.15 (2026-11-30)
Values packed across a byte boundary, truncated scales, a Turing Smart Screen case study, and `usb-rea demo --device fan --try`.
- Inference: a number packed across a byte boundary at a bit shift, with the rest of both bytes
  zero (a 10-bit field written as `x >> 2`, `(x & 3) << 6`), is now found as a bitfield in a 16-bit
  little- or big-endian span instead of one 8-bit value plus a byte that could not be explained.
  Bitfields now keep their byte order in the command model, the generated driver and the dissector.
- Inference: a vendor app that truncates (`int(x)`) instead of rounding is matched exactly (written
  as a half-integer bias, `round(v - 0.5)` is `floor(v)`) when there are at least 5 samples.
- New ground-truth case study and test: Turing Smart Screen 3.5" rev A (1a86:5722), with packets
  built by the code from turing-smart-screen-python's `lcd_comm_rev_a.py`. The generated driver
  matches it for all 101 brightness levels and for a bitmap region it never saw.
  `usb-rea lookup 1a86:5722` links the write-up.
- Wireshark dissector: a command is only matched when the fixed bits beside its bitfields match too
  (a different command that differs from it only in those bits was labelled as it).
- Report: the packed 10-bit region line no longer says "5 bytes fields".
- `usb-rea demo --device fan --try`: after writing the driver, load it and drive a simulated fan
  (`simfan.py`) that follows the synthetic fan's real protocol: session token, CRC16, modes,
  color only in turbo. Prints every packet on the wire and the fan's final state. The demo GIF
  (and a new MP4) now show this.
- README: links to the Hackaday, How-To Geek and CNX Software write-ups.
- docs: Arch Linux install in the FAQ (`pipx install usb-rea`, `wireshark-cli` for capture). The
  capture error now also mentions the Arch package, not only `apt install tshark`.
- docs: the four case studies now live under `docs/case-studies/` (the two existing walk-throughs,
  plus the real LC III capture that found two parser bugs, and the Jungle Leopard 9.16" panel).
  `usb-rea lookup 33c3:7788` points at that write-up.

## v0.7.14 (2026-11-12)
Eight more offline USB IDs for `usb-rea lookup`, now 267 in total.
- `usb-rea lookup`: 8 more offline USB IDs, all copied from public sources: the remaining
  linux-thermalright-lcd-control displays and its LED controller (ALi HID type 3, Frozen
  Warframe and other SCSI LCDs, Winbond LED controller, each linked to the exact source file)
  and liquidctl's two experimental MSI Coreliquid matches. A test now catches repeated VID:PIDs.

## v0.7.13 (2026-11-11)
Larger offline `usb-rea lookup` table, a known-devices page, and clearer lookup errors.
- `usb-rea lookup`: the offline known-device table now covers the USB IDs documented by
  liquidctl (Kraken, Hydro, Asetek, Commander, HUE 2, Aura, Lian Li Uni, Aquacomputer and
  others), every rivalcfg SteelSeries mouse, further turing-smart-screen-python revisions
  (rev C/D, WeAct, native USB Turing screens), linux-thermalright-lcd-control, and a
  curated OpenRGB set (Thermaltake Riing, Cooler Master ARGB hubs, plus IDs those projects
  share). Each entry cites the public source file. Listed in `docs/known-devices.md`.
- `usb-rea lookup` also accepts the `ID 1e71:170e` form from `lsusb`. A bad argument now
  says a VID:PID or a capture path was expected, instead of only showing the parse error.

## v0.7.12 (2026-11-10)
Look up a VID:PID against known open-source drivers before capturing, plus a short README TL;DR and vs Wireshark section.
- `usb-rea lookup VID:PID` (or a capture file) and the MCP tool `lookup_device`: before capturing,
  says whether an open-source project already documents the device's protocol (liquidctl Kraken X/Z
  and Hydro Platinum family, rivalcfg Rival 100/105, turing-smart-screen-python, linux-thermalright-lcd-control,
  usb-rea case studies) with links, notes and limits, plus vendor/product names from the local
  `usb.ids`. Offline by default; `--online` also queries OpenDeviceDB's read-only API (only the ID
  is sent) and reports the error instead of failing when there is no network. Unknown IDs stay
  unknown. Suggested in Discussion #3.
- docs: short TL;DR and a "How is this different from Wireshark?" section near the top of the README.

## v0.7.11 (2026-11-06)
BMP and WebP image streams, plus ASUS TUF LC III LCD case study docs.
- image streams: WebP frames (`RIFF....WEBP` magic, RIFF chunk size for frame length, width/height from
  VP8X canvas or VP8L/VP8 bitstream) are found the same way as JPEG/PNG/GIF/BMP;
  `send_image()` accepts WebP file bytes. Synth: `make_capture(..., image_stream=True, webp=True)`;
  `usb-rea demo --device lcd --webp`.
- image streams: Windows BMP frames (`BM` magic, `bfSize` frame length, width/height from
  BITMAPINFOHEADER including top-down negative height) are found the same way as JPEG/PNG/GIF;
  `send_image()` accepts BMP file bytes. Synth: `make_capture(..., image_stream=True, bmp=True)`;
  `usb-rea demo --device lcd --bmp`.
- docs: ASUS TUF Gaming LC III LCD case study from the trimmed real USBPcap fixture
  (`docs/case-studies/asus-tuf-lc3.md`), linked from VALIDATION and README.

## v0.7.10 (2026-11-04)
Raw screen streams whose draw command starts the first pixel packet.
- raw image streams whose draw command is the start of the frame's first pixel packet (no packet of
  its own): the region fields are read from the start of each frame, and the reading is kept where
  every frame is that many pixels plus a command of the same length (up to 32 bytes). `streams`
  gains `header_inline`; the report says "Command at the start of each frame's first packet", the
  byte order and test card are read after the command, a byte count field counts only the pixels,
  and `send_image()` puts the command in front of the pixels before cutting them into packets.
- synth: `make_capture(..., raw="rgb565", inline=True)`; `usb-rea demo --device lcd --raw rgb565 --inline`.

## v0.7.9 (2026-11-03)
States the device reports, and mode switches inside an action.
- states the device reports: a command the app only sent while a named status reply byte (a
  `seen mode turbo` mode or an on/off flag) showed one value gets `requires` with `source: "reply"`
  (reply, byte, value, count, other values, reply and command frames, and the `setter` command that
  made the reply show that value, if any). The report and CLI demo list it; the driver reads the
  status first and switches with the setter, or raises `StateError`.
- mode switches inside an action: a multi-packet action whose first packet is a state command with
  one fixed value, and whose last packet (if any) puts back the value from before or one fixed value,
  keeps only its own packets and gets `switch` (also under `switches`). The driver sends the state
  command around the action, as the app did.
- synth: `make_capture(..., device="fan", reported=True)` (`press mode N` labels for the fan's own
  button) and `make_capture(..., device="fan", switch=True)`.

## v0.7.8 (2026-11-02)
Image streams whose frames span several endpoints.
- image streams over several endpoints: for a device with more than one host->device channel the
  channels are also merged by time, so frames whose packets alternate between two endpoints, go to
  one endpoint and then another, or whose draw command goes to the command endpoint are found as one
  stream (kept only when most frames really span endpoints and it explains as many frames and packets
  as the per-endpoint guesses; two screens with their own frame rates stay two streams). `streams`
  gains `endpoints`, `endpoint_layout` (`alternate`, `blocks`) and `header_endpoint`; the report
  lists them and `send_image()` writes each packet and the draw command to the right endpoint.
- synth: `make_capture(..., image_stream=True, endpoints="alternate"|"blocks"|"command")`;
  `usb-rea demo --device lcd --endpoints alternate`.

## v0.7.7 (2026-11-01)
RGB or BGR on raw screen streams, settled with a test card.
- raw image streams: RGB or BGR channel order. Pixels alone can't tell red from blue, so it is
  settled by frames that show the new test card (`usb-rea testcard`, a PNG that is 1/2 red, 1/4
  green, 1/8 blue, 1/8 white; the shares survive scaling, rotation and mirroring). Only one reading
  of the pixels (RGB or BGR, and for RGB565 little or big endian) gets them right. `streams` gains
  `channel_order` (`rgb`, `bgr` or null for unknown) and `channel_evidence` (frames checked and
  matched, agreement, confidence); below 90% agreement it stays unknown. A test card also settles
  the RGB565 byte order. The report has a "Channel order" line, and `send_image()` swaps red and
  blue for a BGR screen (RGB when unknown).
- synth: `make_capture(..., raw=..., testcard="rgb"|"bgr")` shows the test card in a few frames;
  `usb-rea demo --device lcd --raw rgb565 --testcard bgr`.

## v0.7.6 (2026-10-31)
A real user's LCD capture as a test, and two fixes it found.
- USBPcap: control IN data that arrives in the "complete" record (stage 3) is read, so VID:PID is
  found in captures where the GET_DESCRIPTOR reply was missed before.
- tests: a trimmed, blanked copy of a real ASUS TUF Gaming LC III LCD capture (shared in
  liquidctl#936) checks the brightness command and the JPEG stream end to end.
- image streams: the per-frame ack is counted per frame (a fixed device->host message between one
  frame's start and the next) instead of over the whole capture, so bursts of acks while no frames
  go out no longer hide it, and the acks are no longer mistaken for replies to a command. `ack`
  gains `frames_acked`.

## v0.7.5 (2026-10-30)
Raw pixel streams to a screen.
- raw image streams: RGB565 and RGB888 pixels with no image file format are found by size. Runs of
  large host->device packets with no pause between them whose payload is a common screen size
  (width x height x 2 or 3), or the region a short draw command sent just before names (x, y, width,
  height or x0, y0, x1, y1 as 16-bit LE/BE fields, or four packed 10-bit fields as on the Turing
  Smart Screen rev A), are frames of a stream when there are at least 3. Partial redraws count with
  a region; one transfer per frame and frames sent back to back are split by the screen size. The
  pixels and draw commands are set aside like JPEG streams, other commands on the endpoint stay.
  `streams` gains `raw`, `header_packet`, `region`, `length_field`, `byteorder` (RGB565 order from
  pixel smoothness), `size_alternatives`, `frame_bytes` and `regions`; the report has a raw variant
  of the "Image stream" section.
- 16-bit header fields: a packet count or index above 255 in a per-packet header is read as a u16
  (`nn nn`, `ii ii`, with `count_width`/`count_endian`, `index_width`/`index_endian`); the driver


