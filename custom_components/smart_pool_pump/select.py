"""Selects for Smart Pool Pump."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN, HEATING_OFF, HEATING_ON, HEATING_OPTIONS, SEASON_OPTIONS, UID_HEATING, UID_SEASON
from .entity import SmartPoolEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        SeasonSelect(c, UID_SEASON, "Season Mode"),
        HeatingSelect(c, UID_HEATING, "Summer Heating"),
    ])


class SeasonSelect(SmartPoolEntity, SelectEntity, RestoreEntity):
    """Kept from 0.x: the single source of truth for the season."""

    _attr_options = SEASON_OPTIONS
    _attr_icon = "mdi:sun-snowflake-variant"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.controller.season is None:
            last = await self.async_get_last_state()
            if last is not None and last.state in SEASON_OPTIONS:
                self.controller.set_season(last.state, user=False)

    @property
    def current_option(self) -> str | None:
        return self.controller.season

    async def async_select_option(self, option: str) -> None:
        self.controller.set_season(option)
        self.async_write_ha_state()


class HeatingSelect(SmartPoolEntity, SelectEntity):
    """PV heating allowed (on/off) in summer."""

    _attr_options = HEATING_OPTIONS
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:solar-power-variant"

    @property
    def current_option(self) -> str:
        return HEATING_ON if self.controller.heating_enabled else HEATING_OFF

    async def async_select_option(self, option: str) -> None:
        self.controller.set_heating_enabled(option == HEATING_ON)
        self.async_write_ha_state()
