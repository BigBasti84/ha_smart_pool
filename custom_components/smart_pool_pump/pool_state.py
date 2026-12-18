"""Reading the pool: configured entities, current states and the inputs of one evaluation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Optional

from homeassistant.core import State

from . import logic as L
from .const import (
    CONF_EXTREME_FROST_TEMP_C,
    CONF_FLOW_MEDIUM_M3H,
    CONF_FROST_EXIT_DELAY_MIN,
    CONF_FROST_HYSTERESIS_C,
    CONF_FROST_TEMP_C,
    CONF_HEAT_MIN_SWITCH_MIN,
    CONF_HEAT_TARGET_C,
    CONF_INTERVAL_ENDS,
    CONF_INTERVAL_SPEEDS,
    CONF_INTERVAL_STARTS,
    CONF_OUTDOOR_FALLBACK_OFFSET_C,
    CONF_OUTDOOR_MAX_AGE_MIN,
    CONF_OUTDOOR_TEMP_FALLBACK_SENSOR,
    CONF_OUTDOOR_TEMP_SENSOR,
    CONF_OUTDOOR_WEATHER,
    CONF_POOL_VOLUME_M3,
    CONF_PUMP_MODE_SELECT,
    CONF_PUMP_RUNNING_SENSOR,
    CONF_PUMP_SPEED_SELECT,
    CONF_PUMP_SWITCH,
    CONF_PRICE_MAX_GAP_H,
    CONF_PRICE_MIN_BLOCK_MIN,
    CONF_REFILL_1_END,
    CONF_REFILL_1_START,
    CONF_REFILL_2_END,
    CONF_REFILL_2_START,
    CONF_SCHEDULE_THRESHOLD_MIN,
    CONF_SOLAR_EXCESS_SENSOR,
    CONF_STARTUP_GRACE_MIN,
    CONF_SUMMER_MAX_RUNTIME_MIN,
    CONF_SUMMER_MIN_RUNTIME_MIN,
    CONF_SUMMER_WINDOW_END,
    CONF_SUMMER_WINDOW_START,
    CONF_VERIFY_TIMEOUT_MIN,
    CONF_WINTER_DAY_LENGTH_MIN,
    CONF_WINTER_DAY_START,
    CONF_WINTER_NIGHT_PAUSE_MIN,
    CONF_WINTER_NIGHT_START,
    CONF_WINTER_RUNTIME_MIN,
    DEFAULTS,
)
from .util import BAD_STATES, to_float


@dataclass
class PoolReadings:
    """What one evaluation reads from Home Assistant."""

    outdoor: Optional[float]
    source: Optional[str]
    skipped: list
    outdoor_raw: Optional[float]
    outdoor_offset: float
    schedule: list
    speeds: list
    mode: Optional[str]
    switch_val: Optional[str]
    pool_available: bool
    schedule_readable: bool
    running_val: Optional[str]
    pv_val: Optional[str]


class PoolStateMixin:
    """Configured entities and their current states (part of `SmartPoolController`)."""

    cfg: dict[str, Any]

    @property
    def logic_cfg(self) -> L.LogicConfig:
        c = self.cfg

        def tm(key: str) -> int:
            parsed = L.parse_hhmm(c.get(key))
            return parsed if parsed is not None else int(L.parse_hhmm(DEFAULTS[key]) or 0)

        return L.LogicConfig(
            pool_volume_m3=float(c[CONF_POOL_VOLUME_M3]),
            flow_medium_m3h=float(c[CONF_FLOW_MEDIUM_M3H]),
            summer_min_runtime=int(c[CONF_SUMMER_MIN_RUNTIME_MIN]),
            summer_max_runtime=int(c[CONF_SUMMER_MAX_RUNTIME_MIN]),
            refill_windows=((tm(CONF_REFILL_1_START), tm(CONF_REFILL_1_END)),
                            (tm(CONF_REFILL_2_START), tm(CONF_REFILL_2_END))),
            schedule_threshold=int(c[CONF_SCHEDULE_THRESHOLD_MIN]),
            heat_target_c=float(c[CONF_HEAT_TARGET_C]),
            heat_min_switch_min=int(c[CONF_HEAT_MIN_SWITCH_MIN]),
            winter_runtime=int(c[CONF_WINTER_RUNTIME_MIN]),
            winter_night_start=tm(CONF_WINTER_NIGHT_START),
            winter_night_pause=int(c[CONF_WINTER_NIGHT_PAUSE_MIN]),
            winter_day_start=tm(CONF_WINTER_DAY_START),
            winter_day_length=int(c[CONF_WINTER_DAY_LENGTH_MIN]),
            frost_temp_c=float(c[CONF_FROST_TEMP_C]),
            extreme_frost_temp_c=float(c[CONF_EXTREME_FROST_TEMP_C]),
            frost_hysteresis_c=float(c[CONF_FROST_HYSTERESIS_C]),
            frost_exit_delay_min=max(0.0, float(c[CONF_FROST_EXIT_DELAY_MIN])),
            summer_window=(tm(CONF_SUMMER_WINDOW_START), tm(CONF_SUMMER_WINDOW_END)),
            price_min_block=int(c[CONF_PRICE_MIN_BLOCK_MIN]),
            price_max_gap=int(float(c[CONF_PRICE_MAX_GAP_H]) * 60),
        )

    def _e(self, key: str) -> str:
        return str(self.cfg.get(key) or "")

    @property
    def _hw_control_entities(self) -> list[str]:
        return [e for e in (self._e(CONF_PUMP_MODE_SELECT), self._e(CONF_PUMP_SWITCH), self._e(CONF_PUMP_SPEED_SELECT)) if e]

    @property
    def _schedule_entities(self) -> list[str]:
        keys = list(CONF_INTERVAL_STARTS) + list(CONF_INTERVAL_ENDS) + list(CONF_INTERVAL_SPEEDS)
        return [self._e(k) for k in keys if self._e(k)]

    @property
    def _verify_window(self) -> timedelta:
        return timedelta(minutes=int(self.cfg[CONF_VERIFY_TIMEOUT_MIN]))

    def _state(self, entity_id: str) -> Optional[State]:
        return self.hass.states.get(entity_id) if entity_id else None

    def _value(self, entity_id: str) -> Optional[str]:
        st = self._state(entity_id)
        if st is None or st.state.lower() in BAD_STATES:
            return None
        return st.state

    def _unavailable(self, entity_id: str) -> bool:
        """True if the entity is missing or unavailable ('unknown' = available, invalid value)."""
        st = self._state(entity_id)
        return st is None or st.state.lower() == "unavailable"

    def _outdoor(self, now: datetime) -> tuple[Optional[float], Optional[str], list[str], Optional[float], float]:
        """(value used, source, skipped sources, raw fallback reading or None, fallback offset)."""
        candidates = []
        for key in (CONF_OUTDOOR_TEMP_SENSOR, CONF_OUTDOOR_WEATHER, CONF_OUTDOOR_TEMP_FALLBACK_SENSOR):
            ent = self._e(key)
            st = self._state(ent)
            if not ent:
                continue
            if st is None or st.state.lower() in BAD_STATES:
                candidates.append((ent, None, None))
                continue
            value = to_float(st.attributes.get("temperature")) if ent.startswith("weather.") else to_float(st.state)
            seen = getattr(st, "last_reported", None) or st.last_updated
            candidates.append((ent, value, seen))
        value, source, skipped = L.pick_outdoor_source(candidates, now, float(self.cfg[CONF_OUTDOOR_MAX_AGE_MIN]))
        # 1.0.10: the fallback sensor (garage) reads warmer than outside → offset before all decisions
        offset = to_float(self.cfg.get(CONF_OUTDOOR_FALLBACK_OFFSET_C))
        if offset is None:
            offset = float(DEFAULTS[CONF_OUTDOOR_FALLBACK_OFFSET_C])
        value, raw = L.apply_fallback_offset(
            value, source, self._e(CONF_OUTDOOR_TEMP_SENSOR), self._e(CONF_OUTDOOR_TEMP_FALLBACK_SENSOR), offset
        )
        return value, source, skipped, raw, offset

    def _raw_schedule(self) -> list[tuple[Optional[int], Optional[int]]]:
        """Interval times as the pool reports them (None = unknown/unavailable)."""
        return [
            (L.parse_hhmm(self._value(self._e(CONF_INTERVAL_STARTS[i]))),
             L.parse_hhmm(self._value(self._e(CONF_INTERVAL_ENDS[i]))))
            for i in range(3)
        ]

    def _active_schedule(self) -> tuple[list[Optional[L.Interval]], list[Optional[str]]]:
        """Active schedule; 1-minute fillers and zero-length intervals count as unused."""
        schedule = [(a, b) if a is not None and b is not None else None for a, b in self._raw_schedule()]
        speeds = [self._value(self._e(CONF_INTERVAL_SPEEDS[i])) for i in range(3)]
        return L.normalize_active(schedule), speeds

    def _read_pool(self, now: datetime) -> PoolReadings:
        """All states one evaluation needs."""
        outdoor, source, skipped, outdoor_raw, outdoor_offset = self._outdoor(now)
        schedule, speeds = self._active_schedule()
        return PoolReadings(
            outdoor=outdoor,
            source=source,
            skipped=skipped,
            outdoor_raw=outdoor_raw,
            outdoor_offset=outdoor_offset,
            schedule=schedule,
            speeds=speeds,
            mode=self._value(self._e(CONF_PUMP_MODE_SELECT)),
            switch_val=self._value(self._e(CONF_PUMP_SWITCH)),
            pool_available=all(self._value(e) is not None for e in self._hw_control_entities),
            # 1.0.9: no schedule validation/repair while the pool's schedule entities are not
            # loaded/available or HA has not fully started ("pool not available" = waiting_unavailable)
            schedule_readable=self._started and not any(self._unavailable(e) for e in self._schedule_entities),
            running_val=self._value(self._e(CONF_PUMP_RUNNING_SENSOR)),
            pv_val=self._value(self._e(CONF_SOLAR_EXCESS_SENSOR)),
        )

    def _logic_inputs(self, now: datetime, r: PoolReadings) -> L.LogicInputs:
        return L.LogicInputs(
            now=now,
            season=self.season,
            outdoor_temp=r.outdoor,
            water_temp=self.water_temp,
            runtime_today=self.runtime_today,
            pv_active=str(r.pv_val).lower() in ("on", "true", "1"),
            heating_enabled=self.heating_enabled,
            hold_active=self.hold_active,
            prev_frost_level=self.frost_level,
            heat_active=self.heat_active,
            heat_changed_at=self.heat_changed_at,
            active_schedule=r.schedule,
            active_speeds=r.speeds,
            current_mode=r.mode,
            current_switch=None if r.switch_val is None else r.switch_val == "on",
            pump_running=None if r.running_val is None else r.running_val == "on",
            pool_available=r.pool_available,
            last_threshold_rewrite_day=self.last_threshold_rewrite_day,
            last_structure_rewrite_day=self.last_structure_rewrite_day,
            force_schedule=self.force_schedule,
            active_raw=self._raw_schedule(),
            schedule_readable=r.schedule_readable,
            frost_exit_since=self.frost_exit_since,
            # 1.0.10: never lower a (restored) frost level before HA has fully started or
            # while the pool is not available; frost entry is always possible
            frost_exit_allowed=self._started and r.pool_available,
            outdoor_raw=r.outdoor_raw,
            outdoor_offset=r.outdoor_offset,
            frost_entry_wait_s=self._frost_entry_wait_s(now, r),
            **self._price_inputs(now),
        )

    def _frost_entry_wait_s(self, now: datetime, r: PoolReadings) -> Optional[int]:
        """1.0.12: seconds left of the startup grace period, or None (no wait).

        Only after an HA start (the controller was set up before HA was running) and only
        while the outdoor value comes from the fallback sensor, i.e. the main sensor and
        the weather entity give no value yet.
        """
        if self._startup_at is None or r.outdoor is None or r.outdoor_raw is None:
            return None
        grace_min = to_float(self.cfg.get(CONF_STARTUP_GRACE_MIN))
        if grace_min is None:
            grace_min = float(DEFAULTS[CONF_STARTUP_GRACE_MIN])
        left = grace_min * 60.0 - (now - self._startup_at).total_seconds()
        if left <= 0:
            return None
        return max(1, int(math.ceil(left)))
