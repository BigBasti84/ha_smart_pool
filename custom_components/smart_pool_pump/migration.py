"""Config entry migrations (v1 0.x -> v2 1.0.0, v2.1 -> v2.2 entity IDs, v2.2 -> v2.3 interval mapping,
v2.3 -> v2.4 winter night start).

No Home Assistant imports."""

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
    CONF_VERIFY_SETTLE_S,
    CONF_WINTER_NIGHT_START,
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
    new, _ = fix_swapped_intervals(new)
    return new


def migrate_verify_settle(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """1.0.7: verify settle time 90 s (old default) -> 180 s (new default).

    The cloud reports a stale snapshot 30–35 s after a write and the real value
    ~70 s+ after it, so verdicts need a longer settle time. Only the old default
    90 is changed; any other value is kept. Returns (new data, changed).
    """
    new = dict(data)
    try:
        value = float(new.get(CONF_VERIFY_SETTLE_S))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return new, False
    if value == 90:
        new[CONF_VERIFY_SETTLE_S] = DEFAULTS[CONF_VERIFY_SETTLE_S]
        return new, True
    return new, False


def migrate_winter_night_start(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """1.0.6: winter night start 22:00 (old default, one night block) -> 01:00 (new default).

    Until 1.0.5 the winter schedule was one night block from 22:00. Since 1.0.6 it is
    two night blocks from the night start plus a day block; the new default night
    start is 01:00. Only the old default value 22:00 is changed; any other value the
    user set is kept. Returns (new data, changed).
    """
    new = dict(data)
    value = str(new.get(CONF_WINTER_NIGHT_START) or "").strip()
    if value in ("22:00", "22:00:00"):
        new[CONF_WINTER_NIGHT_START] = DEFAULTS[CONF_WINTER_NIGHT_START]
        return new, True
    return new, False


def _is_end_entity(entity_id: str) -> bool:
    return entity_id.endswith(("_ende", "_end"))


def _is_start_entity(entity_id: str) -> bool:
    return entity_id.endswith("_start")


def fix_swapped_intervals(data: dict[str, Any]) -> tuple[dict[str, Any], list[int]]:
    """Swap interval start/end entities that are clearly mapped the wrong way round.

    The v0.x entry had interval 3 configured as start = `..._3_ende`, end = `..._3_start`;
    the v1 -> v2 migration kept that, so the active schedule was read (and would be
    written) with start and end swapped. An interval is swapped only when the start
    entity ID ends in `_ende`/`_end` AND the end entity ID ends in `_start`.
    Returns (new data, list of swapped interval numbers 1..3).
    """
    new = dict(data)
    swapped: list[int] = []
    for i, (start_key, end_key) in enumerate(zip(CONF_INTERVAL_STARTS, CONF_INTERVAL_ENDS), start=1):
        start, end = str(new.get(start_key) or ""), str(new.get(end_key) or "")
        if start and end and _is_end_entity(start) and _is_start_entity(end):
            new[start_key], new[end_key] = end, start
            swapped.append(i)
    return new, swapped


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
