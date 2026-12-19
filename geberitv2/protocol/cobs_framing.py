"""COBS + CRC-16/Kermit stream framing (Geberit.ComLib.Bluetooth CobsFraming).

Wire format:  00 | COBS(payload + crc16le) | 00

The encoded stream is chunked to `max_chunk`-sized writes on transmit. On
receive, bytes are accumulated across notifications until a 0x00 delimiter;
each delimited block is COBS-decoded and CRC-verified. Multiple frames may
share one block of input and one frame may span several inputs — both are
normal, mirroring the C# implementation.
"""

import logging
from typing import Awaitable, Callable, Optional

from cobs.cobs import DecodeError, decode, encode

log = logging.getLogger(__name__)

CRC_LEN = 2


def crc16_kermit(data: bytes) -> int:
    """CRC-16/KERMIT: poly 0x1021 (reflected 0x8408), init 0, xorout 0."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc & 0xFFFF


class CobsFraming:
    """One COBS+CRC layer. Used twice: outer (over GATT) and inner (over
    the Security layer)."""

    def __init__(
        self,
        send: Callable[[bytes], Awaitable[None]],
        on_frame: Optional[Callable[[bytes], None]] = None,
        max_chunk: int = 250,
        rx_buf_size: int = 1024,
    ):
        self._send = send
        self.on_frame = on_frame
        self.max_chunk = max_chunk
        self._rx = bytearray()
        self._rx_buf_size = rx_buf_size

    def reset(self):
        self._rx.clear()

    async def send_frame(self, payload: bytes):
        """Encode one frame and write it, chunked to max_chunk bytes."""
        raw = payload + crc16_kermit(payload).to_bytes(CRC_LEN, "little")
        enc = b"\x00" + encode(raw) + b"\x00"
        for i in range(0, len(enc), self.max_chunk):
            await self._send(enc[i : i + self.max_chunk])

    def feed(self, data: bytes):
        """Consume raw bytes from the lower layer; emits decoded payloads
        via on_frame."""
        for b in data:
            if b == 0:
                if self._rx:
                    self._dispatch(bytes(self._rx))
                    self._rx.clear()
            else:
                if len(self._rx) < self._rx_buf_size:
                    self._rx.append(b)
                else:
                    log.warning("RX buffer overrun, dropping frame")
                    self._rx.clear()

    def _dispatch(self, enc: bytes):
        try:
            raw = decode(enc)
        except DecodeError as e:
            log.warning("Invalid COBS frame received: %s", e)
            return
        if len(raw) <= CRC_LEN:
            log.warning("Received frame is too short")
            return
        payload, crc = raw[:-CRC_LEN], int.from_bytes(raw[-CRC_LEN:], "little")
        if crc16_kermit(payload) != crc:
            log.warning("Received frame with invalid CRC")
            return
        if self.on_frame:
            self.on_frame(payload)
