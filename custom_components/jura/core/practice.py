"""A pretend coffee machine, to try the coffee bar without the real one.

It answers the same Bluetooth reads and writes as an ENA 8 and keeps the same
rules: one product at a time, and a second start command cancels the first.
"""

import time

from . import encryption
from .client import UUIDs

ADDRESS = "00:00:00:00:00:00"
KEY = 0x2A
# key, version, article number 15240 (ENA 8, machine file EF555)
ADVERTISEMENT = bytes([KEY, 5, 8, 3]) + (15240).to_bytes(2, "little")

READY, ENJOY, WATER = 13, 31, 1


class PracticeMachine:
    """Stands in for the BleakClient of a connected machine."""

    def __init__(self, speed: float = 1.0):
        self.speed = speed
        self.is_connected = True
        self.on = True
        self.tank = True
        self.signals = True  # False: a machine that doesn't tell when it is done
        self.commands: list[bytes] = []
        self.cancelled = 0
        self.counts = {0: 1204, 1: 41, 2: 512, 3: 307, 4: 160, 7: 58, 8: 4, 13: 90}
        self.product = None
        self.begin = self.end = 0.0

    async def connect(self):
        if not self.on:
            raise ConnectionError("switched off")
        self.is_connected = True
        return self

    def switched(self, on: bool):
        self.on = on
        if not on:
            self.is_connected = False
            self.product = None

    @property
    def pouring(self) -> bool:
        return self.product is not None and time.monotonic() < self.end

    def _finish(self):
        if self.product is not None and time.monotonic() >= self.end:
            for code in (0, self.product):
                self.counts[code] = self.counts.get(code, 0) + 1
            self.product = None

    def press(self, code: int, length: float = 0):
        """Somebody uses the buttons on the machine."""
        self.product, self.begin = code, time.monotonic()
        self.end = self.begin + length
        self._finish()

    async def write_gatt_char(self, uuid, data, response=False):
        if not self.is_connected:
            raise ConnectionError("not connected")
        if uuid != UUIDs.START_PRODUCT:
            return
        self._finish()
        data = encryption.encdec(data, KEY)
        self.commands.append(data)
        if self.pouring:
            self.cancelled += 1
            self.end = time.monotonic()
            self.product = None
            return
        coffee = 9 + data[4] * 5 * 0.25 if data[3] else data[4] * 5 * 0.15 + 3
        length = coffee + (data[6] and data[6] + 6) + data[11]
        self.press(data[1], length / self.speed)

    def _status(self) -> bytes:
        self._finish()
        on = set()
        if not self.tank:
            on.add(WATER)
        if self.signals:
            if not self.pouring:
                on.add(READY)
                if self.end and time.monotonic() - self.end < 2 / self.speed:
                    on.add(ENJOY)
        data = bytearray(20)
        data[0] = KEY
        for bit in on:
            data[1 + (bit >> 3)] |= 0x80 >> (bit & 7)
        return bytes(data)

    async def read_gatt_char(self, uuid):
        if not self.is_connected:
            raise ConnectionError("not connected")
        if uuid == UUIDs.MACHINE_STATUS:
            data = self._status()
        elif uuid == UUIDs.PRODUCT_PROGRESS:
            self._finish()
            state = 0x3E if not self.pouring else 0x00
            data = bytes([KEY, state if self.signals else 0, 0, 0])
        elif uuid == UUIDs.STATS_COMMAND:
            return bytes([0xA2, 0x00, 0xA2, 0xA2])
        elif uuid == UUIDs.STATS_DATA:
            self._finish()
            data = b"".join(
                self.counts.get(i, 0xFFFF).to_bytes(3, "big") for i in range(64)
            )
        else:
            raise ValueError(uuid)
        return encryption.encdec(data, KEY)

    async def disconnect(self):
        self.is_connected = False
