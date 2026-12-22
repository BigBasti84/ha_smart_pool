"""Home Assistant glue for Smart Pool Pump.

Collects inputs from HA states, calls logic.decide(), writes the result to the
Vistapool entities (only values that differ), verifies the read-back after the
pool has been unavailable, detects manual changes and keeps the decision log.

`SmartPoolController` keeps the lifecycle (setup/unload, triggers, store, settings)
and runs the evaluation; the parts live in their own modules (since 1.0.11):

- pool_state.py     reading the pool entities, inputs of one evaluation
- writer.py         write batch, schedule write order, retry backoff bookkeeping
- verification.py   read-back verification, re-apply, pump power check
- manual.py         manual-change detection and the manual hold
- notifications.py  decision log, logbook, notifications
- pricing.py        price plans: prices, PV forecast, plan in effect (1.1.0)
- savings.py        measured savings of the price plan (1.2.0)
- status.py         status attributes, backwash reminder, entity update signal
"""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, State, callback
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
    CONF_HEAT_TARGET_NUMBER,
    CONF_POOL_TEMP_SENSOR,
    CONF_POOL_TEMP_SETTLE_MIN,
    CONF_PUMP_MIN_POWER_W,
    CONF_PUMP_POWER_SENSOR,
    CONF_PUMP_RUNNING_SENSOR,
    CONF_PUMP_SWITCH,
    CONF_RETRY_DELAY_INVALID_MIN,
    CONF_RETRY_DELAY_MIN,
    CONF_RETRY_MAX_ATTEMPTS,
    CONF_SOLAR_EXCESS_SENSOR,
    CONF_UPDATE_INTERVAL_MIN,
    DEFAULT_SEASON,
    DEFAULTS,
    DOMAIN,
    SEASON_OPTIONS,
    SEASON_SUMMER,
    SIGNAL_UPDATE,
)
from .manual import ManualChangeMixin
from .notifications import NotificationsMixin
from .pool_state import PoolReadings, PoolStateMixin
from .pricing import PLAN_ACTIVE_MINUTE, PLAN_DEADLINE_MINUTE, PricePlanMixin
from .savings import SavingsMixin
from .status import StatusMixin
from .tracking import (
    LOG_SIZE,
    OwnWrites,
    PendingVerify,
    RetryBackoff,
    SaveGate,
    UnavailabilityStats,
    crossed_threshold,
    restore_log,
)
from .util import LOGGER as _LOGGER, iso as _iso, parse_dt as _parse_dt, to_float as _float
from .verification import VerificationMixin
from .writer import WriterMixin

STORE_VERSION = 1


class SmartPoolController(
    PoolStateMixin, PricePlanMixin, SavingsMixin, NotificationsMixin, ManualChangeMixin, WriterMixin,
    VerificationMixin, StatusMixin
):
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
        self._startup_at: Optional[datetime] = None  # 1.0.12: set up during an HA start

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
        self._init_pricing()  # 1.1.0
        self._init_savings()  # 1.2.0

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
            fast_delay=timedelta(minutes=max(1, int(self.cfg.get(CONF_RETRY_DELAY_INVALID_MIN) or 5))),
        )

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
        for minute in (PLAN_ACTIVE_MINUTE, PLAN_DEADLINE_MINUTE):  # 1.1.0: price plan of the new day / fallback
            self._unsubs.append(async_track_time_change(hass, self._on_midnight, hour=0, minute=minute, second=5))

        # P13: no writes before HA has fully started.
        if hass.is_running:
            self._started = True
        else:
            # 1.0.12: start of the startup grace period for frost entry (fallback sensor only)
            self._startup_at = dt_util.now()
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
        self._account_savings(dt_util.now())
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
        self._load_pricing(data)
        self._load_savings(data, dt_util.now())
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
            "price_optimization": self.price_optimization,
            "price_plans": self.price_plans,
            "price_fallback_day": self.price_fallback_day,
            "price_savings": self.savings.to_dict(),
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
        self._account_savings(dt_util.now())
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
            self._account_savings(now)
            self._savings_run = None
            self._save()  # 1.0.9: runtime is persisted at pump stop
        self.request_run(delay=5)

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
            self._price_next_try.clear()  # 1.1.0: plan again for the new season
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

    def backwash_done(self) -> None:
        self.last_backwash_date = dt_util.now().date().isoformat()
        self._save()
        self._publish()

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

    async def _async_evaluate(self) -> None:
        now = dt_util.now()
        self._account_runtime(now)
        self._account_savings(now)
        if self.season is None:
            self.season = DEFAULT_SEASON
        self._trust_water_temp(now)
        self._expire_hold(now)

        readings = self._read_pool(now)
        d = L.decide(self._logic_inputs(now, readings), self._lc)
        self._adopt_decision(d, readings)
        self._watch_savings(d, readings.mode, readings.running_val, now)
        # --- notifications: outdoor source, pool offline during frost
        await self._notify_conditions(d, now, readings)

        # --- writes
        if self._started:
            await self._apply(d, now)
            await self._verify(d, now)
            await self._check_pump(d, now)
        self.force_schedule = False
        self._schedule_price_update(now)

        self._own.prune(now, self._verify_window)
        self._update_status_attrs(d, now, readings.outdoor, readings.source, readings.skipped,
                                  readings.schedule, readings.speeds, readings.pool_available)
        self._save_if_changed(now)
        self._publish()

    def _trust_water_temp(self, now: datetime) -> None:
        """Trusted pool temperature: only while the pump has been running a few minutes."""
        settle = timedelta(minutes=int(self.cfg[CONF_POOL_TEMP_SETTLE_MIN]))
        if self._running_since is not None and now - self._running_since >= settle:
            temp = _float(self._value(self._e(CONF_POOL_TEMP_SENSOR)))
            if temp is not None:
                self.water_temp, self.water_temp_at = temp, now

    def _adopt_decision(self, d: L.Decision, readings: PoolReadings) -> None:
        """Take over the decision as the controller's state and log what changed."""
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
            self._log("frost_override", self._e(CONF_PUMP_SWITCH), "on", readings.switch_val, d.reason, always=True)
        self._log_schedule_problems(d, readings.schedule_readable)
