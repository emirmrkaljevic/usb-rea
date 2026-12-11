# Validation

usb-rea is validated without anyone's hardware in four ways. All of them run in CI (`pytest`).

| Suite | What it proves | File |
|---|---|---|
| Synthetic lamp | constant header, command byte, scaled value, sum8, over bulk and HID SET_REPORT | `tests/test_infer.py` |
| Synthetic fan controller | rolling counter, 16-bit big-endian value, 3-value RGB, lookup table, CRC16/MODBUS | `tests/test_infer_advanced.py` |
| liquidctl Kraken X (1e71:170e) | recovers `02 4d <channel> 00 <duty>` exactly as liquidctl's `kraken2.py` builds it | `tests/test_validation.py` |
| rivalcfg Rival 100 (1038:1702) | recovers non-linear DPI/polling lookup tables and RGB color as in rivalcfg's `rival100.py` | `tests/test_validation.py` |
| liquidctl Hydro H100i Platinum (1b1c:0c18) | recovers prefix, sequence counter (+8), duty scale, pump mode and CRC8 as in `hydro_platinum.py`; [case study](case-studies/corsair-hydro-platinum.md) | `tests/test_case_hydro_platinum.py` |
| turing-smart-screen-python, Turing 3.5" rev A (1a86:5722) | CDC serial on one bulk endpoint: brightness in a 10-bit field packed across two bytes (inverted scale, `int()` truncation), screen on/off, 3-packet clear, raw RGB565 bitmap stream with x0, y0, x1, y1 as packed 10-bit fields; driver byte-identical to `lcd_comm_rev_a.py` for all 101 brightness levels and an unseen region; [case study](case-studies/turing-smart-screen.md) | `tests/test_case_turing_smart_screen.py` |
| linux-thermalright-lcd-control, Thermalright ALi LCD (0418:5304) | HID interrupt endpoints: the 1040-byte F5 handshake, raw RGB565 frames with an 8-byte header (`69 88 ww ww hh hh 00 00`) at the start of the first of 901 zero-padded 512-byte reports, scan order (column by column, bottom to top) from the test card; driver byte-identical to `hid_devices.py` and `encode_rgb565_le_columns()` for an unseen picture with a black top row; [case study](case-studies/thermalright-ali-lcd.md) | `tests/test_case_thermalright_ali.py` |
| liquidctl Kraken X53/X63/X73 (1e71:2007) | HID interrupt endpoints: status reports the device sends every 0.5 s with no query, found as one stream with liquid temperature as byte 15 + byte 16 / 10, pump rpm `u16le` and pump duty named from what the app showed; pump duty curve `72 01 00 00` + 39 copies of the duty + the 100% failsafe; ring colour `2a 04 02 02 ...` as g r b; driver byte-identical to `kraken3.py` for unseen duties and colours and decodes an unseen report; [case study](case-studies/nzxt-kraken-x3.md) | `tests/test_case_kraken_x3.py` |
| liquidctl Smart Device V2 (1e71:2006) | HID interrupt endpoints: fan duty per channel from `fan <channel> <duty>` labels, the channel as a bit (`1 << (channel - 1)`) in byte 2 and as the byte the duty goes to (3-5, the others 0); LED colour `28 03 <channel> ...` as g r b and spectrum wave speed; fan reports sent every 0.5 s with rpm (`u16le`) and duty for each fan and the noise level, named from what the app showed; driver byte-identical to `smart_device.py` for unseen channels, duties, colours and speeds and decodes an unseen report; [case study](case-studies/nzxt-smart-device-v2.md) | `tests/test_case_smart_device_v2.py` |
| rivalcfg Rival 3 (1038:1824) | HID SET_REPORT: zone colour `05 00 <zone> r g b 64` from `zone <n> color r g b` labels with the zone as the first argument, polling rate as a lookup even with one value captured twice, sensitivity as `round(dpi * 0.0233 - 1)` with the one captured miss (3200) sent as captured; driver byte-identical to `rival3.py` for every captured value, unseen zones and colours, and 73 of the 84 TrueMove Core DPI entries; [case study](case-studies/steelseries-rival-3.md) | `tests/test_case_rival3.py` |
| HeadsetControl Arctis 7 (1038:12ad) | HID SET_REPORT with report id 0x06: the save report `06 09` after every setting kept as part of each command, sidetone `06 35 <on flag> 00 <level * 18 // 128>` (on flag 0x01 for any level but 0, integer map through the lowest and highest captured level), inactive time, lights, battery named in a poll sent between the settings; driver byte-identical to `steelseries_arctis_7.hpp` for all 129 sidetone levels; [case study](case-studies/steelseries-arctis-7.md) | `tests/test_case_arctis7.py` |
| HeadsetControl Corsair Void Wireless (1b1c:1b27) | sidetone feature report with the level in the low 6 bits of a byte whose top two bits are always set, inverted lights, notification sound, battery in bits 0-6 of a reply byte with a microphone-up flag in bit 7; driver byte-identical to HeadsetControl for all 129 sidetone levels; [case study](case-studies/corsair-void.md) | `tests/test_case_corsair_void.py` |
| HeadsetControl HyperX Cloud Alpha Wireless (03f0:098d) | 31-byte HID output reports `21 bb <command>`: sidetone as an on flag plus a level packet, with only the "off" packet sent for 0, inactive time, voice prompts, battery named in a cycle of three back-to-back poll queries (connected, charging, level); driver byte-identical to HeadsetControl for all 129 sidetone levels and reads the battery; [case study](case-studies/hyperx-cloud-alpha-wireless.md) | `tests/test_case_cloud_alpha_wireless.py` |
| HeadsetControl Arctis Nova 7 Gen 2 (1038:227e) | 64-byte HID output reports `00 <command>`: sidetone `level // 32` and mic volume `level // 16` capped at the top step from 128 up, save packets `00 09` and `06 09` kept in the commands that send them, mic LED, inactive time, volume limiter, Bluetooth settings, a ten-band equalizer as `20 + gain`, battery, game and chat volume named in the status reply; driver byte-identical to HeadsetControl for all 129 sidetone and mic volume levels and any equalizer setting; [case study](case-studies/steelseries-arctis-nova-7.md) | `tests/test_case_arctis_nova7.py` |
| HeadsetControl Arctis 9 (1038:12c2) | 31-byte HID output reports, each setting followed by the save packet `90 00`: a log sidetone curve (levels 96 and 100 share a byte) kept as a lookup of the captured levels, inactive time as `u16be` seconds (`minutes * 60`), battery, charging flag (a 0/1 byte beside the battery, not joined to it as a 16-bit reading), game and chat named in the status reply; driver byte-identical to HeadsetControl for every inactive time and the captured sidetone levels; [case study](case-studies/steelseries-arctis-9.md) | `tests/test_case_arctis9.py` |
| HeadsetControl Arctis 7+ (1038:220e) | 64-byte HID output reports `00 <command>`, each setting followed by the save packet `00 09`: sidetone as four threshold steps (below 26, 51, 76), inactive time, a ten-band equalizer in half steps as `0x18 + 2 * gain`, four presets as lookups (two presets share a band byte), battery in steps of 25 %, charging flag, game and chat named in the status reply; driver byte-identical to HeadsetControl for all 129 sidetone levels, any equalizer setting and all presets; [case study](case-studies/steelseries-arctis-7-plus.md) | `tests/test_case_arctis7plus.py` |
| HeadsetControl Logitech G933 (046d:0a5b) | 20-byte HID++ long messages `11 ff <feature>`: sidetone as the level capped at 100 (100 to 128 send one message, kept out of the background polls), lights as two messages (strips, then logo) with mode 2 or 0, battery percentage read off the `u16be` voltage through calibration points and charging as bit 1 of the state byte named in the battery reply; driver byte-identical to HeadsetControl for every sidetone level and both light states, and the same battery percentage for every voltage from 3150 to 4300 mV; [case study](case-studies/logitech-g933.md) | `tests/test_case_g933.py` |
| HeadsetControl Logitech G535 (046d:0ac4) | 20-byte HID++ long messages `11 ff <feature>`: sidetone as `level * 100 // 128`, inactive time moved up to the next of 0, 1, 2, 5, 10, 15 or 30 minutes, both answered with the same bytes, battery percentage read off the `u16be` voltage through calibration points between captured voltages and charging as bit 1 of the state byte; driver byte-identical to HeadsetControl for every sidetone level and every inactive time from 0 to 255, battery the same for 983 of 990 voltages and one off for the rest; [case study](case-studies/logitech-g535.md) | `tests/test_case_g535.py` |
| OpenRazer, Razer Viper Mini DPI (1532:008a) | 90-byte HID feature reports over SET_REPORT (`21 09 00 03`): class `04` id `05`, transaction id `ff`, DPI X and Y as `u16be`, `xor8` of bytes 2-87 at byte 88 as in `razer_chroma_misc_set_dpi_xy()` / `razer_calculate_crc()`; driver sends byte-identical reports for unseen DPI pairs. With X = Y (the vendor app default) the xor never changes and the report says the constant byte 88 may be a checksum | `tests/test_case_razer_dpi.py` |
| ASUS TUF Gaming LC III LCD (0b05:1c7b) | real USBPcap capture: brightness on EP 0x01 (byte 4 = percent), 320x320 JPEG stream on EP 0x03 with `08 nn 00 80` / `08 ii 00 00`, ack `08 81` on EP 0x84, VID:PID from USBPcap stage-3 GET_DESCRIPTOR; [case study](case-studies/asus-tuf-lc3.md) | `tests/test_user_capture_lc3.py` |
| CRC catalogue | CRC8/CRC16 variants match the standard `123456789` check values | `tests/test_checksums.py` |
| Wireshark dissector | generated Lua plugin labels every command in tshark 4.4, values match, checksums verify, a corrupted checksum is flagged; Lua checksum helpers match the Python ones | `tests/test_dissector.py` |
| Real captures | parser handles public usbmon/USBPcap captures (downloaded on demand) | `tests/test_public_pcaps.py` |

The driver generated from each capture is also executed against a mocked pyusb device and must emit
byte-identical packets for values that were **never captured**.

## Emulated USB gadget (local only)
`scripts/gadget_e2e.sh` turns the machine into its own USB device: it creates a vendor-defined HID "lamp" on
`dummy_hcd` through configfs, captures the real kernel traffic with usbmon while writing lamp commands to the
hidraw node, runs usb-rea on the capture and checks that the inferred brightness and hue commands encode exactly
like the reference encoder, including values that were never written.

It needs a kernel with `CONFIG_USB_DUMMY_HCD`, `CONFIG_USB_LIBCOMPOSITE`, `CONFIG_USB_CONFIGFS_F_HID` and
`CONFIG_USB_MON`, plus root. That is why it is not in CI: the GitHub hosted runner kernel has no `dummy_hcd`, and
Ubuntu's generic kernel is built without it too (`# CONFIG_USB_DUMMY_HCD is not set`), so booting it in a VM does
not help. Arch, Fedora or a self-built kernel usually work. To run it:

```sh
zgrep DUMMY_HCD /proc/config.gz 2>/dev/null || grep DUMMY_HCD /boot/config-$(uname -r)   # want =m or =y
sudo apt install tshark            # or your distro's wireshark-cli, for dumpcap
pip install -e .
sudo env "PATH=$PATH" bash scripts/gadget_e2e.sh
```

It prints `gadget e2e OK` and the temp directory with the capture and report, and removes the gadget on exit.

## Not yet covered
* Emulated USB gadget in CI (see above, needs a runner kernel with `dummy_hcd`).
* Real hardware. Captures + action labels from users are very welcome (open an issue).
