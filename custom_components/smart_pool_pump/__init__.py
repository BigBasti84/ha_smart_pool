"""Smart Pool Pump – Vistapool pump control (summer filtration, PV heating, winter, frost)."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONFIG_MINOR_VERSION, CONFIG_VERSION, CURRENT_ENTITIES, DOMAIN, PLATFORMS
from .controller import SmartPoolController
from .migration import (
    entity_id_renames,
    fix_swapped_intervals,
    migrate_v1_data,
    migrate_verify_settle,
    migrate_winter_night_start,
)

_LOGGER = logging.getLogger(__name__)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.version > CONFIG_VERSION:
        return False
    if entry.version == 1:
        data = migrate_v1_data({**entry.data, **entry.options})
        hass.config_entries.async_update_entry(entry, data=data, options={}, version=CONFIG_VERSION, minor_version=1)
        _LOGGER.info("Smart Pool: migrated config entry to version %s (Vistapool rewrite)", CONFIG_VERSION)
    if entry.version == CONFIG_VERSION and entry.minor_version < 2:
        _rename_entities_1_0_1(hass, entry)
        hass.config_entries.async_update_entry(entry, minor_version=2)
    if entry.version == CONFIG_VERSION and entry.minor_version < 3:
        _fix_interval_mapping_1_0_2(hass, entry)
    if entry.version == CONFIG_VERSION and entry.minor_version < 4:
        _winter_night_start_1_0_6(hass, entry)
    if entry.version == CONFIG_VERSION and entry.minor_version < 5:
        _verify_settle_1_0_7(hass, entry)
    return True


def _verify_settle_1_0_7(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Once: old default verify settle time 90 s -> new default 180 s (data and options)."""
    data, changed_data = migrate_verify_settle(dict(entry.data))
    options, changed_options = migrate_verify_settle(dict(entry.options)) if entry.options else ({}, False)
    if changed_data or changed_options:
        _LOGGER.info("Smart Pool: verify settle time 90 s (old default) changed to 180 s (1.0.7 revert decision)")
    hass.config_entries.async_update_entry(entry, data=data, options=options, minor_version=5)


def _winter_night_start_1_0_6(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Once: old default winter night start 22:00 -> new default 01:00 (data and options)."""
    data, changed_data = migrate_winter_night_start(dict(entry.data))
    options, changed_options = migrate_winter_night_start(dict(entry.options)) if entry.options else ({}, False)
    if changed_data or changed_options:
        _LOGGER.info("Smart Pool: winter night start 22:00 (old default) changed to 01:00 (1.0.6 winter schedule)")
    hass.config_entries.async_update_entry(entry, data=data, options=options, minor_version=4)


def _fix_interval_mapping_1_0_2(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Once: swap interval start/end entities that are mapped the wrong way round (data and options)."""
    data, swapped_data = fix_swapped_intervals(dict(entry.data))
    options, swapped_options = fix_swapped_intervals(dict(entry.options)) if entry.options else ({}, [])
    for idx in sorted(set(swapped_data) | set(swapped_options)):
        _LOGGER.warning("Smart Pool: interval %s start/end entities were swapped in the configuration; fixed", idx)
    hass.config_entries.async_update_entry(entry, data=data, options=options, minor_version=3)


def _rename_entities_1_0_1(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Once: rename the 1.0.0 entities (device-name prefix) to the documented IDs.

    unique_ids stay the same; stored settings (test mode, ...) are keyed by the
    config entry, not the entity ID, so they are not affected.
    """
    registry = er.async_get(hass)
    current = {
        ent.unique_id: ent.entity_id for ent in er.async_entries_for_config_entry(registry, entry.entry_id)
    }

    def _is_taken(entity_id: str) -> bool:
        return registry.async_get(entity_id) is not None or hass.states.get(entity_id) is not None

    renames, skipped = entity_id_renames(current, _is_taken)
    for old, new in renames:
        registry.async_update_entity(old, new_entity_id=new)
        _LOGGER.info("Smart Pool: renamed entity %s -> %s", old, new)
    for old, new in skipped:
        _LOGGER.warning("Smart Pool: not renaming %s -> %s: target entity ID is already in use", old, new)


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
