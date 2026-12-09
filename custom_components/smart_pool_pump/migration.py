"""Config entry migrations (v1 0.x -> v2 1.0.0, v2.1 -> v2.2 entity IDs). No Home Assistant imports."""

from __future__ import annotations

from typing import Any, Callable

from .const import (
    CONF_BACKWASH_INTERVAL_SUMMER_DAYS,
    CONF_BACKWASH_INTERVAL_WINTER_DAYS,
    CONF_EXTREME_FROST_TEMP_C,
    CONF_FLOW_MEDIUM_M3H,
    CONF_FROST_TEMP_C,
    CONF_HEAT_TARGET_C,
    CONF_INTERVAL_ENDS,
    CONF_INTERVAL_SPEEDS,
    CONF_INTERVAL_STARTS,
    CONF_NOTIFY_SERVICE,
    CONF_OUTDOOR_TEMP_FALLBACK_SENSOR,
    CONF_OUTDOOR_TEMP_SENSOR,
    CONF_POOL_TEMP_SENSOR,
    CONF_POOL_VOLUME_M3,
    CONF_PUMP_MODE_SELECT,
    CONF_PUMP_RUNNING_SENSOR,
    CONF_PUMP_SWITCH,
    CONF_SOLAR_EXCESS_SENSOR,
    CONF_SUMMER_MAX_RUNTIME_MIN,
    CONF_SUMMER_MIN_RUNTIME_MIN,
    CONF_WINTER_RUNTIME_MIN,
    DEFAULTS,
    ENTITY_IDS,
    RENAMED_IN_1_0_1,
)

# v1 (0.x, Bestway-era code) -> v2 (1.0.0) key mapping for values that keep their meaning.
_V1_KEEP = {
    "pump_switch_entity": CONF_PUMP_SWITCH,
    "pump_mode_select_entity": CONF_PUMP_MODE_SELECT,
    "pump_running_sensor_entity": CONF_PUMP_RUNNING_SENSOR,
    "outdoor_temp_sensor_entity": CONF_OUTDOOR_TEMP_SENSOR,
    "outdoor_temp_fallback_sensor_entity": CONF_OUTDOOR_TEMP_FALLBACK_SENSOR,
    "pool_temp_sensor_entity": CONF_POOL_TEMP_SENSOR,
    "solar_excess_sensor_entity": CONF_SOLAR_EXCESS_SENSOR,
    "notify_service": CONF_NOTIFY_SERVICE,
    "summer_pool_volume_m3": CONF_POOL_VOLUME_M3,
    "summer_min_runtime_minutes": CONF_SUMMER_MIN_RUNTIME_MIN,
    "summer_max_runtime_minutes": CONF_SUMMER_MAX_RUNTIME_MIN,
    "winter_min_runtime_minutes": CONF_WINTER_RUNTIME_MIN,
    "freeze_temp_c": CONF_FROST_TEMP_C,
    "extreme_freeze_temp_c": CONF_EXTREME_FROST_TEMP_C,
    "backwash_interval_summer_days": CONF_BACKWASH_INTERVAL_SUMMER_DAYS,
    "backwash_interval_winter_days": CONF_BACKWASH_INTERVAL_WINTER_DAYS,
    "slot1_start_entity": CONF_INTERVAL_STARTS[0],
    "slot2_start_entity": CONF_INTERVAL_STARTS[1],
    "slot3_start_entity": CONF_INTERVAL_STARTS[2],
    "slot1_end_entity": CONF_INTERVAL_ENDS[0],
    "slot2_end_entity": CONF_INTERVAL_ENDS[1],
    "slot3_end_entity": CONF_INTERVAL_ENDS[2],
    "slot1_speed_select_entity": CONF_INTERVAL_SPEEDS[0],
    "slot2_speed_select_entity": CONF_INTERVAL_SPEEDS[1],
    "slot3_speed_select_entity": CONF_INTERVAL_SPEEDS[2],
}


def migrate_v1_data(old: dict[str, Any]) -> dict[str, Any]:
    """Build v2 entry data from v1 data (documented in docs/LOGIC.md)."""
    new: dict[str, Any] = dict(DEFAULTS)
    for old_key, new_key in _V1_KEEP.items():
        value = old.get(old_key)
        if value not in (None, ""):
            new[new_key] = value
    # Flow at medium speed = nominal (high) flow × medium factor (stored as % in v1).
    try:
        high = float(old.get("summer_pump_flow_m3h", 12.0))
        factor = float(old.get("pump_flow_factor_medium", 50))
        factor = factor / 100.0 if factor > 1 else factor
        new[CONF_FLOW_MEDIUM_M3H] = round(high * factor, 2)
    except (TypeError, ValueError):
        pass
    # The pool's heating number has step 1 °C.
    try:
        new[CONF_HEAT_TARGET_C] = int(round(float(old.get("summer_heat_target_temp_c", DEFAULTS[CONF_HEAT_TARGET_C]))))
    except (TypeError, ValueError):
        pass
    # v1 had only one fallback sensor; it becomes fallback 2 (weather entity is fallback 1).
    # The v1 "pump speed select" pointed at a timer-interval speed; 1.0.0 uses the
    # manual speed select (default select.pool_pumpendrehzahl) - not migrated.
    return new


def entity_id_renames(
    current: dict[str, str], is_taken: Callable[[str], bool]
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Plan the one-time rename of the 1.0.0 entities to their documented IDs.

    `current` maps unique_id -> current entity_id (registry entries of this config entry).
    `is_taken(entity_id)` says whether an entity ID is used by another entity.
    Returns (renames, skipped) as lists of (old_entity_id, new_entity_id).
    """
    renames: list[tuple[str, str]] = []
    skipped: list[tuple[str, str]] = []
    for uid in RENAMED_IN_1_0_1:
        old = current.get(uid)
        new = ENTITY_IDS[uid]
        if old is None or old == new:
            continue
        if old.split(".", 1)[0] != new.split(".", 1)[0] or is_taken(new):
            skipped.append((old, new))
        else:
            renames.append((old, new))
    return renames, skipped
