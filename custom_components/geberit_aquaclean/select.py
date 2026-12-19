"""Select entities for writable enum data points (levels, positions)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import ServiceValidationError

from .const import SELECT_CONTROLS
from .entity import GeberitEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        GeberitDpSelect(coordinator, key, set_dpid, status_dpid, name)
        for key, (set_dpid, status_dpid, name) in SELECT_CONTROLS.items()
        if set_dpid in coordinator.defs
        and status_dpid in coordinator.defs
        and coordinator.defs[status_dpid].value_texts
    )


class GeberitDpSelect(GeberitEntity, SelectEntity):
    """Enum control: write to the set DP, show state from the status DP."""

    def __init__(self, coordinator, key, set_dpid, status_dpid, name) -> None:
        super().__init__(coordinator, key, name)
        self._set_dpid = set_dpid
        self._status_dpid = status_dpid
        self._attr_options = list(coordinator.defs[status_dpid].value_texts)

    @property
    def current_option(self):
        v = (self.coordinator.data or {}).get((self._status_dpid, 0))
        if isinstance(v, int) and v < len(self._attr_options):
            return self._attr_options[v]
        return None

    async def async_select_option(self, option: str) -> None:
        try:
            idx = self._attr_options.index(option)
        except ValueError as err:
            raise ServiceValidationError(
                f"'{option}' is not a valid option"
            ) from err
        await self.coordinator.async_write_dp(self._set_dpid, bytes([idx]))
