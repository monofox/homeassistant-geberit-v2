import asyncio
import logging

from bleak import BleakError

from . import Client
from ..protocol.cobs_framing import CobsFraming
from ..protocol.commands import CommandChannel, DP_PAIRING_SECRET, DP_RTC_TIME
from ..protocol.hdlc import Hdlc
from ..protocol.security import Security

log = logging.getLogger(__name__)

WRITE_UUID = "559eb001-2390-11e8-b467-0ed5f89f718b"
NOTIFY_UUID = "559eb002-2390-11e8-b467-0ed5f89f718b"
NODE_INFO_UUID = "559eb110-2390-11e8-b467-0ed5f89f718b"

GATT_CHUNK = 20    # max bytes per ATT write (ca for non-245 series)
SEC_CHUNK = 63     # inner COBS chunk -> one 0x20 I-frame payload (64 - type)


class GeberitAquaService:
    timeout: int = 30
    device: str = None
    adapter: str = "hci0"
    bt: Client = None

    def __init__(self, device: str, timeout: int = 30, adapter: str = "hci0",
                 reads=None, writes=None, notifies=None, inventory: bool = False,
                 notify_all: bool = False, listen: bool = False):
        self.timeout = timeout
        self.device = device
        self.adapter = adapter
        self.reads = reads or []
        self.writes = writes or []
        self.notifies = notifies or []
        self.inventory = inventory
        self.notify_all = notify_all
        self.listen = listen
        self._tx_lock = asyncio.Lock()

    async def _gatt_send(self, data: bytes):
        """Serialized ATT writes — keeps each COBS frame contiguous in the
        byte stream (mirrors CobsFraming's frame queue)."""
        async with self._tx_lock:
            await self.bt.dev.write_gatt_char(self.bt.write_char, data, response=False)

    def _on_notify(self, data: bytes):
        self.outer.feed(data)

    def _on_unsolicited(self, frame: dict):
        name = frame["id"].name
        if frame["id"].name == "NotifyData":
            d = self.cmds.defs.get(frame["dpid"])
            log.info("notify %s%s = %s",
                     d.name if d else f"DP_{frame['dpid']}",
                     f"[{frame['instance']}]" if frame["instance"] is not None else "",
                     self.cmds.describe_value(frame))
        elif frame["id"].name == "DeviceStatusData":
            log.info("device status: %s", frame["payload"].hex())
        else:
            log.info("Unsolicited frame %s payload=%s", name, frame["payload"].hex())

    async def _read_node_info(self):
        try:
            char = self.bt.find_char(NODE_INFO_UUID, ["read"])
            data = await self.bt.dev.read_gatt_char(char)
            log.info("Node info (%dB): %s", len(data), data.hex())
        except Exception as e:
            log.info("Node info char not available: %s", e)

    async def start(self):
        loop = asyncio.get_event_loop()
        loop.set_exception_handler(self.excp_handler)
        try:
            self.bt = Client(self.adapter)
            try:
                await self.bt.connect(self.device, 'public', None, self.timeout)
            except TimeoutError:
                logging.error(f'Failed connecting to device {self.device}')
                return
            await self.bt.setup_chars(WRITE_UUID, NOTIFY_UUID, 'rw', False)
            await self._read_node_info()

            # protocol stack: GATT -> outer COBS -> HDLC -> Security -> inner COBS -> commands
            self.outer = CobsFraming(self._gatt_send, max_chunk=GATT_CHUNK)
            self.hdlc = Hdlc(self.outer.send_frame)
            self.sec = Security(self.hdlc.send)
            self.inner = CobsFraming(self.sec.send, max_chunk=SEC_CHUNK)
            self.cmds = CommandChannel(self.inner)

            self.outer.on_frame = self.hdlc.feed
            self.hdlc.on_data = self.sec.feed
            self.sec.on_data = self.inner.feed
            self.cmds.on_unsolicited = self._on_unsolicited

            self.bt.set_receiver(self._on_notify)

            logging.info('Running main loop!')
            await self.hdlc.reset()          # U-RSET / UA
            await self.sec.initialize()      # version, params, ECDH+HKDF key exchange
            await self.cmds.unlock()         # 0x40 -> 0x41, enables protected DPs
            logging.info('Session established and unlocked')

            # inventory: needed to resolve names/types and notifiable DPs
            if self.inventory or self.notify_all:
                defs = await self.cmds.inventory()
                logging.info("inventory: %d data points", len(defs))
                if self.inventory:
                    for d in defs:
                        logging.info("  DP %4d %-45s %-12s %s%s [%d..%d] inst=%d %s",
                                     d.dpid, d.name, d.type_name, d.behavior_name,
                                     " internal" if d.is_internal else "",
                                     d.minimum, d.maximum, d.instances,
                                     d.description[:60])

            # enable notifications
            notify_list = list(self.notifies)
            if self.notify_all:
                notify_list += [(d.dpid, None) for d in self.cmds.defs.values()
                                if d.notifiable]
            for dpid, inst in notify_list:
                try:
                    await self.cmds.notify_enable(dpid, inst)
                    logging.info("notify enabled on DP %d%s", dpid,
                                 f"[{inst}]" if inst is not None else "")
                except Exception as e:
                    logging.warning("notify_enable DP %d failed: %s", dpid, e)

            # default demo reads when no explicit commands were requested
            reads = self.reads or [DP_RTC_TIME, DP_PAIRING_SECRET]
            for dpid in reads:
                try:
                    f = await self.cmds.read(dpid)
                    logging.info("DP %d (%sinst): %s", dpid,
                                 f"{f['instance']} " if f["instance"] is not None else "",
                                 self.cmds.describe_value(f))
                except Exception as e:
                    logging.warning("read DP %d failed: %s", dpid, e)
            for dpid, data in self.writes:
                try:
                    f = await self.cmds.write(dpid, data)
                    logging.info("write DP %d -> %s", dpid, f["id"].name)
                except Exception as e:
                    logging.warning("write DP %d failed: %s", dpid, e)

            main_tasks = {
                asyncio.create_task(self.bt.send_loop()),
                asyncio.create_task(self.bt.check_loop()),
            }
            if not self.listen:
                logging.info('Commands done, disconnecting (pass --listen to stay up)')
                for t in main_tasks:
                    t.cancel()
                return
            done, pending = await asyncio.wait(main_tasks, return_when=asyncio.FIRST_COMPLETED)
            logging.debug(f'Completed Tasks: {[(t._coro, t.result()) for t in done]}')
            logging.debug(f'Pending Tasks: {[t._coro for t in pending]}')

        except BleakError as e:
            logging.error('Bluetooth connection failed')
            logging.exception(e)
        except Exception as e:
            logging.exception(e)
        finally:
            logging.warning('Shutdown initiated')
            if hasattr(self, 'bt'):
                await self.bt.disconnect()
            logging.info('Shutdown complete.')

    def excp_handler(self, loop: asyncio.AbstractEventLoop, context):
        logging.debug(f'Asyncio execption handler called {context["exception"]}')
        logging.exception(context["exception"])

        if hasattr(self, 'uart'):
            self.uart.stop_loop()
        if hasattr(self, 'bt'):
            self.bt.stop_loop()
