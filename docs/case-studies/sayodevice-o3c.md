# SayoDevice O3C (8089:0009)

A real SayoDevice O3C capture shared by
[@storagebits](https://github.com/storagebits/sayo-rea). The keypad's configurator runs in the
browser and talks to the device over WebHID, so the frames were recorded there and converted to a
pcap. Eight 1024-byte lighting writes from `capture/o3c.pcap` (MIT licensed, see
`tests/data/SOURCES.md`) are kept in `tests/test_case_sayo_o3c.py`: four brightness changes and
four speed changes, sent as interrupt OUT reports on EP 0x02.

## What the wire traffic looks like

- Every frame starts with `22 12`, followed by a 16-bit little-endian checksum at bytes 2-3 and a
  16-bit little-endian length at bytes 4-5.
- **Brightness:** bytes 6-14 are `26 00 73 00 ff 01 05 00 21`, and byte 15 is the brightness value.
- **Speed:** bytes 6-13 are the same, byte 14 is the speed value, and byte 15 is `0x03`.
- The checksum is the sum of every 16-bit little-endian word of the whole 1024-byte frame, except
  the checksum word itself. For example, brightness 10 carries `3f 04` (`0x043f`) and speed 60
  carries `5a fd` (`0xfd5a`).

## What usb-rea recovered

Running the capture with action labels (`brightness <n>`, `speed <n>`) recovered:

- `brightness` with the value at byte 15 and `speed` with the value at byte 14.
- For both commands, bytes 2-3 as a `u16le` `sum16w_le` checksum over bytes 0-1023, with the
  checksum's own bytes counted as 0.
- A generated `driver.py` whose `encode` matches the real frames for values never captured (1, 42,
  100 and 200), checksum included, and a Wireshark dissector that checks the word sum in place.

## Fix that came out of it

**A 16-bit word-sum checksum stored inside its own frame (`checksums.py` and the checksum users):**
before v0.7.27 usb-rea did not know the little-endian 16-bit word sum, so bytes 2-3 were left
unexplained or taken for part of the value. `sum16w_le` is now recognized, including when the
checksum sits in the middle of the range it covers, and reports, generated drivers and dissectors
compute it with the checksum's own bytes treated as 0.

## Limits

- Only the brightness and speed writes are in the test; other O3C settings and the device's replies
  are not covered.
- The capture holds only what the web configurator sent and received, and its endpoint numbers are
  made up by the conversion.

## Run it yourself

```bash
pytest tests/test_case_sayo_o3c.py
```
