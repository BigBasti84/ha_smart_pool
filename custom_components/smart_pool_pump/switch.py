"""Switches for Smart Pool Pump (test mode, detailed log, price optimization)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, UID_DETAILED_LOG, UID_PRICE_OPTIMIZATION, UID_TEST_MODE
from .entity import SmartPoolEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        TestModeSwitch(c, UID_TEST_MODE, "Test Mode"),
        DetailedLogSwitch(c, UID_DETAILED_LOG, "Detailed Log"),
        PriceOptimizationSwitch(c, UID_PRICE_OPTIMIZATION, "Price Optimization"),
    ])


class TestModeSwitch(SmartPoolEntity, SwitchEntity):
    """On = compute and log everything, write nothing (default on)."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:test-tube"

    @property
    def is_on(self) -> bool:
        return self.controller.test_mode

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.controller.set_test_mode(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.controller.set_test_mode(False)


class DetailedLogSwitch(SmartPoolEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:text-long"

    @property
    def is_on(self) -> bool:
        return self.controller.detailed_log

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.controller.set_detailed_log(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.controller.set_detailed_log(False)


class PriceOptimizationSwitch(SmartPoolEntity, SwitchEntity):
    """On = plan the daily schedule by Tibber price and PV forecast (default on, 1.1.0)."""

    _attr_icon = "mdi:cash-clock"

    @property
    def is_on(self) -> bool:
        return self.controller.price_optimization

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.controller.set_price_optimization(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.controller.set_price_optimization(False)
