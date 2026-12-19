"""Shared base for AquaClean entities."""

from __future__ import annotations

from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


def device_info(coordinator) -> DeviceInfo:
    addr = coordinator.address
    return DeviceInfo(
        identifiers={(DOMAIN, addr)},
        name=f"AquaClean {addr}",
        manufacturer="Geberit",
        model=coordinator.model or "AquaClean",
    )


class GeberitEntity(CoordinatorEntity):
    """Coordinator entity bound to the AquaClean device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, key: str, name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_name = name
        self._attr_device_info = device_info(coordinator)

    # availability follows coordinator.last_update_success, not the link
    # state — the radio is deliberately released when idle
