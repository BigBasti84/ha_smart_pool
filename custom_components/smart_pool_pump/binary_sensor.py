"""Binary sensors for Smart Pool Pump."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, UID_HOLD_ACTIVE, UID_PUMP_VERIFIED
from .entity import SmartPoolEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        ManualHoldSensor(c, UID_HOLD_ACTIVE, "Manual Hold"),
        PumpVerifiedSensor(c, UID_PUMP_VERIFIED, "Pump Verified Running"),
    ])


class ManualHoldSensor(SmartPoolEntity, BinarySensorEntity):
    _attr_icon = "mdi:hand-back-right"

    @property
    def is_on(self) -> bool:
        return self.controller.hold_active


class PumpVerifiedSensor(SmartPoolEntity, BinarySensorEntity):
    """On when the pump power reaches the configured minimum."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool:
        return self.controller.pump_verified

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"power_w": self.controller.pump_power, "expected_running": self.controller.pump_expected}
