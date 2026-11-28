"""A simulated fan controller that speaks the synthetic fan's real protocol, for `usb-rea demo --try`.

It follows the rules in synth.py (not what usb-rea inferred), so plugging a generated driver into it is an
independent check: every packet must carry the right CRC, the session token from this session's hello reply
and a mode the device knows, or the device rejects it.
"""
import random

from .checksums import compute
from .synth import FAN_MODE_NAMES, fan_handshake, fan_reply, fan_status


class SimFan:
    """Stands in for a pyusb device: write() takes a command, read() returns the reply to the last one."""

    def __init__(self, seed=None, status=0x01):
        self.token = random.Random(seed).randbytes(4)
        self.status = status
        self.ready = False
        self.rpm, self.target, self.temp, self.mode, self.color = 900, 900, 35, 0x00, (0, 0, 0)
        self.log = []      # (direction, bytes)
        self.reply = b""

    # what Device() touches while it opens the device
    def __iter__(self):
        return iter(())

    def is_kernel_driver_active(self, intf):
        return False

    def _reject(self, data, why):
        self.reply = b""
        raise IOError(f"device rejected {data.hex(' ')}: {why}")

    def write(self, ep, data):
        data = bytes(data)
        self.log.append(("out", data))
        if len(data) < 8 or data[0] != 0x5A:
            self._reject(data, "not a command frame")
        body, crc = data[:-2], int.from_bytes(data[-2:], "little")
        if compute("crc16_modbus", body) != crc:
            self._reject(data, "bad CRC16")
        cmd = data[2]
        steps = dict(fan_handshake(self.token, self.status))
        if cmd in (0x01, 0x02, 0x03, 0x04):
            if cmd == 0x02 and data[3:7] != self.token:
                self._reject(data, "wrong session token")
            if data not in steps:
                self._reject(data, "unknown handshake step")
            self.reply = steps[data]
            self.ready = self.ready or cmd == 0x03
            return len(data)
        if cmd == 0x40:
            self._tick()
            self.reply = fan_status(self.rpm, self.temp, self.mode)
            return len(data)
        if not self.ready:
            self._reject(data, "no session open (hello, auth, start)")
        if cmd == 0x10:
            self.target = int.from_bytes(data[3:5], "big")
            if not 300 <= self.target <= 5000:
                self._reject(data, f"rpm {self.target} out of range")
            self.reply = fan_reply(data, [self.target])
        elif cmd == 0x30:
            if data[3] not in FAN_MODE_NAMES:
                self._reject(data, f"unknown mode byte 0x{data[3]:02x}")
            self.mode = data[3]
            self.reply = fan_reply(data, [0])
        elif cmd == 0x20:
            if self.mode != 0x47:
                self._reject(data, "color only works in turbo mode")
            self.color = tuple(data[3:6])
            self.reply = fan_reply(data, [0])
        else:
            self._reject(data, f"unknown command 0x{cmd:02x}")
        return len(data)

    def read(self, ep, n, timeout=1000):
        if not self.reply:
            raise IOError("no reply pending (timeout)")
        r, self.reply = self.reply, b""
        self.log.append(("in", r))
        return r

    def _tick(self):
        """The fan spins up or down toward its target between polls."""
        self.rpm += max(-900, min(900, self.target - self.rpm))
        self.temp = 34 + self.rpm // 1000

    def state(self):
        return (f"fan {self.rpm} rpm (target {self.target}), mode {FAN_MODE_NAMES[self.mode]}, "
                f"color #{bytes(self.color).hex()}, temp {self.temp} C")
