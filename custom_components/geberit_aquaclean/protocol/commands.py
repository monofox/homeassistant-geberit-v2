"""CommandId request/response channel on top of the inner COBS framing
(equivalent of ComLib's FrameHandler / ConfigurationManager)."""

import asyncio
import logging
from typing import Callable, Dict, List, Optional

from .cobs_framing import CobsFraming
from .dpvalue import (
    DataPointDefinition,
    format_value,
    parse_inventory_entry,
)
from .frames import CommandId, decode_frame, encode_frame

log = logging.getLogger(__name__)

DP_PAIRING_SECRET = 12
DP_ACCESS_CODE = 13
DP_RTC_TIME = 15
DP_NAME = 16


class CommandError(Exception):
    def __init__(self, frame: dict):
        super().__init__(f"{frame['id'].name} status={frame.get('status')}")
        self.frame = frame


class CommandChannel:
    def __init__(self, inner: CobsFraming):
        self._inner = inner
        inner.on_frame = self._enqueue
        self._q: asyncio.Queue = asyncio.Queue()
        self._waiters: Dict[int, List[asyncio.Future]] = {}
        self._collectors: Dict[int, asyncio.Queue] = {}
        self.on_unsolicited: Optional[Callable[[dict], None]] = None
        self.defs: Dict[int, DataPointDefinition] = {}  # dpid -> definition
        self._task = asyncio.get_running_loop().create_task(self._dispatch())

    def _enqueue(self, data: bytes):
        self._q.put_nowait(data)

    async def _dispatch(self):
        while True:
            data = await self._q.get()
            try:
                frame = decode_frame(data)
            except Exception as e:
                log.warning("Failed to decode frame %s: %s", data.hex(), e)
                continue
            ws = self._waiters.get(frame["id"])
            if ws:
                fut = ws.pop(0)
                if not fut.done():
                    fut.set_result(frame)
            elif frame["id"] in self._collectors:
                self._collectors[frame["id"]].put_nowait(frame)
            elif self.on_unsolicited:
                self.on_unsolicited(frame)
            else:
                log.debug("Unsolicited frame %s", frame)

    async def request(self, data: bytes, expected_ids, timeout: float = 5.0) -> dict:
        """Send one frame, await the first frame with a matching CommandId."""
        if isinstance(expected_ids, int):
            expected_ids = [expected_ids]
        fut = asyncio.get_running_loop().create_future()
        for i in expected_ids:
            self._waiters.setdefault(i, []).append(fut)
        try:
            await self._inner.send_frame(data)
            return await asyncio.wait_for(fut, timeout)
        finally:
            for i in expected_ids:
                if i in self._waiters and fut in self._waiters[i]:
                    self._waiters[i].remove(fut)

    def collect(self, cmd_id: int) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._collectors[cmd_id] = q
        return q

    def uncollect(self, cmd_id: int):
        self._collectors.pop(cmd_id, None)

    # -- high level commands -------------------------------------------------

    async def unlock(self, timeout: float = 5.0):
        """Unlock() — session gate enabling 'Protected' data points. No
        credential is carried; required before reading e.g. DP_PAIRING_SECRET."""
        f = await self.request(
            encode_frame(CommandId.Unlock), [CommandId.UnlockAck, CommandId.UnlockError], timeout
        )
        if f["id"] == CommandId.UnlockError:
            raise CommandError(f)
        return f

    async def capabilities(self, timeout: float = 5.0) -> dict:
        return await self.request(encode_frame(CommandId.CapabilitiesCmd), CommandId.CapabilitiesAck, timeout)

    async def read(self, dpid: int, instance: int = None, timeout: float = 5.0) -> dict:
        f = await self.request(
            encode_frame(CommandId.ReadCmd, dpid=dpid, instance=instance),
            [CommandId.ReadAns, CommandId.ReadError],
            timeout,
        )
        if f["id"] == CommandId.ReadError:
            raise CommandError(f)
        return f

    async def write(self, dpid: int, data: bytes, instance: int = None, timeout: float = 5.0) -> dict:
        f = await self.request(
            encode_frame(CommandId.WriteCmd, payload=data, dpid=dpid, instance=instance),
            [CommandId.WriteAck, CommandId.WriteError],
            timeout,
        )
        if f["id"] == CommandId.WriteError:
            raise CommandError(f)
        return f

    async def notify_enable(self, dpid: int, instance: int = None, timeout: float = 5.0) -> dict:
        f = await self.request(
            encode_frame(CommandId.NotifyEnable, dpid=dpid, instance=instance),
            [CommandId.NotifyAck, CommandId.NotifyError],
            timeout,
        )
        if f["id"] == CommandId.NotifyError:
            raise CommandError(f)
        return f

    async def inventory(self, timeout: float = 10.0) -> List[DataPointDefinition]:
        """Inventory -> InventoryCount + N InventoryData (AddressFrames).
        Fills self.defs and returns the parsed definitions."""
        q = self.collect(CommandId.InventoryData)
        try:
            f = await self.request(encode_frame(CommandId.Inventory), CommandId.InventoryCount, timeout)
            count = int.from_bytes(f["payload"][:2], "little")
            log.info("DataPointInventory has %d entries", count)
            items: List[DataPointDefinition] = []
            for _ in range(count):
                f = await asyncio.wait_for(q.get(), timeout)
                d = parse_inventory_entry(f["dpid"], f["instance"], f["payload"])
                if d:
                    self.defs[d.dpid] = d
                    items.append(d)
            return items
        finally:
            self.uncollect(CommandId.InventoryData)

    def describe_value(self, frame: dict) -> str:
        """Decode a ReadAns/NotifyData-style frame payload to a string."""
        d = self.defs.get(frame["dpid"]) if frame["dpid"] is not None else None
        return format_value(d, frame["payload"])
