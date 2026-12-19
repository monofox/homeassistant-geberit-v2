"""BLE connection coordinator for Geberit AquaClean."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from bleak.backends.device import BLEDevice
from bleak_retry_connector import (
    BleakClientWithServiceCache,
    establish_connection,
)

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import (
    CONF_ADDRESS,
    DOMAIN,
    GATT_CHUNK,
    NOTIFY_UUID,
    SEC_CHUNK,
    WRITE_UUID,
)
from .protocol.cobs_framing import CobsFraming
from .protocol.commands import CommandChannel
from .protocol.dpvalue import DataPointDefinition, decode_value
from .protocol.frames import CommandId
from .protocol.hdlc import Hdlc
from .protocol.security import Security

_LOGGER = logging.getLogger(__name__)

# poll non-notifiable data points; notifiable ones arrive via NotifyData
UPDATE_INTERVAL = timedelta(seconds=60)

# the seat allows only one BLE link — release ours after this much inactivity
# so the official remote control can connect.  Pushes and writes re-arm the
# timer; scheduled polls do not (otherwise the link would never drop).
IDLE_DISCONNECT = timedelta(seconds=30)


class GeberitCoordinator(DataUpdateCoordinator[dict[tuple[int, int], Any]]):
    """Holds the BLE link and the current value of every data point."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.data[CONF_ADDRESS]}",
            update_interval=UPDATE_INTERVAL,
        )
        self.address: str = entry.data[CONF_ADDRESS]
        self.client: BleakClientWithServiceCache | None = None
        self.defs: dict[int, DataPointDefinition] = {}
        self.model: str | None = None
        self._stack_built = False
        self._lock = asyncio.Lock()
        self._hold = False
        self._unsub_idle = None

    # -- link management -----------------------------------------------------

    @callback
    def _disconnected(self, client) -> None:
        _LOGGER.warning("AquaClean %s disconnected", self.address)
        if self.client is client:
            self.client = None
        self._cancel_idle()

    @property
    def connected(self) -> bool:
        return self.client is not None and self.client.is_connected

    async def _connect(self) -> None:
        ble_device: BLEDevice | None = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            raise UpdateFailed(f"AquaClean {self.address} not in range")

        _LOGGER.debug("Connecting to %s", self.address)
        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            self.address,
            self._disconnected,
            max_attempts=2,
        )
        chars = {
            c.uuid.lower(): c
            for s in client.services
            for c in s.characteristics
        }
        write_char, notify_char = chars[WRITE_UUID], chars[NOTIFY_UUID]

        async def gatt_send(data: bytes) -> None:
            await client.write_gatt_char(write_char, data, response=False)

        self.outer = CobsFraming(gatt_send, max_chunk=GATT_CHUNK)
        self.hdlc = Hdlc(self.outer.send_frame)
        self.sec = Security(self.hdlc.send)
        self.inner = CobsFraming(self.sec.send, max_chunk=SEC_CHUNK)
        self.cmds = CommandChannel(self.inner)
        self.outer.on_frame = self.hdlc.feed
        self.hdlc.on_data = self.sec.feed
        self.sec.on_data = self.inner.feed
        self.cmds.on_unsolicited = self._on_unsolicited

        await client.start_notify(
            notify_char, lambda _c, d: self.outer.feed(bytes(d))
        )
        await self.hdlc.reset()
        await self.sec.initialize()
        await self.cmds.unlock()
        self.client = client
        _LOGGER.info(
            "AquaClean %s connected (protocol v%d)", self.address, self.sec.protocol_version
        )

        if not self._stack_built:
            await self._discover_datapoints()
            self._stack_built = True
        # NotifyEnable subscriptions live and die with the link
        await self._subscribe_dps()
        self._arm_idle()

    async def _discover_datapoints(self) -> None:
        """Inventory + model name; runs once, results are cached."""
        defs = await self.cmds.inventory()
        self.defs = {d.dpid: d for d in defs}
        _LOGGER.info("AquaClean inventory: %d data points", len(defs))
        for d in defs:
            if d.dpid == 16 and not self.model:  # DP_NAME
                try:
                    f = await self.cmds.read(d.dpid)
                    self.model = f["payload"].split(b"\x00")[0].decode("utf-8", "replace")
                except Exception:
                    pass

    async def _subscribe_dps(self) -> None:
        """NotifyEnable every status data point; runs on every connect."""
        for d in self.defs.values():
            if not d.notifiable:
                continue
            for inst in range(max(1, d.instances)):
                try:
                    # multi-instance DPs address instance 0..N-1 explicitly;
                    # single-instance DPs omit the instance field
                    await self.cmds.notify_enable(
                        d.dpid, inst if d.instances > 1 else None)
                except Exception as e:
                    _LOGGER.debug("notify_enable DP %d[%d] failed: %s", d.dpid, inst, e)

    # -- idle disconnect -------------------------------------------------------

    @property
    def hold_connection(self) -> bool:
        """True: keep the link permanently (blocks the official remote)."""
        return self._hold

    @hold_connection.setter
    def hold_connection(self, on: bool) -> None:
        self._hold = on
        if on:
            self._cancel_idle()
        else:
            self._arm_idle()

    def _arm_idle(self) -> None:
        """(Re)arm the idle disconnect timer."""
        if self._hold or not self.connected:
            return
        self._cancel_idle()
        self._unsub_idle = async_call_later(
            self.hass, IDLE_DISCONNECT, self._idle_disconnect)

    def _cancel_idle(self) -> None:
        if self._unsub_idle is not None:
            self._unsub_idle()
            self._unsub_idle = None

    async def _idle_disconnect(self, _now) -> None:
        self._unsub_idle = None
        async with self._lock:
            # a push/write may have re-armed the timer while we waited
            if self.client is not None and self._unsub_idle is None:
                _LOGGER.debug(
                    "idle timeout: disconnecting %s to free the radio",
                    self.address)
                await self.client.disconnect()

    # -- data ----------------------------------------------------------------

    @callback
    def _on_unsolicited(self, frame: dict) -> None:
        self._arm_idle()
        if frame["id"] == CommandId.NotifyData and frame["dpid"] is not None:
            d = self.defs.get(frame["dpid"])
            inst = frame["instance"] or 0
            data = dict(self.data or {})
            data[(frame["dpid"], inst)] = decode_value(d, frame["payload"])
            self.async_set_updated_data(data)
        elif frame["id"] == CommandId.DeviceStatusData:
            _LOGGER.debug("device status: %s", frame["payload"].hex())

    async def _async_update_data(self) -> dict[tuple[int, int], Any]:
        async with self._lock:
            if not self.connected:
                await self._connect()
            data = dict(self.data or {})
            # initial read for every known DP, plus poll of non-notifiable ones
            for d in self.defs.values():
                if not d.readable:
                    continue
                if d.notifiable and data.get((d.dpid, 0)) is not None:
                    continue
                for inst in range(max(1, d.instances)):
                    try:
                        f = await self.cmds.read(
                            d.dpid, inst if d.instances > 1 else None)
                        data[(d.dpid, inst)] = decode_value(d, f["payload"])
                    except Exception as e:
                        _LOGGER.debug("read DP %d[%d] failed: %s", d.dpid, inst, e)
            return data

    async def async_write_dp(
        self, dpid: int, data: bytes, instance: int | None = None
    ) -> None:
        """Serialize a DP write on the command channel."""
        async with self._lock:
            if not self.connected:
                await self._connect()
            try:
                await self.cmds.write(dpid, data, instance)
            except Exception as err:
                raise HomeAssistantError(
                    f"write DP {dpid} on {self.address} failed: {err}"
                ) from err
            self._arm_idle()

    async def async_shutdown(self) -> None:
        self._cancel_idle()
        if self.client and self.client.is_connected:
            await self.client.disconnect()
        self.client = None
