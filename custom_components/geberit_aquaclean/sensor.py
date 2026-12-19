"""Sensors for every readable AquaClean data point."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN, DP_USER_DETECTION_STATUS
from .protocol.dp_defs import dp_display_name
from .protocol.dpvalue import DataPointType

# ticking live values (operation time, RTC clock, countdowns) push an update
# on every tick — registered but disabled by default
_TICKING_TYPES = (
    DataPointType.MilliSeconds,
    DataPointType.Seconds,
    DataPointType.Minutes,
    DataPointType.Hours,
    DataPointType.TimeStampUtc,
    DataPointType.TimeStampLocal,
)


def _device_info(coordinator) -> DeviceInfo:
    addr = coordinator.address
    return DeviceInfo(
        identifiers={(DOMAIN, addr)},
        name=f"AquaClean {addr}",
        manufacturer="Geberit",
        model=coordinator.model or "AquaClean",
    )


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    entities = [
        GeberitSensor(coordinator, d, inst)
        for d in coordinator.defs.values()
        if not d.is_internal and d.readable
        for inst in range(max(1, d.instances))
    ]
    if DP_USER_DETECTION_STATUS in coordinator.defs:
        entities += [
            GeberitSeatTimerSensor(coordinator, session=True),
            GeberitSeatTimerSensor(coordinator, session=False),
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

        self._attr_device_info = _device_info(coordinator)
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
        if self.d.notifiable and t in _TICKING_TYPES:
            self._attr_entity_registry_enabled_default = False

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


SEAT_TICK = timedelta(seconds=10)


class GeberitSeatTimerSensor(CoordinatorEntity, RestoreSensor):
    """Sitting duration derived from DP_USER_DETECTION_STATUS.

    session=True  -> duration of the current/last sitting session
                     (resets on absent -> present)
    session=False -> cumulative sitting time, restored across restarts
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_suggested_unit_of_measurement = UnitOfTime.MINUTES
    _attr_icon = "mdi:timer-outline"

    def __init__(self, coordinator, *, session: bool) -> None:
        super().__init__(coordinator)
        self._session = session
        kind = "session" if session else "total"
        self._attr_unique_id = f"{coordinator.address}_seat_{kind}_duration"
        self._attr_name = f"Seat {kind} duration"
        self._attr_device_info = _device_info(coordinator)
        self._seat_start: datetime | None = None
        self._elapsed = 0.0
        self._unsub_tick = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_sensor_data()) is not None \
                and last.native_value is not None:
            self._elapsed = float(last.native_value)
        self._handle_coordinator_update()

    async def async_will_remove_from_hass(self) -> None:
        self._cancel_tick()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        present = (self.coordinator.data or {}).get(
            (DP_USER_DETECTION_STATUS, 0)) == 1
        if present and self._seat_start is None:
            self._seat_start = dt_util.utcnow()
            if self._session:
                self._elapsed = 0.0
            self._unsub_tick = async_track_time_interval(
                self.hass, self._tick, SEAT_TICK)
        elif not present and self._seat_start is not None:
            self._elapsed += (
                dt_util.utcnow() - self._seat_start).total_seconds()
            self._seat_start = None
            self._cancel_tick()
        super()._handle_coordinator_update()

    @callback
    def _tick(self, _now) -> None:
        self.async_write_ha_state()

    def _cancel_tick(self) -> None:
        if self._unsub_tick is not None:
            self._unsub_tick()
            self._unsub_tick = None

    @property
    def available(self) -> bool:
        return self.coordinator.connected and super().available

    @property
    def native_value(self) -> int:
        elapsed = self._elapsed
        if self._seat_start is not None:
            elapsed += (dt_util.utcnow() - self._seat_start).total_seconds()
        return int(elapsed)

    @property
    def extra_state_attributes(self):
        if self._seat_start is None:
            return None
        return {"since": self._seat_start.isoformat()}
