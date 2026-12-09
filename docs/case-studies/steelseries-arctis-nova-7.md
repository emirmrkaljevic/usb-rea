# Case study: SteelSeries Arctis Nova 7 Wireless Gen 2 (1038:227e)

**Honesty note.** This is not a capture from my own hardware. The packets were written from the
Arctis Nova 7 device class in [HeadsetControl](https://github.com/Sapd/HeadsetControl)
(GPL-3.0, by Denis Arnst and contributors) at commit
[`4303f57`](https://github.com/Sapd/HeadsetControl/tree/4303f5744de9cbeaee87c5ba85e8f37968865b5a),
in [`lib/devices/steelseries_arctis_nova_7.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/steelseries_arctis_nova_7.hpp),
with the shared Nova code in
[`lib/devices/protocols/steelseries_protocol.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/protocols/steelseries_protocol.hpp)
and the sidetone steps from `mapSidetoneToDiscrete()` in
[`lib/devices/device_utils.hpp`](https://github.com/Sapd/HeadsetControl/blob/4303f5744de9cbeaee87c5ba85e8f37968865b5a/lib/devices/device_utils.hpp).
No code was copied; the test builds the same bytes from the description below. HeadsetControl
writes 64-byte HID reports and reads the status reply. Here each 64-byte buffer goes out whole as
interrupt OUT on endpoint 0x04 and the reply comes on interrupt IN endpoint 0x84. That transport
is my assumption, not part of the reference.

The whole run is a test in CI: [`tests/test_case_arctis_nova7.py`](../../tests/test_case_arctis_nova7.py).

## The protocol, per the reference

Every write is a 64-byte buffer `00 <command> [<value>...]`, zero padded.

* Sidetone: `00 39 <step>`. The app level 0 to 128 becomes one of four steps, `level // 32`,
  and 128 stays at step 3 (the division would give 4). The Gen 2 then sends the save packet `00 09`.
* Mic volume: `00 37 <step>`, eight steps, `level // 16`, 128 stays at 7.
* Mic mute LED brightness: `00 ae <0..3>`.
* Inactive time: `00 a3 <minutes>`.
* Volume limiter: `00 3a <0 or 1>`.
* Bluetooth when powered on: `00 b2 <0 or 1>`, then the save packet `06 09`.
* Bluetooth call volume: `00 b3 <0..2>`.
* Equalizer: `00 33`, ten bands as `20 + gain` (gain -10 to 10), then a `00`.
* Status: the query `00 b0`. In the reply, byte 2 is the battery percentage (the Gen 2 and newer
  firmware; the original 1038:2202 sends a step 0 to 4), byte 3 the connection (0 offline, 1 or 2
  charging), bytes 4 and 5 the game and chat volume.

## The "capture"

Sidetone at ten levels and mic volume at eleven (0 to 128), the mic LED at all four levels,
inactive time at six values, the volume limiter and Bluetooth when powered on, each on and off,
Bluetooth call volume 0, 1 and 2, and five equalizer settings such as
`equalizer 3 5 4 1 -1 -2 -1 -1 -1 -1`. Meanwhile the app asks for the status once a second. Markers
note the battery percentage and, now and then, the game and chat volume it showed.

## What usb-rea recovered

| Command | Result |
|---|---|
| `sidetone` | `00 39`, the step as `level // 32` with 128 sent as captured (3), then the save packet `00 09` |
| `mic volume` | `00 37`, the step as `level // 16` with 128 sent as captured (7) |
| `mic led`, `inactive time`, `bluetooth call` | the value as a plain byte |
| `volume limiter` | `00 3a` and 0 or 1, two samples so 60 % confidence |
| `auto bluetooth` | `00 b2` and 0 or 1, then the save packet `06 09`, two samples so 60 % confidence |
| `equalizer` | ten arguments, each band a whole byte `20 + gain` |
| status | a background poll, reply byte 2 named `battery`, bytes 4 and 5 `game` and `chat`, byte 3 listed as an unnamed reading |

The generated driver sends exactly the bytes HeadsetControl builds for all 129 sidetone and mic
volume levels, for any equalizer setting in range, and for the other settings.

## What it fixed

* **Steps that divide by a power of two, capped at the top.** Four sidetone steps from 0 to 128
  are `level // 32`, except that 128 gives 4 and the device stops at 3. No straight line went
  through all the captured levels, so usb-rea kept `round(value * 0.028 - 0.1)`, which fits them
  but is off by one for 19 of the 129 levels. Mic volume came out as `round(value * 0.06)`, off by
  one for 40. A division by a power of two is now tried with the values at the top step allowed to
  stop there; those are sent as captured, and the report says where the device stops.
* **Equalizer bands read as bits.** A band whose captured gains were -2 to 4 is `0x12` to `0x18`.
  Only the low four bits changed, so usb-rea read the byte as `0x10 | (gain + 4)`, which is wrong
  for any gain below -4. When the whole byte fits with whole numbers, a bitfield with an offset
  of its own is no longer kept.
* **Named readings hidden in one row.** The status reply has four readings side by side. The
  report showed them as one `u8 readings` row even after the battery, game and chat volume were
  named, so the table did not say which byte was which. Named readings now keep their own row.

## Limits

* The cap is only known for the values captured. The driver sends 7 for mic volume 128 because
  128 was captured; a value above it (which the app never sends) would not be capped.
* The connection byte was 1, 2 or 3 in this capture with no marker for it, so it stays an unnamed
  reading. An on/off `seen` marker would not name it either: charging is two values (1 and 2),
  not one bit.
* Half-step equalizer gains (HeadsetControl allows steps of 0.5) were left out: the reference
  drops the fraction when it adds the gain to 20, so 3.5 and 3 send the same byte.
