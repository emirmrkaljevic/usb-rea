# Case study: Sony INZONE H5 (054c:0ebf)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Sony INZONE H5 device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl) (GPL-3.0,
by Denis Arnst and contributors) at commit
[`7821938`](https://github.com/Sapd/HeadsetControl/tree/7821938), in
[`lib/devices/sony_inzone_h5.hpp`](https://github.com/Sapd/HeadsetControl/blob/7821938/lib/devices/sony_inzone_h5.hpp)
and the shared protocol in
[`lib/devices/protocols/sony_inzone_protocol.hpp`](https://github.com/Sapd/HeadsetControl/blob/7821938/lib/devices/protocols/sony_inzone_protocol.hpp).
No code was copied; the test builds the same bytes from the description below. HeadsetControl
speaks to the Sony-vendor HID collection (usage page `0xFF04`, report id `0x02`); here the
capture models interrupt OUT EP `0x02` and interrupt IN EP `0x82`.

The whole run is a test in CI:
[`tests/test_case_sony_inzone_h5.py`](../../tests/test_case_sony_inzone_h5.py).

## The protocol, per the reference

* 64-byte HID reports with report id `02`, zero padded. Each report wraps a Sony vendor
  Bluetooth HCI frame (command opcode `0xFC00` on host-to-device writes, vendor event `0xFF` on
  replies).
* Command layout: `02 <hid_len> 01 00 fc <param_len> 96 c3 41 <event_id> <event_type> <tid_lo> <tid_hi> <payload...> <checksum>`,
  where `tid` is a 16-bit little-endian transaction counter incremented on every message across
  all commands and polls, and `checksum` is `sum(bytes[6 : 13 + len(payload)]) & 0xff`.
* Event reply layout: `02 <hid_len> 04 ff <param_len> 00 96 c3 14 <event_id> <event_type> <tid_lo> <tid_hi> <payload...> <checksum>`,
  echoing `event_id` and `tid`, with `checksum = sum(bytes[5 : 13 + len(payload)]) & 0xff`.
* Sidetone (`event_id = 0x23`, `event_type = 0x02`): payload `<dev_level> ff`, mapping 0..128 to 0..50.
* Mic volume (`event_id = 0x24`, `event_type = 0x02`): payload `00 <dev_level> ff`, mapping 0..128 to 0..50.
* Battery poll (`event_id = 0x04`, `event_type = 0x01`): reply payload `<charger> <percent>`,
  with `charger` 0 or 1 and `percent` 0..100, or `ff` when the headset is offline.
* Chatmix poll (`event_id = 0x22`, `event_type = 0x01`): reply payload `<balance>`, 0..90 in
  steps of 10, or `ff` when the headset is offline.

Not in the reference, so my assumption: the charger byte is `00` while the headset is offline.

## The "capture"

Six sidetone levels and six mic volume levels interleaved irregularly across twelve 1-second poll
cycles, where each cycle polls battery (`04`) and chatmix (`22`) back to back while all four
message types share the single `+1` transaction counter. Two of the twelve cycles return `ff`
(headset offline) with `seen battery unavailable` and `seen chatmix unavailable` markers.

## What usb-rea recovered

| Message | Result |
|---|---|
| `sidetone` | `event_id 0x23`, byte 11 `counter (+1 per message)`, byte 13 linear `0..50`, byte 15 `sum8(bytes[6:15])` |
| `mic volume` | `event_id 0x24`, byte 11 `counter (+1 per message)`, byte 14 linear `0..50`, byte 16 `sum8(bytes[6:16])` |
| battery poll (`04`) | request with byte 11 `counter (+1)` and byte 13 `sum8(bytes[6:13])`; reply echoes byte 9 and byte 11, byte 13 bit 0 named `charging`, byte 14 named `battery` (`unavailable above 100`), byte 15 `sum8(bytes[5:15])` |
| chatmix poll (`22`) | request with byte 11 `counter (+1)` and byte 13 `sum8(bytes[6:13])`; reply echoes byte 9 and byte 11, byte 13 named `chatmix` (`unavailable above 90`), byte 14 `sum8(bytes[5:14])` |

The generated driver sends byte-identical packets for commands and polls using one shared
`self.seq` counter and exact `sum8` checksums, decodes online and charging replies with
`checksum_ok = True`, and returns `None` for `battery` and `chatmix` when the reply carries `0xff`.

## What it showed

Three fixes came out of this headset:

1. **Checksums over an inner payload after a longer outer header.** Before, checksum detection
   only tried `bytes[0:off]`, `[1:off]`, `[2:off]` and `[off+w:]`, so the Sony HID+HCI header
   (6 bytes before the vendor payload) caused `sum8(bytes[6:15])` and `sum8(bytes[6:16])` to be
   missed. Standard whole-packet spans are still tried first; inner spans starting at byte 3+ are
   now tried when at least three distinct checksum values are observed.
2. **Counter-bearing polls with mid-packet checksums and shared counters.** Before,
   `_counter_candidates` only masked `{j}` or `{j, n - 1}`, missing zero-padded 64-byte HID
   reports whose checksum sits right after the active payload (byte 13 instead of byte 63), and
   required each poll stream alone to step by `+1`. It now checks any second varying byte and
   accepts a channel-wide `+1` counter, and `find_background` groups counter-bearing polls that
   share a poll cycle.
3. **Channel-wide counters across interleaved commands and polls.** When commands and polls share
   one `+1` transaction counter, dropping polls before `infer()` left irregular gaps in both
   streams. `pipeline.py` now passes background messages to `infer()` for counter detection, and
   `analyze_responses` shares channel counters with `query_command()`.

## Limits

* The 16-bit transaction counter stays below 256 in a short capture, so byte 12 stays constant
  `0x00` and only byte 11 is inferred as a 1-byte rolling counter.
* Unsolicited `NTFY_ACTIVE` events (`tid = 1`) are not modelled in this capture.
