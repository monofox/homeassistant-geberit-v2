"""Sensors for every readable AquaClean data point."""

from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .protocol.dp_defs import dp_display_name
from .protocol.dpvalue import DataPointType


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entities = [
        GeberitSensor(coordinator, d, inst)
        for d in coordinator.defs.values()
        if not d.is_internal and d.readable
        for inst in range(max(1, d.instances))
    ]
    async_add_entities(entities)


class GeberitSensor(CoordinatorEntity, SensorEntity):
    """One data point instance."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, definition, instance: int) -> None:
        super().__init__(coordinator)
        self.d = definition
        self.inst = instance
        addr = coordinator.address
        self._attr_unique_id = f"{addr}_{self.d.dpid}_{instance}"

        name = dp_display_name(self.d.dpid)
        if self.d.instances > 1:
            inst_name = (
                self.d.instance_names[instance]
                if instance < len(self.d.instance_names)
                else f"Instance {instance}"
            )
            name = f"{name} {inst_name}"
        self._attr_name = name

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, addr)},
            name=f"AquaClean {addr}",
            manufacturer="Geberit",
            model=coordinator.model or "AquaClean",
        )
        self._attr_extra_state_attributes = {
            "dpid": self.d.dpid,
            "dp_version": self.d.version,
            "behavior": self.d.behavior_name,
            "description": self.d.description or None,
        }
        if self.d.instances > 1:
            self._attr_extra_state_attributes["instance"] = instance

        t = self.d.type
        if t == DataPointType.Enum:
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = list(self.d.value_texts) or None
        elif t == DataPointType.Percent:
            self._attr_native_unit_of_measurement = "%"
        elif t == DataPointType.Permill:
            self._attr_native_unit_of_measurement = "‰"
        elif t == DataPointType.MilliSeconds:
            self._attr_native_unit_of_measurement = "ms"
        elif t == DataPointType.Seconds:
            self._attr_native_unit_of_measurement = "s"
        elif t == DataPointType.Minutes:
            self._attr_native_unit_of_measurement = "min"
        elif t == DataPointType.Hours:
            self._attr_native_unit_of_measurement = "h"
        elif t in (DataPointType.TimeStampUtc, DataPointType.TimeStampLocal):
            self._attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def available(self) -> bool:
        return self.coordinator.connected and super().available

    @property
    def native_value(self):
        data = self.coordinator.data or {}
        v = data.get((self.d.dpid, self.inst))
        if v is None:
            return None
        t = self.d.type
        if t in (DataPointType.Enum, DataPointType.OffOn, DataPointType.OffOnAuto):
            if isinstance(v, int) and v < len(self.d.value_texts):
                return self.d.value_texts[v]
            return str(v)
        if t in (DataPointType.TimeStampUtc, DataPointType.TimeStampLocal) \
                and isinstance(v, int):
            return datetime.fromtimestamp(v, tz=timezone.utc)
        if isinstance(v, bytes):
            return v.hex()
        return v
