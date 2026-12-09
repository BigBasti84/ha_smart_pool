"""Sensors for Smart Pool Pump."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, UID_ACTUAL_RUNTIME, UID_BACKWASH, UID_DECISION_LOG, UID_HOLD_UNTIL, UID_STATUS, UID_UNAVAILABILITY
from .entity import SmartPoolEntity
from .logic import STATUS_OPTIONS


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        StatusSensor(c, UID_STATUS, "Status"),
        ActualRuntimeSensor(c, UID_ACTUAL_RUNTIME, "Actual Runtime"),
        BackwashReminderSensor(c, UID_BACKWASH, "Backwash Reminder"),
        DecisionLogSensor(c, UID_DECISION_LOG, "Decision Log"),
        UnavailabilitySensor(c, UID_UNAVAILABILITY, "Unavailability"),
        HoldUntilSensor(c, UID_HOLD_UNTIL, "Manual Hold Until"),
    ])


class StatusSensor(SmartPoolEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUS_OPTIONS
    _attr_icon = "mdi:pool"

    @property
    def native_value(self) -> str | None:
        return self.controller.status if self.controller.decision else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.controller.status_attrs


class ActualRuntimeSensor(SmartPoolEntity, SensorEntity):
    """Kept from 0.x (same unique_id/entity_id): pump runtime today in minutes."""

    _attr_native_unit_of_measurement = "min"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:timer-outline"

    @property
    def native_value(self) -> float:
        return round(self.controller.runtime_today, 1)


class BackwashReminderSensor(SmartPoolEntity, SensorEntity):
    """Kept from 0.x. State due/ok, unknown until the first 'Backwash Done'."""

    _attr_icon = "mdi:filter-check"

    @property
    def native_value(self) -> str | None:
        return self.controller.backwash_attrs()[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.controller.backwash_attrs()[1]


class DecisionLogSensor(SmartPoolEntity, SensorEntity):
    """Last 50 decisions; `entries` is not written to the recorder."""

    _attr_icon = "mdi:text-box-search-outline"
    _unrecorded_attributes = frozenset({"entries"})

    @property
    def native_value(self) -> str | None:
        log = self.controller.log
        return log[0]["at"] if log else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"entries": list(self.controller.log)}


class UnavailabilitySensor(SmartPoolEntity, SensorEntity):
    """How long the Vistapool entities are unavailable after our writes (30 days)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_icon = "mdi:cloud-clock-outline"
    _unrecorded_attributes = frozenset({"last_event"})

    @property
    def native_value(self) -> float | None:
        return self.controller.stats.attributes()["unavailable_last_s"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.controller.stats.attributes()


class HoldUntilSensor(SmartPoolEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:hand-back-right-outline"

    @property
    def native_value(self):
        return self.controller.hold_until if self.controller.hold_active else None
