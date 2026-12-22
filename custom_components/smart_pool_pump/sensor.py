"""Sensors for Smart Pool Pump."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    UID_ACTUAL_RUNTIME,
    UID_BACKWASH,
    UID_DECISION_LOG,
    UID_HOLD_UNTIL,
    UID_SAVINGS_MONTH,
    UID_SAVINGS_TODAY,
    UID_SAVINGS_TOTAL,
    UID_STATUS,
    UID_UNAVAILABILITY,
)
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
        SavingsTodaySensor(c, UID_SAVINGS_TODAY, "Price Savings Today"),
        SavingsMonthSensor(c, UID_SAVINGS_MONTH, "Price Savings Month"),
        SavingsTotalSensor(c, UID_SAVINGS_TOTAL, "Price Savings Total"),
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


class _SavingsSensor(SmartPoolEntity, SensorEntity):
    """Measured savings of the price plan in EUR (1.2.0); negative values are possible."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = "EUR"
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:piggy-bank-outline"

    def _reset_at(self, first_of_month: bool) -> datetime | None:
        """Start of the counted day/month: tells the statistics that a reset is no loss."""
        day = self.controller.savings.day
        if day is None:
            return None
        start = date.fromisoformat(day)
        return dt_util.start_of_local_day(start.replace(day=1) if first_of_month else start)


class SavingsTodaySensor(_SavingsSensor):
    _attr_suggested_display_precision = 3

    @property
    def native_value(self) -> float:
        return round(self.controller.savings.today["saving_ct"] / 100, 4)

    @property
    def last_reset(self) -> datetime | None:
        return self._reset_at(False)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.controller.savings.today_attrs()


class SavingsMonthSensor(_SavingsSensor):
    @property
    def native_value(self) -> float:
        return round(self.controller.savings.month_ct / 100, 4)

    @property
    def last_reset(self) -> datetime | None:
        return self._reset_at(True)


class SavingsTotalSensor(_SavingsSensor):
    """Never reset; `history` (30 days) is not written to the recorder."""

    _unrecorded_attributes = frozenset({"history"})

    @property
    def native_value(self) -> float:
        return round(self.controller.savings.total_ct / 100, 4)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.controller.savings.total_attrs()
