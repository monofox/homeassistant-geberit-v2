"""HDLC-style flow control (Geberit.ComLib.Bluetooth HdlcFlowControl).

Control byte layout:
  I-frame: (N(R)<<5) | (N(S)<<1) | 0
  S-frame: (N(R)<<5) | (type<<2) | 1     type: 0=RR 1=RNR 2=REJ 3=SREJ
  U-frame: (type<<3)&0xE0 | (type<<2)&0x0C | 3   types: 7=RSET 12=UA

Sequence numbers are mod 8 (SequenceNumberCount), transmit window 4,
ack timeout 1 s, max 2 retransmits — mirroring HdlcConfiguration defaults.
"""

import asyncio
import logging
from collections import deque
from typing import Awaitable, Callable, Optional

log = logging.getLogger(__name__)

U_RSET = 7
U_UA = 12

S_RR = 0
S_RNR = 1
S_REJ = 2
S_SREJ = 3

SEQ_MOD = 8
ACK_TIMEOUT = 1.0
MAX_RETRIES = 2  # extra sends after the first one


def encode_uframe(ftype: int) -> bytes:
    return bytes([((ftype << 3) & 0xE0) | ((ftype << 2) & 0x0C) | 0x03])


def decode_uframe_type(b0: int) -> int:
    return ((b0 & 0xE0) >> 3) | ((b0 & 0x0C) >> 2)


def encode_sframe(nr: int, ftype: int = S_RR) -> bytes:
    return bytes([((nr << 5) & 0xE0) | ((ftype << 2) & 0x0C) | 0x01])


def encode_iframe(nr: int, ns: int, payload: bytes) -> bytes:
    return bytes([((nr << 5) & 0xE0) | ((ns << 1) & 0x0E)]) + payload


def is_iframe(b0: int) -> bool:
    return (b0 & 0x01) == 0


def is_sframe(b0: int) -> bool:
    return (b0 & 0x03) == 0x01


def iframe_ns(b0: int) -> int:
    return (b0 >> 1) & 0x07


def frame_nr(b0: int) -> int:
    return (b0 >> 5) & 0x07


def sframe_type(b0: int) -> int:
    return (b0 >> 2) & 0x03


class Hdlc:
    """Async port of HdlcFlowControl. Lower layer delivers/accepts whole
    frames (each element = one COBS frame payload: ctrl + data)."""

    def __init__(self, send: Callable[[bytes], Awaitable[None]]):
        self._send = send
        self.on_data: Optional[Callable[[bytes], None]] = None
        self.on_connection_error: Optional[Callable[[], None]] = None

        self._ns = 0  # our send sequence counter
        self._nr = 0  # next sequence number we expect to receive
        self._last_rx_nr = 0  # last N(R) seen from the peer
        self._unacked: deque = deque()  # sent I-frames awaiting ack (ns, data)
        self._unacked_event = asyncio.Event()
        self._unacked_event.set()
        self._any_u = asyncio.Event()
        self._u_count = 0  # monotonic count of received U-frames
        self._send_lock = asyncio.Lock()
        self._rr_pending: Optional[int] = None  # N(R) of an RR we still owe
        self.remote_receive_not_ready = False

    # -- session setup ----------------------------------------------------

    def reset_counters(self):
        self._ns = 0
        self._nr = 0
        self._last_rx_nr = 0
        self._unacked.clear()
        self._unacked_event.set()
        self.remote_receive_not_ready = False

    async def reset(self, retries: int = 3, timeout: float = 0.5):
        """Send U-RSET, wait for any U-frame (the peer answers UA)."""
        self.reset_counters()
        base = self._u_count
        self._any_u.clear()
        for _ in range(retries):
            if self._u_count > base:
                return
            await self._send(encode_uframe(U_RSET))
            try:
                await asyncio.wait_for(self._any_u.wait(), timeout)
                return
            except asyncio.TimeoutError:
                continue
        log.warning("HDLC reset: no U-frame answer received")

    # -- transmit ----------------------------------------------------------

    async def _flush_rr(self):
        if self._rr_pending is not None:
            nr, self._rr_pending = self._rr_pending, None
            await self._send(encode_sframe(nr, S_RR))

    async def send(self, payload: bytes):
        """Queue payload as one I-frame, wait until acked (stop-and-wait)."""
        async with self._send_lock:
            await self._flush_rr()  # acks always precede the next I-frame
            ns = self._ns
            self._ns = (self._ns + 1) % SEQ_MOD
            self._unacked.append((ns, payload))
            self._process_nr(self._last_rx_nr)  # drain acks that arrived early
            for attempt in range(1 + MAX_RETRIES):
                frame = encode_iframe(self._nr, ns, payload)
                log.debug("<-- I-frame N(R):%d N(S):%d len:%d", self._nr, ns, len(payload))
                self._unacked_event.clear()
                await self._send(frame)
                try:
                    await asyncio.wait_for(self._unacked_event.wait(), ACK_TIMEOUT)
                    return
                except asyncio.TimeoutError:
                    if self.remote_receive_not_ready:
                        log.warning("Remote not ready, resending I-frame")
                    else:
                        log.warning("Ack timeout (try %d) -> resend", attempt + 1)
            # give up like the C# implementation: terminate the session
            self._unacked.clear()
            self._unacked_event.set()
            self.reset_counters()
            if self.on_connection_error:
                self.on_connection_error()
            raise ConnectionError("HDLC acknowledge timeout -> session terminated")

    async def _send_rr(self):
        await self._flush_rr()

    # -- receive -----------------------------------------------------------

    def feed(self, frame: bytes):
        b0 = frame[0]
        if is_iframe(b0):
            self._process_nr(frame_nr(b0))
            self._on_iframe(frame)
        elif is_sframe(b0):
            self._on_sframe(frame)
        else:
            self._on_uframe(frame)

    def _process_nr(self, nr: int):
        """Release acked frames: drop all queued frames until head.ns == nr."""
        self._last_rx_nr = nr
        while self._unacked and self._unacked[0][0] != nr:
            self._unacked.popleft()
        if not self._unacked:
            self._unacked_event.set()

    def _on_iframe(self, frame: bytes):
        ns = iframe_ns(frame[0])
        if ns != self._nr:
            log.warning("I-frame with invalid N(S)=%d ignored (expected %d)", ns, self._nr)
            return
        self._nr = (self._nr + 1) % SEQ_MOD
        payload = frame[1:]
        # queue an RR ack: flushed before the next I-frame, or scheduled now
        self._rr_pending = self._nr
        asyncio.ensure_future(self._send_rr())
        if self.on_data:
            self.on_data(payload)

    def _on_sframe(self, frame: bytes):
        t = sframe_type(frame[0])
        if t == S_RNR:
            self.remote_receive_not_ready = True
        elif t == S_RR:
            self.remote_receive_not_ready = False
        log.debug("--> S-frame N(R):%d type:%d", frame_nr(frame[0]), t)
        self._process_nr(frame_nr(frame[0]))

    def _on_uframe(self, frame: bytes):
        t = decode_uframe_type(frame[0])
        log.debug("--> U-frame type:%d", t)
        if t == U_RSET:
            # peer asks to reset: clear counters and acknowledge with UA
            self.reset_counters()
            asyncio.ensure_future(self._send(encode_uframe(U_UA)))
        self._u_count += 1
        self._any_u.set()
