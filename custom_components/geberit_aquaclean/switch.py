"""Switch entities for writable Off/On data points (oscillation)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory

from .const import SWITCH_CONTROLS
from .entity import GeberitEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entities = [
        GeberitDpSwitch(coordinator, key, set_dpid, status_dpid, name)
        for key, (set_dpid, status_dpid, name) in SWITCH_CONTROLS.items()
        if set_dpid in coordinator.defs and status_dpid in coordinator.defs
    ]
    entities.append(GeberitHoldConnectionSwitch(coordinator))
    async_add_entities(entities)


class GeberitDpSwitch(GeberitEntity, SwitchEntity):
    """Off/On control: write to the set DP, show state from the status DP."""

    def __init__(self, coordinator, key, set_dpid, status_dpid, name) -> None:
        super().__init__(coordinator, key, name)
        self._set_dpid = set_dpid
        self._status_dpid = status_dpid

    @property
    def is_on(self) -> bool | None:
        v = (self.coordinator.data or {}).get((self._status_dpid, 0))
        return None if v is None else v == 1

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_write_dp(self._set_dpid, b"\x01")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write_dp(self._set_dpid, b"\x00")


class GeberitHoldConnectionSwitch(GeberitEntity, SwitchEntity):
    """Keep the BLE link up permanently instead of releasing it when idle.

    Off (default): the link drops after a short idle timeout so the
    official remote control can connect.  On: previous always-connected
    behaviour, e.g. for debugging or heavy use periods.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:bluetooth-connect"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "ble_hold_connection",
                         "Hold BLE connection")

    @property
    def is_on(self) -> bool:
        return self.coordinator.hold_connection

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.coordinator.hold_connection = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.coordinator.hold_connection = False
        self.async_write_ha_state()
