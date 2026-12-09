"""Buttons for Smart Pool Pump."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, UID_BACKWASH_DONE, UID_CANCEL_HOLD
from .entity import SmartPoolEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        BackwashDoneButton(c, UID_BACKWASH_DONE, "Backwash Done"),
        CancelHoldButton(c, UID_CANCEL_HOLD, "Cancel Manual Hold"),
    ])


class BackwashDoneButton(SmartPoolEntity, ButtonEntity):
    """Kept from 0.x: records today as the last backwash."""

    _attr_icon = "mdi:filter-check-outline"

    async def async_press(self) -> None:
        self.controller.backwash_done()


class CancelHoldButton(SmartPoolEntity, ButtonEntity):
    _attr_icon = "mdi:hand-back-right-off"

    async def async_press(self) -> None:
        self.controller.cancel_hold()
