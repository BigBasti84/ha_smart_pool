"""Home Assistant glue for Smart Pool Pump.

Collects inputs from HA states, calls logic.decide(), writes the result to the
Vistapool entities (only values that differ), verifies the read-back after the
pool has been unavailable, detects manual changes and keeps the decision log.
"""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import date, datetime, timedelta
import logging
from typing import Any, Callable, Optional

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Context, Event, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import logic as L
from .const import (
    CONF_BACKWASH_INTERVAL_SUMMER_DAYS,
    CONF_BACKWASH_INTERVAL_WINTER_DAYS,
    CONF_EXTREME_FROST_TEMP_C,
    CONF_FLOW_MEDIUM_M3H,
    CONF_FROST_EXIT_DELAY_MIN,
    CONF_FROST_HYSTERESIS_C,
    CONF_FROST_TEMP_C,
    CONF_HEAT_MIN_SWITCH_MIN,
    CONF_HEAT_TARGET_C,
    CONF_HEAT_TARGET_NUMBER,
    CONF_HOLD_DURATION_MIN,
    CONF_INTERVAL_ENDS,
    CONF_INTERVAL_SPEEDS,
    CONF_INTERVAL_STARTS,
    CONF_NOTIFY_SERVICE,
    CONF_OUTDOOR_FALLBACK_OFFSET_C,
    CONF_OUTDOOR_MAX_AGE_MIN,
    CONF_OUTDOOR_TEMP_FALLBACK_SENSOR,
    CONF_OUTDOOR_TEMP_SENSOR,
    CONF_OUTDOOR_WEATHER,
    CONF_POOL_TEMP_SENSOR,
    CONF_POOL_TEMP_SETTLE_MIN,
    CONF_POOL_VOLUME_M3,
    CONF_PUMP_MIN_POWER_W,
    CONF_PUMP_MODE_SELECT,
    CONF_PUMP_POWER_SENSOR,
    CONF_PUMP_RUNNING_SENSOR,
    CONF_PUMP_SPEED_SELECT,
    CONF_PUMP_SWITCH,
    CONF_PUMP_VERIFY_S,
    CONF_REAPPLY_AFTER_S,
    CONF_REFILL_1_END,
    CONF_REFILL_1_START,
    CONF_REFILL_2_END,
    CONF_REFILL_2_START,
    CONF_RETRY_DELAY_MIN,
    CONF_RETRY_MAX_ATTEMPTS,
    CONF_SCHEDULE_THRESHOLD_MIN,
    CONF_SOLAR_EXCESS_SENSOR,
    CONF_SUMMER_MAX_RUNTIME_MIN,
    CONF_SUMMER_MIN_RUNTIME_MIN,
    CONF_UPDATE_INTERVAL_MIN,
    CONF_VERIFY_SETTLE_S,
    CONF_VERIFY_TIMEOUT_MIN,
    CONF_WINTER_DAY_LENGTH_MIN,
    CONF_WINTER_DAY_START,
    CONF_WINTER_NIGHT_PAUSE_MIN,
    CONF_WINTER_NIGHT_START,
    CONF_WINTER_RUNTIME_MIN,
    DEFAULT_SEASON,
    DEFAULTS,
    DOMAIN,
    MODE_MANUAL,
    SEASON_OPTIONS,
    SEASON_SUMMER,
    SIGNAL_UPDATE,
    UID_STATUS,
)
from .tracking import (
    FROST_EXEMPT_KEYS,
    HW_MANUAL,
    LOG_SIZE,
    OwnWrites,
    PendingVerify,
    RetryBackoff,
    SaveGate,
    UnavailabilityStats,
    classify_hw_change,
    crossed_threshold,
    entities_in,
    restore_log,
    values_equal,
    write_allowed,
)

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
_BAD_STATES = {"unavailable", "unknown", "none", ""}
_LOG_REPEAT = timedelta(minutes=60)  # repeat an unchanged "would_set" entry at most hourly
_SWITCH_ON_EXPECT = timedelta(minutes=5)
_SCHEDULE_WRITE_PAUSE_S = 2.0  # pause between single schedule writes (the cloud applies them one by one)


def _float(value: Any) -> Optional[float]:
    try:
        if value is None or str(value).strip().lower() in _BAD_STATES:
            return None
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)


class SmartPoolController:
    """One instance per config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.cfg: dict[str, Any] = {**DEFAULTS, **entry.data, **entry.options}
        self.signal = SIGNAL_UPDATE.format(entry.entry_id)
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}_{entry.entry_id}_state")
        self._unsubs: list[Callable[[], None]] = []
        self._lock = asyncio.Lock()
        self._rerun = False
        self._soon_unsub: Optional[Callable[[], None]] = None
        self._started = False

        # persisted
        self.season: Optional[str] = None
        self.heating_enabled = True
        self.test_mode = True
        self.detailed_log = False
        self.runtime_today = 0.0
        self.runtime_date: Optional[str] = None
        self.water_temp: Optional[float] = None
        self.water_temp_at: Optional[datetime] = None
        self.last_backwash_date: Optional[str] = None
        self.hold_until: Optional[datetime] = None
        self.heat_active = False
        self.heat_changed_at: Optional[datetime] = None
        self.frost_level = L.FROST_NONE
        self.frost_exit_since: Optional[datetime] = None  # 1.0.10: start of the frost-exit wait
        self.last_threshold_rewrite_day: Optional[str] = None
        self.last_structure_rewrite_day: Optional[str] = None
        self.backoff = self._new_backoff()
        self.stats = UnavailabilityStats()

        # runtime only
        self.force_schedule = False
        self._count_from: Optional[datetime] = None
        self._running_since: Optional[datetime] = None
        self.decision: Optional[L.Decision] = None
        self.status = L.STATUS_WAITING_UNAVAILABLE
        self.status_attrs: dict[str, Any] = {}
        self.log: deque[dict[str, Any]] = deque(maxlen=LOG_SIZE)  # persisted since 1.0.9
        self._gate = SaveGate()  # 1.0.9: store writes only when something changed
        self._last_logged: dict[str, tuple[str, datetime]] = {}
        self._own = OwnWrites()
        self._pending: list[PendingVerify] = []
        self._writing: set[str] = set()  # entities of the write batch running right now (1.0.8)
        self._notified: set[str] = set()
        self._pool_unavailable_since: Optional[datetime] = None
        self._switch_on_at: Optional[datetime] = None
        self._pump_check_started: Optional[datetime] = None
        self._pump_check_stage = 0
        self.pump_verified = False
        self.pump_power: Optional[float] = None
        self.pump_expected = False

    # ------------------------------------------------------------------ setup
    def _new_backoff(self, entries: Optional[dict] = None) -> RetryBackoff:
        return RetryBackoff(
            first_delay=timedelta(minutes=max(1, int(self.cfg.get(CONF_RETRY_DELAY_MIN) or 30))),
            max_attempts=max(1, int(self.cfg.get(CONF_RETRY_MAX_ATTEMPTS) or 4)),
            entries=entries,
        )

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

    async def async_setup(self) -> None:
        await self._async_load()
        self._lc = self.logic_cfg  # parse config once (P20/(c)9)
        hass = self.hass
        running = self._e(CONF_PUMP_RUNNING_SENSOR)
        if running:
            self._unsubs.append(async_track_state_change_event(hass, [running], self._on_running_change))
            st = hass.states.get(running)
            if st is not None and st.state == "on":
                now = dt_util.now()
                self._count_from = self._running_since = now
        self._unsubs.append(async_track_state_change_event(hass, self._hw_control_entities, self._on_hw_change))
        # 1.0.9: the pump power sensor (a new value about every 33 s while the pump runs) is no
        # evaluation trigger any more; only crossing the running threshold triggers one
        watch = [
            self._e(k) for k in (CONF_SOLAR_EXCESS_SENSOR, CONF_HEAT_TARGET_NUMBER)
        ] + self._schedule_entities
        self._unsubs.append(async_track_state_change_event(hass, [w for w in watch if w], self._on_other_change))
        power = self._e(CONF_PUMP_POWER_SENSOR)
        if power:
            self._unsubs.append(async_track_state_change_event(hass, [power], self._on_power_change))
        interval = timedelta(minutes=max(1, int(self.cfg.get(CONF_UPDATE_INTERVAL_MIN, 1))))
        self._unsubs.append(async_track_time_interval(hass, self._on_interval, interval))
        self._unsubs.append(async_track_time_change(hass, self._on_midnight, hour=0, minute=0, second=5))

        # P13: no writes before HA has fully started.
        if hass.is_running:
            self._started = True
        else:
            self._unsubs.append(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, self._on_started))
        self._unsubs.append(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._on_stop))

    async def async_unload(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._soon_unsub:
            self._soon_unsub()
            self._soon_unsub = None
        self._account_runtime(dt_util.now())
        await self._store.async_save(self._payload())

    async def _async_load(self) -> None:
        data = await self._store.async_load()
        stored = data is not None
        if data is None:
            # First start after the 1.0.0 migration: take what the v0.x store had.
            old = await Store(self.hass, 1, f"{DOMAIN}_{self.entry.entry_id}_runtime").async_load() or {}
            data = {"last_backwash_date": old.get("last_backwash_date")}
            if old.get("runtime_date") == dt_util.now().date().isoformat():
                data["runtime_date"] = old.get("runtime_date")
                data["runtime_today"] = old.get("actual_runtime_minutes", 0.0)
        season = data.get("season")
        self.season = season if season in SEASON_OPTIONS else None
        self.heating_enabled = bool(data.get("heating_enabled", True))
        self.test_mode = bool(data.get("test_mode", True))  # default ON after setup/migration
        self.detailed_log = bool(data.get("detailed_log", False))
        self.runtime_date = data.get("runtime_date")
        self.runtime_today = float(data.get("runtime_today") or 0.0)
        self.water_temp = _float(data.get("water_temp"))
        self.water_temp_at = _parse_dt(data.get("water_temp_at"))
        self.last_backwash_date = data.get("last_backwash_date") or None
        self.hold_until = _parse_dt(data.get("hold_until"))
        self.heat_active = bool(data.get("heat_active", False))
        self.heat_changed_at = _parse_dt(data.get("heat_changed_at"))
        self.frost_level = data.get("frost_level") or L.FROST_NONE
        self.frost_exit_since = _parse_dt(data.get("frost_exit_since"))
        self.last_threshold_rewrite_day = data.get("last_threshold_rewrite_day")
        self.last_structure_rewrite_day = data.get("last_structure_rewrite_day")
        # 1.0.7: schedule_failed_day / schedule_repair_day (day-long suspension) are replaced by the retry backoff
        self.backoff = self._new_backoff(data.get("retry_backoff") or {})
        self.stats = UnavailabilityStats(events=list(data.get("unavailability_events") or []))
        self.stats.prune(dt_util.now())
        # 1.0.9: the decision log survives a restart (same entry format, newest first)
        self.log = deque(restore_log(data.get("log"), LOG_SIZE), maxlen=LOG_SIZE)
        if stored:
            self._gate.mark(self._payload(), dt_util.now())

    def _payload(self) -> dict[str, Any]:
        return {
            "season": self.season,
            "heating_enabled": self.heating_enabled,
            "test_mode": self.test_mode,
            "detailed_log": self.detailed_log,
            "runtime_date": self.runtime_date,
            "runtime_today": round(self.runtime_today, 3),
            "water_temp": self.water_temp,
            "water_temp_at": _iso(self.water_temp_at),
            "last_backwash_date": self.last_backwash_date,
            "hold_until": _iso(self.hold_until),
            "heat_active": self.heat_active,
            "heat_changed_at": _iso(self.heat_changed_at),
            "frost_level": self.frost_level,
            "frost_exit_since": _iso(self.frost_exit_since),
            "last_threshold_rewrite_day": self.last_threshold_rewrite_day,
            "last_structure_rewrite_day": self.last_structure_rewrite_day,
            "retry_backoff": self.backoff.to_dict(),
            "unavailability_events": self.stats.events,
            "log": list(self.log),
        }

    def _save(self) -> None:
        """Delayed store write (5 s, coalesced) for an explicit change or a new log entry."""
        self._gate.mark(self._payload(), dt_util.now())
        self._store.async_delay_save(self._payload, 5)

    def _save_if_changed(self, now: datetime) -> None:
        """End of an evaluation (1.0.9): write only when something changed.

        Runtime today and the trusted water temperature alone are persisted at most every
        5 minutes (`SaveGate`); pump stop, the midnight reset (new `runtime_date`), unload
        and HA stop save right away.
        """
        payload = self._payload()
        if self._gate.due(payload, now):
            self._gate.mark(payload, now)
            self._store.async_delay_save(self._payload, 5)

    # --------------------------------------------------------------- triggers
    @callback
    def _on_started(self, _event: Event) -> None:
        self._started = True
        self.request_run()

    @callback
    def _on_stop(self, _event: Event) -> None:
        """HA stops: queue a save, the store writes it at the final write."""
        self._account_runtime(dt_util.now())
        self._save()

    @callback
    def _on_power_change(self, event: Event) -> None:
        """Pump power: evaluate only when the value crosses the running threshold (1.0.9).

        The value itself is read in every evaluation (`_check_pump`).
        """
        old: Optional[State] = event.data.get("old_state")
        new: Optional[State] = event.data.get("new_state")
        if crossed_threshold(_float(old.state) if old else None, _float(new.state) if new else None,
                             float(self.cfg[CONF_PUMP_MIN_POWER_W])):
            self.request_run(delay=5)

    @callback
    def _on_interval(self, _now: datetime) -> None:
        self.request_run()

    @callback
    def _on_midnight(self, _now: datetime) -> None:
        self.request_run()

    @callback
    def _on_other_change(self, event: Event) -> None:
        self._log_report(event)
        self.request_run(delay=5)

    @callback
    def _log_report(self, event: Event) -> None:
        """Detailed log: every state report of an entity we are verifying (raw sequence)."""
        if self.test_mode or not self.detailed_log:
            return
        new: Optional[State] = event.data.get("new_state")
        old: Optional[State] = event.data.get("old_state")
        if new is None:
            return
        for p in self._pending:
            if new.entity_id in p.written:
                since = (dt_util.now() - p.written_at).total_seconds()
                self._log("report", new.entity_id, new.state, old.state if old else None,
                          f"state report {since:.1f} s after write (expected {p.written[new.entity_id]})",
                          verified=values_equal(p.written[new.entity_id], new.state), always=True)
                return

    @callback
    def _on_running_change(self, event: Event) -> None:
        new: Optional[State] = event.data.get("new_state")
        now = dt_util.now()
        running = new is not None and new.state == "on"
        if running and self._count_from is None:
            self._account_runtime(now)
            self._count_from = self._running_since = now
        elif not running and self._count_from is not None:
            self._account_runtime(now)
            self._count_from = self._running_since = None
            self._save()  # 1.0.9: runtime is persisted at pump stop
        self.request_run(delay=5)

    @callback
    def _on_hw_change(self, event: Event) -> None:
        """Manual change detection at the pool hardware / Vistapool app."""
        self._log_report(event)
        old: Optional[State] = event.data.get("old_state")
        new: Optional[State] = event.data.get("new_state")
        if old is None or new is None or old.state == new.state:
            return
        if old.state.lower() in _BAD_STATES or new.state.lower() in _BAD_STATES:
            return  # changes from/to unavailable are never manual
        entity_id = new.entity_id
        now = dt_util.now()
        mode_entity = self._e(CONF_PUMP_MODE_SELECT)
        mode = self.hass.states.get(mode_entity) if mode_entity else None
        kind = classify_hw_change(
            entity_id, new.state, (new.context.id, new.context.parent_id), now,
            own=self._own, window=self._verify_window, pending=self._pending, writing=self._writing,
            switch_entity=self._e(CONF_PUMP_SWITCH), mode_entity=mode_entity,
            mode_state=mode.state if mode is not None else None, manual_mode=MODE_MANUAL,
        )
        if kind != HW_MANUAL:
            # revert of a rejected write (verification handles it), schedule-driven switch,
            # entity of the running write batch or our own write: no manual hold
            self.request_run(delay=5)
            return
        duration = timedelta(minutes=int(self.cfg[CONF_HOLD_DURATION_MIN]))
        self.hold_until = now + duration
        self._log("manual_change", entity_id, new.state, old.state,
                  f"changed at the pool/app → manual hold until {self.hold_until.strftime('%H:%M')}", always=True)
        self._save()
        self.request_run(delay=2)

    @callback
    def request_run(self, delay: float = 0) -> None:
        """Queue an evaluation; overlapping requests are coalesced, never dropped (P7)."""
        if delay > 0:
            if self._soon_unsub is None:
                @callback
                def _fire(_now: datetime) -> None:
                    self._soon_unsub = None
                    self.request_run()
                self._soon_unsub = async_call_later(self.hass, delay, _fire)
            return
        if self._lock.locked():
            self._rerun = True
            return
        self.entry.async_create_background_task(self.hass, self._async_run(), f"{DOMAIN}_run")

    # ------------------------------------------------------- public setters
    def set_season(self, season: str, *, user: bool = True) -> None:
        if season not in SEASON_OPTIONS or season == self.season:
            return
        old = self.season
        self.season = season
        if user:
            self.force_schedule = True  # season change → set the new season's state immediately
            self.heat_active, self.heat_changed_at = False, None
            self._log("season", "", season, old or "", "season changed", always=True)
            # 1.0.7: never re-apply the old season's writes (live 2026-12-10: the summer heating
            # target was re-applied after the switch to winter)
            dropped = [p.label for p in self._pending if p.verified_at is None]
            self._pending = []
            if dropped:
                self._log("verify_dropped", "", "", "", "season changed → pending verification dropped: "
                          + "; ".join(dropped), always=True)
        self._save()
        self.request_run()

    def set_heating_enabled(self, enabled: bool) -> None:
        self.heating_enabled = enabled
        self._save()
        self.request_run()

    def set_test_mode(self, enabled: bool) -> None:
        self.test_mode = enabled
        self._log("test_mode", "", "on" if enabled else "off", "", "test mode switched", always=True)
        self._save()
        self.request_run()

    def set_detailed_log(self, enabled: bool) -> None:
        self.detailed_log = enabled
        self._save()
        self._publish()

    def cancel_hold(self) -> None:
        if self.hold_until is None:
            return
        self.hold_until = None
        self._log("hold_end", "", "", "", "manual hold cancelled", always=True)
        self._save()
        self.request_run()

    def backwash_done(self) -> None:
        self.last_backwash_date = dt_util.now().date().isoformat()
        self._save()
        self._publish()

    @property
    def hold_active(self) -> bool:
        return self.hold_until is not None and dt_util.now() < self.hold_until

    @property
    def _verify_window(self) -> timedelta:
        return timedelta(minutes=int(self.cfg[CONF_VERIFY_TIMEOUT_MIN]))

    # ------------------------------------------------------------- helpers
    def _state(self, entity_id: str) -> Optional[State]:
        return self.hass.states.get(entity_id) if entity_id else None

    def _value(self, entity_id: str) -> Optional[str]:
        st = self._state(entity_id)
        if st is None or st.state.lower() in _BAD_STATES:
            return None
        return st.state

    def _account_runtime(self, now: datetime) -> None:
        today = now.date().isoformat()
        if self.runtime_date != today:
            if self.runtime_date is not None:
                _LOGGER.debug("Smart Pool: new day, runtime %s was %.1f min", self.runtime_date, self.runtime_today)
            self.runtime_today = 0.0
            self.runtime_date = today
            if self._count_from is not None:
                self._count_from = max(self._count_from, dt_util.start_of_local_day(now))
        if self._count_from is not None:
            self.runtime_today += max(0.0, (now - self._count_from).total_seconds() / 60.0)
            self._count_from = now

    def _outdoor(self, now: datetime) -> tuple[Optional[float], Optional[str], list[str], Optional[float], float]:
        """(value used, source, skipped sources, raw fallback reading or None, fallback offset)."""
        candidates = []
        for key in (CONF_OUTDOOR_TEMP_SENSOR, CONF_OUTDOOR_WEATHER, CONF_OUTDOOR_TEMP_FALLBACK_SENSOR):
            ent = self._e(key)
            st = self._state(ent)
            if not ent:
                continue
            if st is None or st.state.lower() in _BAD_STATES:
                candidates.append((ent, None, None))
                continue
            value = _float(st.attributes.get("temperature")) if ent.startswith("weather.") else _float(st.state)
            seen = getattr(st, "last_reported", None) or st.last_updated
            candidates.append((ent, value, seen))
        value, source, skipped = L.pick_outdoor_source(candidates, now, float(self.cfg[CONF_OUTDOOR_MAX_AGE_MIN]))
        # 1.0.10: the fallback sensor (garage) reads warmer than outside → offset before all decisions
        offset = _float(self.cfg.get(CONF_OUTDOOR_FALLBACK_OFFSET_C))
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

    def _unavailable(self, entity_id: str) -> bool:
        """True if the entity is missing or unavailable ('unknown' = available, invalid value)."""
        st = self._state(entity_id)
        return st is None or st.state.lower() == "unavailable"

    def _log(self, action: str, entity: str, value: Any, current: Any, reason: str,
             verified: Optional[bool] = None, *, always: bool = False) -> None:
        """Decision log (sensor attribute + HA logbook on the status entity)."""
        now = dt_util.now()
        entry = {
            "at": now.isoformat(timespec="seconds"),
            "action": action,
            "entity": entity,
            "value": None if value is None else str(value),
            "current": None if current is None else str(current),
            "reason": reason,
            "verified": verified,
        }
        if not always and action == "would_set":
            key = f"{entity}={value}"
            last = self._last_logged.get(entity)
            if last and last[0] == key and now - last[1] < _LOG_REPEAT:
                return
            self._last_logged[entity] = (key, now)
        self.log.appendleft(entry)
        self._save()  # 1.0.9: the log is stored (delayed, coalesced write)
        _LOGGER.debug("Smart Pool decision: %s", entry)
        status_entity = er.async_get(self.hass).async_get_entity_id("sensor", DOMAIN, UID_STATUS)
        if status_entity and self.hass.services.has_service("logbook", "log"):
            text = f"{action}: {entity + ' → ' + str(value) if entity else (value or '')} ({reason})"
            self.hass.async_create_task(
                self.hass.services.async_call(
                    "logbook", "log",
                    {"name": "Smart Pool", "message": text[:250], "entity_id": status_entity, "domain": DOMAIN},
                    blocking=False,
                )
            )

    async def _notify(self, key: str, title: str, message: str, high: bool = False) -> None:
        """Persistent notification + optional notify service. One per episode (`key`)."""
        if key in self._notified:
            return
        self._notified.add(key)
        self._log("notify", "", title, "", message, always=True)
        await self.hass.services.async_call(
            "persistent_notification", "create",
            {"title": title, "message": message, "notification_id": f"{DOMAIN}_{key}"},
            blocking=False,
        )
        service = str(self.cfg.get(CONF_NOTIFY_SERVICE) or "").strip()
        if "." not in service:
            return
        domain, name = service.split(".", 1)
        payload: dict[str, Any] = {"title": title, "message": message}
        if high:
            payload["data"] = {"priority": "high", "ttl": 0, "push": {"interruption-level": "time-sensitive"}}
        try:
            await self.hass.services.async_call(domain, name, payload, blocking=True)
        except Exception:  # noqa: BLE001 - not every notify service accepts `data`
            payload.pop("data", None)
            try:
                await self.hass.services.async_call(domain, name, payload, blocking=True)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Smart Pool: notify via %s failed: %s", service, err)

    async def _resolve(self, key: str, title: str, message: str) -> None:
        if key not in self._notified:
            return
        self._notified.discard(key)
        await self.hass.services.async_call(
            "persistent_notification", "dismiss", {"notification_id": f"{DOMAIN}_{key}"}, blocking=False
        )
        self._log("resolved", "", title, "", message, always=True)

    # ----------------------------------------------------------------- run
    async def _async_run(self) -> None:
        async with self._lock:
            while True:
                self._rerun = False
                try:
                    await self._async_evaluate()
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Smart Pool: evaluation failed")
                if not self._rerun:
                    break

    async def _async_evaluate(self) -> None:  # noqa: C901
        now = dt_util.now()
        cfg = self._lc
        self._account_runtime(now)
        if self.season is None:
            self.season = DEFAULT_SEASON

        # trusted pool temperature: only while the pump has been running a few minutes
        settle = timedelta(minutes=int(self.cfg[CONF_POOL_TEMP_SETTLE_MIN]))
        if self._running_since is not None and now - self._running_since >= settle:
            temp = _float(self._value(self._e(CONF_POOL_TEMP_SENSOR)))
            if temp is not None:
                self.water_temp, self.water_temp_at = temp, now

        if self.hold_until is not None and now >= self.hold_until:
            self.hold_until = None
            self._log("hold_end", "", "", "", "manual hold expired → automatic", always=True)

        outdoor, source, skipped, outdoor_raw, outdoor_offset = self._outdoor(now)
        schedule, speeds = self._active_schedule()
        mode = self._value(self._e(CONF_PUMP_MODE_SELECT))
        switch_val = self._value(self._e(CONF_PUMP_SWITCH))
        pool_available = all(self._value(e) is not None for e in self._hw_control_entities)
        # 1.0.9: no schedule validation/repair while the pool's schedule entities are not
        # loaded/available or HA has not fully started ("pool not available" = waiting_unavailable)
        schedule_readable = self._started and not any(self._unavailable(e) for e in self._schedule_entities)
        running_val = self._value(self._e(CONF_PUMP_RUNNING_SENSOR))
        pv_val = self._value(self._e(CONF_SOLAR_EXCESS_SENSOR))

        inputs = L.LogicInputs(
            now=now,
            season=self.season,
            outdoor_temp=outdoor,
            water_temp=self.water_temp,
            runtime_today=self.runtime_today,
            pv_active=str(pv_val).lower() in ("on", "true", "1"),
            heating_enabled=self.heating_enabled,
            hold_active=self.hold_active,
            prev_frost_level=self.frost_level,
            heat_active=self.heat_active,
            heat_changed_at=self.heat_changed_at,
            active_schedule=schedule,
            active_speeds=speeds,
            current_mode=mode,
            current_switch=None if switch_val is None else switch_val == "on",
            pump_running=None if running_val is None else running_val == "on",
            pool_available=pool_available,
            last_threshold_rewrite_day=self.last_threshold_rewrite_day,
            last_structure_rewrite_day=self.last_structure_rewrite_day,
            force_schedule=self.force_schedule,
            active_raw=self._raw_schedule(),
            schedule_readable=schedule_readable,
            frost_exit_since=self.frost_exit_since,
            # 1.0.10: never lower a (restored) frost level before HA has fully started or
            # while the pool is not available; frost entry is always possible
            frost_exit_allowed=self._started and pool_available,
            outdoor_raw=outdoor_raw,
            outdoor_offset=outdoor_offset,
        )
        d = L.decide(inputs, cfg)
        prev_status = self.status
        if self.force_schedule or d.frost_level != self.frost_level:
            # state change (season select, frost entry/exit) → every write kind starts again
            cleared = self.backoff.reset_all()
            if cleared:
                self._log("retry_reset", "", ", ".join(cleared), "",
                          "state change → retry counters reset", always=True)
        self.decision = d
        self.status = d.status
        self.frost_level = d.frost_level
        self.frost_exit_since = d.frost_exit_since
        if self.season == SEASON_SUMMER:
            self.heat_active, self.heat_changed_at = d.heat_active, d.heat_changed_at
        else:
            self.heat_active = False

        if prev_status != d.status:
            self._log("state", "", d.status, prev_status, d.reason, always=True)
        if d.frost_overrides_hold:
            self._log("frost_override", self._e(CONF_PUMP_SWITCH), "on", switch_val, d.reason, always=True)
        if d.schedule_problems:
            key = "schedule_problem"
            if key not in self._notified:
                self._notified.add(key)
                self._log("schedule_problem", "", "; ".join(d.schedule_problems), "", "pool schedule is invalid", always=True)
        elif schedule_readable:
            self._notified.discard("schedule_problem")

        # --- notifications: outdoor source, pool offline during frost
        if outdoor is None:
            await self._notify("no_source", "Smart Pool: no outdoor temperature",
                               "No valid outdoor temperature source (" + "; ".join(skipped) + "). "
                               "Frost protection runs the pump continuously.", high=True)
        else:
            await self._resolve("no_source", "outdoor temperature", f"source {source} valid again")
        if not pool_available:
            self._pool_unavailable_since = self._pool_unavailable_since or now
            if d.frost_level != L.FROST_NONE and now - self._pool_unavailable_since >= self._verify_window:
                await self._notify("offline_frost", "Smart Pool: pool controller offline during frost",
                                   f"The Vistapool entities have been unavailable since "
                                   f"{self._pool_unavailable_since.strftime('%H:%M')} while frost protection is needed.",
                                   high=True)
        else:
            self._pool_unavailable_since = None
            await self._resolve("offline_frost", "pool controller", "Vistapool entities available again")

        # --- writes
        if self._started:
            await self._apply(d, now)
            await self._verify(d, now)
            await self._check_pump(d, now)
        self.force_schedule = False

        self._own.prune(now, self._verify_window)
        self._update_status_attrs(d, now, outdoor, source, skipped, schedule, speeds, pool_available)
        self._save_if_changed(now)
        self._publish()

    # -------------------------------------------------------------- writing
    def _desired_writes(self, d: L.Decision) -> list[tuple[str, str, str]]:
        """(entity_id, kind, value) in write order: schedule times, speeds, heat target, mode, speed, switch.

        The order of the schedule times is decided by `_write_schedule` (no overlapping
        intermediate schedule); speeds come after the times.
        """
        out: list[tuple[str, str, str]] = []
        if d.schedule is not None and d.schedule_speed:
            # already in pool slot order with 1-minute fillers (decide → schedule_for_pool, 1.0.5/1.0.6)
            for i, (start, end) in enumerate(d.schedule):
                out.append((self._e(CONF_INTERVAL_STARTS[i]), "time", L.fmt_time(start)))
                out.append((self._e(CONF_INTERVAL_ENDS[i]), "time", L.fmt_time(end)))
            for i in range(len(d.schedule)):
                out.append((self._e(CONF_INTERVAL_SPEEDS[i]), "select", d.schedule_speed))
        if d.heat_target is not None:
            out.append((self._e(CONF_HEAT_TARGET_NUMBER), "number", str(float(d.heat_target))))
        if d.mode:
            out.append((self._e(CONF_PUMP_MODE_SELECT), "select", d.mode))
        if d.speed:
            out.append((self._e(CONF_PUMP_SPEED_SELECT), "select", d.speed))
        if d.switch is not None:
            out.append((self._e(CONF_PUMP_SWITCH), "switch", "on" if d.switch else "off"))
        return [w for w in out if w[0]]

    def _write_key(self, entity_id: str) -> str:
        """Write kind for the retry backoff."""
        if entity_id in self._schedule_entities:
            return "schedule"
        if entity_id == self._e(CONF_PUMP_MODE_SELECT):
            return "mode"
        if entity_id == self._e(CONF_PUMP_SWITCH):
            return "switch"
        if entity_id == self._e(CONF_PUMP_SPEED_SELECT):
            return "speed"
        if entity_id == self._e(CONF_HEAT_TARGET_NUMBER):
            return "heat_target"
        return entity_id

    def _desired_values(self, d: L.Decision) -> dict[str, str]:
        """Values the current decision wants (re-applies only write these, 1.0.7).

        Schedule entities: the season plan in pool slot order (also while no rewrite is
        needed); the others: only what the decision writes (None = not wanted now).
        """
        out = {e: v for e, _k, v in self._desired_writes(d)}
        if d.pool_slots and d.planned_speed:
            for i, (start, end) in enumerate(d.pool_slots[:3]):
                for key, val in ((CONF_INTERVAL_STARTS[i], L.fmt_time(start)), (CONF_INTERVAL_ENDS[i], L.fmt_time(end)),
                                 (CONF_INTERVAL_SPEEDS[i], d.planned_speed)):
                    if self._e(key):
                        out.setdefault(self._e(key), val)
        return out

    def _backoff_allows(self, key: str, d: L.Decision, now: datetime) -> bool:
        return write_allowed(self.backoff, key, d.frost_level != L.FROST_NONE, now)

    async def _attempt_failed(self, key: str, d: L.Decision, now: datetime, details: str) -> None:
        """Record a failed attempt in the backoff, log the next retry or give up for today (notify once)."""
        if d.frost_level != L.FROST_NONE and key in FROST_EXEMPT_KEYS:
            # frost: retried on every check as before (no backoff); notify as before
            self._notified.discard("verify_failed")
            await self._notify("verify_failed", "Smart Pool: pool settings not applied",
                               f"The pool does not keep the written values (after one re-apply): {details}")
            return
        failures, nxt = self.backoff.failed(key, now)
        if nxt is not None:
            self._log("retry_scheduled", key, nxt.strftime("%H:%M"), str(failures),
                      f"attempt {failures}/{self.backoff.max_attempts} failed → next attempt at {nxt.strftime('%H:%M')}",
                      always=True)
            return
        self._log("retry_exhausted", key, "", str(failures),
                  f"{failures} attempts failed today → no further {key} write until tomorrow (or a state change)",
                  always=True)
        await self._notify(f"retry_exhausted_{key}_{now.date().isoformat()}",
                           f"Smart Pool: {key} not applied today",
                           f"The pool did not keep the {key} write after {failures} attempts today: {details}. "
                           "No further attempt until tomorrow or a state change (season, frost).")

    @staticmethod
    def _kind(entity_id: str) -> str:
        domain = entity_id.split(".")[0]
        return domain if domain in ("time", "select", "number") else "switch"

    async def _write(self, entity_id: str, kind: str, value: str, now: datetime, why: str = "") -> bool:
        ctx = Context()
        current = self._value(entity_id)
        # 1.0.8: register the write as ours BEFORE the service call; the Vistapool entity
        # writes its optimistic state during the call (live 2026-12-11 16:33:15)
        self._own.record(entity_id, value, ctx.id, now)
        try:
            if kind == "time":
                await self.hass.services.async_call("time", "set_value", {"entity_id": entity_id, "time": value},
                                                    blocking=True, context=ctx)
            elif kind == "select":
                await self.hass.services.async_call("select", "select_option",
                                                    {"entity_id": entity_id, "option": value}, blocking=True, context=ctx)
            elif kind == "number":
                await self.hass.services.async_call("number", "set_value", {"entity_id": entity_id, "value": float(value)},
                                                    blocking=True, context=ctx)
            elif kind == "switch":
                await self.hass.services.async_call(entity_id.split(".")[0], "turn_on" if value == "on" else "turn_off",
                                                    {"entity_id": entity_id}, blocking=True, context=ctx)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Smart Pool: writing %s = %s failed: %s", entity_id, value, err)
            self._own.forget(entity_id, value, ctx.id, now)
            self._log("write_failed", entity_id, value, current, str(err), always=True)
            return False
        if kind == "switch" and value == "on":
            self._switch_on_at = now
        if self.detailed_log and why:
            self._log("set", entity_id, value, current, why, always=True)
        return True

    def _schedule_slot(self, entity_id: str) -> Optional[tuple[int, str]]:
        for i in range(3):
            if entity_id == self._e(CONF_INTERVAL_STARTS[i]):
                return i, "start"
            if entity_id == self._e(CONF_INTERVAL_ENDS[i]):
                return i, "end"
        return None

    async def _write_schedule(self, targets: dict[str, str], now: datetime, why: str) -> dict[str, str]:
        """Write schedule times so the pool never sees overlapping intervals.

        `targets`: time entity -> 'HH:MM:SS'. Returns the entities written (final values).
        """
        raw: list[tuple[Optional[int], Optional[int]]] = []
        desired: list[L.Interval] = []
        for i in range(3):
            cur_s = L.parse_hhmm(self._value(self._e(CONF_INTERVAL_STARTS[i])))
            cur_e = L.parse_hhmm(self._value(self._e(CONF_INTERVAL_ENDS[i])))
            raw.append((cur_s, cur_e))
            want_s = targets.get(self._e(CONF_INTERVAL_STARTS[i]))
            want_e = targets.get(self._e(CONF_INTERVAL_ENDS[i]))
            desired.append((
                L.parse_hhmm(want_s) if want_s else (cur_s if cur_s is not None else 0),
                L.parse_hhmm(want_e) if want_e else (cur_e if cur_e is not None else 0),
            ))
        current = [(a, b) if a is not None and b is not None else None for a, b in raw]
        plan = L.plan_schedule_writes(current, desired, raw)
        steps: list[tuple[str, str]] = []
        if plan is None:
            self._log("schedule_order", "", "plain order", "", "no write order without overlapping intervals found",
                      always=True)
            steps = list(targets.items())
        else:
            for slot, fld, minutes in plan:
                key = CONF_INTERVAL_STARTS[slot] if fld == "start" else CONF_INTERVAL_ENDS[slot]
                steps.append((self._e(key), L.fmt_time(minutes)))
            if self.detailed_log:
                self._log("schedule_order", "", " → ".join(f"{e.split('.', 1)[1]}={v[:5]}" for e, v in steps), "",
                          "write order without overlapping intervals", always=True)
        final: dict[str, str] = dict(targets)
        for i, (start, end) in enumerate(desired):
            final.setdefault(self._e(CONF_INTERVAL_STARTS[i]), L.fmt_time(start))
            final.setdefault(self._e(CONF_INTERVAL_ENDS[i]), L.fmt_time(end))
        written: dict[str, str] = {}
        for idx, (entity_id, value) in enumerate(steps):
            if idx:
                await asyncio.sleep(_SCHEDULE_WRITE_PAUSE_S)
            if not await self._write(entity_id, "time", value, now, why):
                break  # do not continue from an unknown intermediate state
            written[entity_id] = final.get(entity_id, value)  # verify the final value of every touched entity
        return written

    async def _apply(self, d: L.Decision, now: datetime) -> None:
        in_flight = entities_in(self._pending)
        why = d.reason + (f"; schedule: {d.schedule_reason}" if d.schedule_reason else "")
        todo: list[tuple[str, str, str, Optional[str]]] = []
        schedule_ents = set(self._schedule_entities)
        for entity_id, kind, value in self._desired_writes(d):
            current = self._value(entity_id)
            if current is not None and values_equal(value, current):
                continue
            if self.test_mode:
                self._log("would_set", entity_id, value, current, why)
                continue
            if entity_id in in_flight:
                continue  # wait for read-back, no write storms
            if current is None and not (kind == "time" and entity_id in schedule_ents
                                        and not self._unavailable(entity_id)):
                continue  # wait for availability; an 'unknown' interval time is overwritten (repair)
            todo.append((entity_id, kind, value, current))

        # 1.0.7: retry backoff per write kind instead of a day-long suspension (frost never delayed)
        today = now.date().isoformat()
        waiting: dict[str, Optional[datetime]] = {}
        for w in todo:
            key = self._write_key(w[0])
            if not self._backoff_allows(key, d, now):
                waiting[key] = self.backoff.next_at(key, now)
        if waiting:
            todo = [w for w in todo if self._write_key(w[0]) not in waiting]
            for key, nxt in waiting.items():
                tag = f"retry_wait_{key}_{nxt.isoformat() if nxt else today}"
                if tag not in self._notified:
                    self._notified.add(tag)
                    self._log("retry_wait", key, nxt.strftime("%H:%M") if nxt else "tomorrow", "",
                              f"previous {key} write failed → next attempt "
                              + (f"at {nxt.strftime('%H:%M')}" if nxt else "tomorrow (attempts used up)"),
                              always=True)
        sched = [w for w in todo if w[0] in schedule_ents]
        if sched and any(e in in_flight or self._unavailable(e) for e in schedule_ents):
            # never write part of a schedule while other parts are unavailable or still verifying
            todo = [w for w in todo if w[0] not in schedule_ents]
            sched = []

        previous = {e: cur for e, _k, _v, cur in todo}
        # 1.0.8: every entity of this batch counts as in flight from the start of the batch,
        # not only after its PendingVerify is appended (live 2026-12-11 16:33:15 false hold)
        self._writing = {e for e, _k, _v, _c in todo}
        if any(k == "time" for _e, k, _v, _c in sched):
            self._writing |= schedule_ents  # the safe write order may touch other slots
        try:
            batch: dict[str, str] = {}
            times = {e: v for e, k, v, _c in sched if k == "time"}
            if times:
                batch.update(await self._write_schedule(times, now, why))
            failed_keys: set[str] = set()
            if times and not all(e in batch for e in times):
                failed_keys.add("schedule")
            for entity_id, kind, value, _current in todo:
                if kind == "time" and entity_id in schedule_ents:
                    continue
                if entity_id in schedule_ents and times and not all(e in batch for e in times):
                    continue  # times were not all written → do not change the speeds now
                if await self._write(entity_id, kind, value, now, why):
                    batch[entity_id] = value
                else:
                    failed_keys.add(self._write_key(entity_id))
            for key in failed_keys:
                await self._attempt_failed(key, d, now, "write error (see decision log)")
            if batch:
                # a new write replaces the late-revert watch of the same entities
                self._pending = [p for p in self._pending if p.verified_at is None or not set(p.written) & set(batch)]
                tags: set[str] = set()
                if any(e in batch for e in schedule_ents):
                    # 1.0.7: the once-per-day markers are set when the rewrite is verified, so a
                    # failed rewrite is retried by the backoff
                    if d.schedule_by_threshold:
                        tags.add("threshold")
                    if d.schedule_by_structure:
                        tags.add("structure")
                    if d.schedule_repair:
                        self._log("schedule_repair", "", "", "",
                                  "pool schedule is invalid (" + "; ".join(d.schedule_problems) + ") → repair write",
                                  always=True)
                label = ", ".join(f"{e.split('.', 1)[1]}={v}" for e, v in batch.items())
                self._pending.append(PendingVerify(written=batch, written_at=now, label=label,
                                                   previous={e: previous.get(e) for e in batch}, tags=tags))
                # check back when the settle time is over; state reports also trigger a run
                self.request_run(delay=float(self.cfg[CONF_VERIFY_SETTLE_S]) + 1)
        finally:
            self._writing = set()

    async def _rewrite(self, p: PendingVerify, ents: list[str], now: datetime, why: str) -> None:
        """Write the given entities of a batch once more (schedule times in safe order)."""
        schedule_ents = set(self._schedule_entities)
        times = {e: p.written[e] for e in p.written if e in schedule_ents and self._kind(e) == "time"
                 and (e in ents or not values_equal(p.written[e], self._value(e)))}
        self._writing = set(ents) | set(times) | (schedule_ents if times else set())
        try:
            if times:
                await self._write_schedule(times, now, why)
            for e in ents:
                if e in times or values_equal(p.written[e], self._value(e)):
                    continue
                await self._write(e, self._kind(e), p.written[e], now, why)
        finally:
            self._writing = set()

    def _still_wanted(self, p: PendingVerify, ents: list[str], desired: dict[str, str]) -> list[str]:
        """Entities of a batch the current decision still wants with the same value (1.0.7)."""
        return [e for e in ents if e in desired and values_equal(p.written[e], desired[e])]

    async def _verify(self, d: L.Decision, now: datetime) -> None:
        if not self._pending:
            return
        desired = self._desired_values(d)
        reapply_after = timedelta(seconds=int(self.cfg[CONF_REAPPLY_AFTER_S]))
        settle = timedelta(seconds=int(self.cfg[CONF_VERIFY_SETTLE_S]))
        timeout = self._verify_window
        still: list[PendingVerify] = []
        for p in self._pending:
            states = {e: self._value(e) for e in p.written}
            action, ents = p.update(now, states, reapply_after, timeout, settle)
            if p.verified_at is not None and action != "reverted":
                # verified earlier: only watched for a late revert for one more settle time
                # (a revert is decided only after it has been stable for `settle`, so watch 2 × settle)
                if action in ("verified", "wait") and now - p.verified_at < max(2 * settle, timedelta(seconds=60)):
                    still.append(p)
                continue
            if action == "wait":
                still.append(p)
                continue
            if action == "reapply":
                wanted = self._still_wanted(p, ents, desired)
                if not wanted:
                    self._log("reapply_skipped", ", ".join(ents), "", "",
                              f"read-back differs, but the current decision no longer wants these values ({p.label})",
                              always=True)
                    continue
                await self._rewrite(p, wanted, now, f"re-apply ({p.label})")
                self._log("reapply", ", ".join(wanted), "", "", f"read-back differs, re-applied once ({p.label})",
                          verified=False, always=True)
                still.append(p)
                continue
            if action == "reverted":
                details = ", ".join(
                    f"{e}: wrote {p.written[e]}, pool reports {states.get(e)} again" for e in ents)
                self.stats.add({
                    "at": now.isoformat(timespec="seconds"),
                    "written": p.label,
                    "unavailable_s": round(p.unavailable_s(now), 1),
                    "verified_s": None,
                    "result": "reverted",
                }, now)
                self._log("verify_failed", ", ".join(ents), "", "",
                          f"pool reverted the write after {(now - p.written_at).total_seconds():.0f} s: {details}",
                          verified=False, always=True)
                wanted = self._still_wanted(p, list(p.written), desired)
                if not wanted:
                    self._log("reapply_skipped", ", ".join(ents), "", "",
                              f"pool reverted, but the current decision no longer wants these values ({p.label})",
                              always=True)
                    continue
                if not p.reapplied:
                    p.written = {e: p.written[e] for e in wanted}  # only what the decision still wants
                    await self._rewrite(p, wanted, now, f"re-apply after revert ({p.label})")
                    p.restart(now)
                    self._log("reapply", ", ".join(p.written), "", "", f"pool reverted, re-applied once ({p.label})",
                              verified=False, always=True)
                    self.request_run(delay=float(settle.total_seconds()) + 1)
                    still.append(p)
                    continue
                action = "failed"
            event = {
                "at": now.isoformat(timespec="seconds"),
                "written": p.label,
                "unavailable_s": round(p.unavailable_s(now), 1),
                "verified_s": round(p.elapsed_s(now), 1) if action == "verified" else None,
                "result": action,
            }
            self.stats.add(event, now)
            if action == "verified":
                self._log("verified", "", p.label, "",
                          f"read-back OK after {event['verified_s']:.0f} s (settle {settle.total_seconds():.0f} s, "
                          f"unavailable {event['unavailable_s']:.0f} s)",
                          verified=True, always=True)
                p.verified_at = now
                today = now.date().isoformat()
                if "threshold" in p.tags:
                    self.last_threshold_rewrite_day = today  # max. one threshold rewrite per day, no loop
                if "structure" in p.tags:
                    self.last_structure_rewrite_day = today  # max. one structure rewrite per day, no loop
                for key in sorted({self._write_key(e) for e in p.written}):
                    if self.backoff.succeeded(key):
                        self._log("retry_reset", key, "", "", f"{key} write verified → retry counter reset",
                                  always=True)
                still.append(p)
                self.request_run(delay=max(settle.total_seconds(), 60.0) + 1)
            else:
                details = ", ".join(f"{e}: wrote {p.written[e]}, reads {states.get(e)}" for e in ents)
                self._log("verify_failed", ", ".join(ents), "", "", details, verified=False, always=True)
                for key in sorted({self._write_key(e) for e in (ents or list(p.written))}):
                    await self._attempt_failed(key, d, now, details)
        self._pending = still

    async def _check_pump(self, d: L.Decision, now: datetime) -> None:
        """Critical: in frost (or after we switched it on) the pump must draw power."""
        min_w = float(self.cfg[CONF_PUMP_MIN_POWER_W])
        verify_s = int(self.cfg[CONF_PUMP_VERIFY_S])
        self.pump_power = _float(self._value(self._e(CONF_PUMP_POWER_SENSOR)))
        self.pump_verified = self.pump_power is not None and self.pump_power >= min_w
        frost = d.frost_level != L.FROST_NONE
        recent_on = self._switch_on_at is not None and now - self._switch_on_at < _SWITCH_ON_EXPECT
        self.pump_expected = frost or recent_on
        if self.pump_verified or not self.pump_expected:
            if self.pump_verified and "pump_not_running" in self._notified:
                await self._resolve("pump_not_running", "pump", f"pump draws {self.pump_power:.0f} W again")
            self._pump_check_started, self._pump_check_stage = None, 0
            return
        if self._pump_check_started is None:
            self._pump_check_started, self._pump_check_stage = now, 1
            self.request_run(delay=verify_s + 1)
            return
        if (now - self._pump_check_started).total_seconds() < verify_s:
            return
        power_txt = "unknown" if self.pump_power is None else f"{self.pump_power:.0f} W"
        if self._pump_check_stage >= 2:
            await self._notify(
                "pump_not_running", "Smart Pool: PUMP NOT RUNNING",
                f"The pool pump should run ({d.reason}) but draws {power_txt} (< {min_w:.0f} W)."
                + (" Test mode is on: the integration does not switch the pump." if self.test_mode else
                   " Retrying every minute."),
                high=not self.test_mode,
            )
        if not self.test_mode:
            self._writing = {e for e in (self._e(CONF_PUMP_MODE_SELECT), self._e(CONF_PUMP_SWITCH)) if e}
            try:
                await self._write(self._e(CONF_PUMP_MODE_SELECT), "select", MODE_MANUAL, now)
                await self._write(self._e(CONF_PUMP_SWITCH), "switch", "on", now)
            finally:
                self._writing = set()
            self._log("pump_reapply", self._e(CONF_PUMP_SWITCH), "on", power_txt,
                      f"pump draws {power_txt} < {min_w:.0f} W after {verify_s} s → re-applied", verified=False,
                      always=True)
        self._pump_check_stage += 1
        self._pump_check_started = now
        self.request_run(delay=verify_s + 1)

    # -------------------------------------------------------------- output
    def _update_status_attrs(self, d: L.Decision, now: datetime, outdoor: Optional[float], source: Optional[str],
                             skipped: list[str], schedule: list, speeds: list, pool_available: bool) -> None:
        def fmt(iv: Optional[L.Interval], speed: Optional[str] = None) -> str:
            if iv is None:
                return "invalid"
            if L.length(iv) == 0:
                return "unused"
            text = f"{L.fmt_time(iv[0])[:5]}-{L.fmt_time(iv[1])[:5]}"
            return f"{text} {speed}" if speed else text

        minute = now.hour * 60 + now.minute
        boundaries = sorted({m for iv in schedule if iv and L.length(iv) for m in iv})
        next_change = None
        if boundaries:
            later = [m for m in boundaries if m > minute]
            nxt = later[0] if later else boundaries[0]
            day = now.date() if later else now.date() + timedelta(days=1)
            next_change = dt_util.start_of_local_day(day) + timedelta(minutes=nxt)
        self.status_attrs = {
            "season": self.season,
            "reason": d.reason,
            "test_mode": self.test_mode,
            "target_runtime": d.target_runtime,
            "actual_runtime": round(self.runtime_today, 1),
            "active_schedule": [fmt(iv, sp) for iv, sp in zip(schedule, speeds)],
            "planned_schedule": [fmt(iv) for iv in d.planned_schedule],
            "schedule_matches": d.schedule_matches,
            "schedule_problems": d.schedule_problems,
            "next_schedule_change": _iso(next_change),
            "outdoor_temp": outdoor,
            "outdoor_source": source,
            "outdoor_skipped": skipped,
            "water_temp": self.water_temp,
            "water_temp_at": _iso(self.water_temp_at),
            "frost_level": d.frost_level,
            "heating": self.heat_active,
            "max_runtime_reached": d.max_runtime_reached,
            "manual_hold_until": _iso(self.hold_until) if self.hold_active else None,
            "pool_available": pool_available,
            "pending_verifications": [p.label for p in self._pending if p.verified_at is None],
            "retry": self.backoff.status(now),
        }

    def backwash_attrs(self) -> tuple[Optional[str], dict[str, Any]]:
        summer = self.season == SEASON_SUMMER
        interval = int(self.cfg[CONF_BACKWASH_INTERVAL_SUMMER_DAYS if summer else CONF_BACKWASH_INTERVAL_WINTER_DAYS])
        remaining = None
        if self.last_backwash_date:
            try:
                days = (dt_util.now().date() - date.fromisoformat(self.last_backwash_date)).days
                remaining = interval - days
            except ValueError:
                remaining = None
        state = None if remaining is None else ("due" if remaining <= 0 else "ok")
        return state, {
            "days_remaining": remaining,
            "interval_days": interval,
            "last_backwash_date": self.last_backwash_date,
        }

    @callback
    def _publish(self) -> None:
        """One entity update per run (P5)."""
        async_dispatcher_send(self.hass, self.signal)
