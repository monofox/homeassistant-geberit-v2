"""Button entities for START_STOP_* command data points."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity

from .const import BUTTON_COMMANDS
from .entity import GeberitEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        GeberitDpButton(coordinator, key, dpid, value, name)
        for key, (dpid, value, name) in BUTTON_COMMANDS.items()
        if dpid in coordinator.defs
    )


class GeberitDpButton(GeberitEntity, ButtonEntity):
    """Momentary command: writes a single byte to a command DP."""

    def __init__(self, coordinator, key, dpid, value, name) -> None:
        super().__init__(coordinator, key, name)
        self._dpid = dpid
        self._payload = bytes([value])

    async def async_press(self) -> None:
        await self.coordinator.async_write_dp(self._dpid, self._payload)
