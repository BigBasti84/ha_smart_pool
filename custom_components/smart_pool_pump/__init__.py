"""Smart Pool Pump – Vistapool pump control (summer filtration, PV heating, winter, frost)."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONFIG_VERSION, CURRENT_ENTITIES, DOMAIN, PLATFORMS
from .controller import SmartPoolController
from .migration import migrate_v1_data

_LOGGER = logging.getLogger(__name__)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.version > CONFIG_VERSION:
        return False
    if entry.version == 1:
        data = migrate_v1_data({**entry.data, **entry.options})
        hass.config_entries.async_update_entry(entry, data=data, options={}, version=CONFIG_VERSION)
        _LOGGER.info("Smart Pool: migrated config entry to version %s (Vistapool rewrite)", CONFIG_VERSION)
    return True


def _remove_old_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    registry = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (ent.domain, ent.unique_id) not in CURRENT_ENTITIES:
            _LOGGER.info("Smart Pool: removing old entity %s", ent.entity_id)
            registry.async_remove(ent.entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    _remove_old_entities(hass, entry)
    controller = SmartPoolController(hass, entry)
    await controller.async_setup()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = controller
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    controller.request_run()
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    controller: SmartPoolController | None = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if controller:
        await controller.async_unload()
    return True
