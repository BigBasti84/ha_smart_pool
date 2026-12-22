"""Price plans: fetch Tibber prices and the PV forecast, compute, store and report (1.1.0).

The plan of day D is computed once, as soon as D's prices exist (about 13:00 the day
before), and takes effect at 00:05 of D. The work runs in its own background task, so a
slow price service never delays an evaluation (frost protection).
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any, Optional

from homeassistant.util import dt as dt_util

from . import logic as L, price_plan as P
from .const import CONF_PUMP_MIN_POWER_W, CONF_PV_FREE_POWER_W, DOMAIN, SEASON_SUMMER
from .util import LOGGER, to_float

PLAN_ACTIVE_MINUTE = 5  # 00:05: the plan of the new day replaces the one of the day before
PLAN_DEADLINE_MINUTE = 25  # 00:25: no plan for today by now → fixed schedule for the day
_FETCH_FROM_HOUR = 12  # prices of the next day are published about 13:00
_RETRY = timedelta(minutes=10)
_RETRY_NIGHT = timedelta(minutes=5)
_FETCH_TIMEOUT_S = 20

SOURCE_TIBBER = "tibber"
SOURCE_TIBBER_PV = "tibber+pv"
SOURCE_FALLBACK = "fallback"


def _times(blocks: Any) -> list[str]:
    return [f"{L.fmt_time(a)[:5]}-{L.fmt_time(b)[:5]}" for a, b in sorted(map(tuple, blocks)) if a != b]


def _local(value: Any) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
    return parsed.astimezone(dt_util.DEFAULT_TIME_ZONE)


class PricePlanMixin:
    """Price-optimised schedule (part of `SmartPoolController`)."""

    def _init_pricing(self) -> None:
        self.price_optimization = True  # persisted
        self.price_plans: dict[str, dict[str, Any]] = {}  # persisted, day -> plan
        self.price_fallback_day: Optional[str] = None  # persisted, fallback logged for this day
        self._price_next_try: dict[str, datetime] = {}
        self._price_error: dict[str, str] = {}
        self._price_busy = False
        self._price_active: Optional[dict[str, Any]] = None  # plan used by the current evaluation
        self._running_power: Optional[float] = None  # last pump power while running

    def _load_pricing(self, data: dict[str, Any]) -> None:
        self.price_optimization = bool(data.get("price_optimization", True))
        plans = data.get("price_plans")
        self.price_plans = dict(plans) if isinstance(plans, dict) else {}
        self.price_fallback_day = data.get("price_fallback_day")

    def set_price_optimization(self, enabled: bool) -> None:
        self.price_optimization = enabled
        self._price_next_try.clear()
        self._log("price_optimization", "", "on" if enabled else "off", "", "price optimization switched", always=True)
        self._save()
        self.request_run()

    # ------------------------------------------------------- plan in effect
    def _plan_for(self, day: date) -> Optional[dict[str, Any]]:
        """Stored plan of a day, if it was made for the current season."""
        plan = self.price_plans.get(day.isoformat())
        return plan if plan and plan.get("season") == self.season else None

    def _effective_plan(self, now: datetime) -> Optional[dict[str, Any]]:
        """Plan the pool should hold now. None = the fixed schedule.

        Until 00:05 (or 00:25 while today's plan is missing) the plan of the day before
        stays, so the schedule is rewritten only once per day.
        """
        if not self.price_optimization:
            return None
        minute = now.hour * 60 + now.minute
        today = self._plan_for(now.date())
        if minute < PLAN_ACTIVE_MINUTE or (today is None and minute < PLAN_DEADLINE_MINUTE):
            return self._plan_for(now.date() - timedelta(days=1))
        return today

    def _price_inputs(self, now: datetime) -> dict[str, Any]:
        """`price_plan` / `price_note` of the logic inputs; logs the fallback once per day."""
        plan = self._price_active = self._effective_plan(now)
        if plan is not None:
            note = (f"price plan {plan['day']} ({plan['source']}): {', '.join(_times(plan['blocks']))}, "
                    f"avg {plan['avg_price_ct']} ct/kWh (fixed {plan['fixed_avg_price_ct']} ct)")
            if plan.get("shortfall"):
                note += f"; {plan['shortfall']} min of the target runtime do not fit the day window"
            return {"price_plan": [tuple(b) for b in plan["blocks"]], "price_note": note}
        if not self.price_optimization:
            return {}
        today = now.date().isoformat()
        why = self._price_error.get(today) or "none was computed before the day started"
        note = f"no price plan for {today} ({why}) → fixed schedule"
        if now.hour * 60 + now.minute >= PLAN_DEADLINE_MINUTE and self.price_fallback_day != today:
            self.price_fallback_day = today
            self._log("price_plan_fallback", "", today, "", note, always=True)
        return {"price_note": note}

    def _price_plan_attr(self, d: L.Decision, now: datetime) -> Optional[dict[str, Any]]:
        """Status attribute: the newest plan (the next day's once computed), else the fallback."""
        if not self.price_optimization:
            return None
        for day in (now.date() + timedelta(days=1), now.date()):
            plan = self._plan_for(day)
            if plan is not None:
                keys = ("day", "source", "avg_price_ct", "fixed_avg_price_ct", "saving_ct_estimate", "pv_slots")
                return {**{k: plan.get(k) for k in keys}, "blocks": _times(plan["blocks"])}
        return {"day": now.date().isoformat(), "source": SOURCE_FALLBACK, "avg_price_ct": None,
                "fixed_avg_price_ct": None, "saving_ct_estimate": None, "pv_slots": 0,
                "blocks": _times(d.planned_schedule)}

    # ------------------------------------------------------------- computing
    def _plan_key(self) -> str:
        """Options the plan depends on; a change recomputes the next day's plan."""
        c = self._lc
        return repr((c.summer_min_runtime, c.summer_max_runtime, c.refill_windows, c.winter_runtime, c.summer_window,
                     c.price_min_block, c.price_max_gap, self.cfg[CONF_PV_FREE_POWER_W]))

    def _price_days_due(self, now: datetime) -> list[date]:
        """Days whose plan is missing and should be computed now."""
        today = now.date()
        due = []
        if now.hour * 60 + now.minute < PLAN_DEADLINE_MINUTE and self._plan_for(today) is None:
            due.append(today)
        if now.hour >= _FETCH_FROM_HOUR:
            plan = self._plan_for(today + timedelta(days=1))
            if plan is None or plan.get("key") != self._plan_key():
                due.append(today + timedelta(days=1))
        return [day for day in due if now >= self._price_next_try.get(day.isoformat(), now)]

    def _schedule_price_update(self, now: datetime) -> None:
        """Start the background computation when a plan is due (called by every evaluation)."""
        if self.pump_verified:
            self._running_power = self.pump_power
        if not self.price_optimization or not self._started or self._price_busy:
            return
        if not self.hass.services.has_service("tibber", "get_prices"):
            self._price_error[now.date().isoformat()] = "action tibber.get_prices not available"
            return
        days = self._price_days_due(now)
        if not days:
            return
        self._price_busy = True
        self.entry.async_create_background_task(self.hass, self._async_update_prices(days), f"{DOMAIN}_prices")

    async def _async_update_prices(self, days: list[date]) -> None:
        today = dt_util.now().date().isoformat()
        self._price_error = {d: e for d, e in self._price_error.items() if d >= today}
        self._price_next_try = {d: t for d, t in self._price_next_try.items() if d >= today}
        try:
            for day in days:
                now = dt_util.now()
                key = day.isoformat()
                self._price_next_try[key] = now + (_RETRY_NIGHT if day == now.date() else _RETRY)
                try:
                    await self._async_compute_plan(day)
                    self._price_error.pop(key, None)
                except P.PlanError as err:
                    self._price_error[key] = str(err)
                except Exception as err:  # noqa: BLE001 - never disturb the pump control
                    self._price_error[key] = f"prices not readable: {type(err).__name__} {err}".strip()
                    LOGGER.warning("Smart Pool: price plan for %s failed: %s %s", key, type(err).__name__, err)
        finally:
            self._price_busy = False

    async def _async_compute_plan(self, day: date) -> None:
        season, key, cfg = self.season, self._plan_key(), self._lc
        prices = P.price_slots(await self._async_fetch_prices(day), day)
        forecast = await self._async_fetch_pv(day)
        free = P.pv_slots(forecast, day, float(self.cfg[CONF_PV_FREE_POWER_W])) if forecast else [False] * P.SLOTS
        effective = P.effective_prices(prices, free)
        if season == SEASON_SUMMER:
            target = L.summer_target_runtime(cfg, self.water_temp)
            fixed = L.build_summer_schedule(cfg, target)
            job = partial(P.plan_day, effective, target, cfg.summer_window, refills=cfg.refill_windows,
                          min_block=cfg.price_min_block, max_gap=cfg.price_max_gap)
        else:
            target = int(cfg.winter_runtime)
            fixed = L.build_winter_schedule(cfg)
            before = self._effective_plan(dt_util.now())
            last_end = max((b[1] for b in (before["blocks"] if before else fixed)), default=0)
            job = partial(P.plan_day, effective, target, (P.FIRST_START, L.DAY), min_block=cfg.price_min_block,
                          max_gap=cfg.price_max_gap,
                          # gap around midnight: to the last block of the day before, and so
                          # that the next day can keep it with a block at 00:30
                          first_start_max=max(P.FIRST_START, last_end - L.DAY + cfg.price_max_gap),
                          last_end_min=L.DAY + P.FIRST_START - cfg.price_max_gap)
        result = await self.hass.async_add_executor_job(job)
        if season != self.season or not self.price_optimization:
            return  # changed meanwhile: the next evaluation starts again
        avg, fixed_avg = P.average_price(result.blocks, effective), P.average_price(fixed, effective)
        saving = None
        if avg is not None and fixed_avg is not None:
            kw = (self._running_power or float(self.cfg[CONF_PUMP_MIN_POWER_W])) / 1000.0
            saving = round((fixed_avg - avg) * L.total_minutes(result.blocks) / 60.0 * kw, 1)
        plan = {
            "day": day.isoformat(),
            "season": season,
            "key": key,
            "source": SOURCE_TIBBER_PV if forecast else SOURCE_TIBBER,
            "blocks": [list(b) for b in result.blocks],
            "avg_price_ct": None if avg is None else round(avg, 2),
            "fixed_avg_price_ct": None if fixed_avg is None else round(fixed_avg, 2),
            "saving_ct_estimate": saving,
            "pv_slots": P.planned_pv_slots(result.blocks, free),
            "shortfall": result.shortfall,
            # 1.2.0: effective prices (PV slots = 0) for the measured savings (savings.py)
            "slot_prices_ct": [None if p is None else round(p, 3) for p in effective],
        }
        oldest = (dt_util.now().date() - timedelta(days=1)).isoformat()
        self.price_plans = {d: p for d, p in self.price_plans.items() if d >= oldest}
        self.price_plans[plan["day"]] = plan
        self._log("price_plan", "", ", ".join(_times(plan["blocks"])), ", ".join(_times(fixed)),
                  f"price plan for {plan['day']} computed ({plan['source']}): avg {plan['avg_price_ct']} ct/kWh, "
                  f"fixed schedule {plan['fixed_avg_price_ct']} ct/kWh, {plan['pv_slots']} PV slots", always=True)
        self.request_run()

    async def _async_fetch_prices(self, day: date) -> list[tuple[datetime, float]]:
        """`tibber.get_prices` of one day: (local start, ct/kWh) of the first home with prices."""
        response = await asyncio.wait_for(
            self.hass.services.async_call(
                "tibber", "get_prices",
                {"start": f"{day.isoformat()} 00:00:00", "end": f"{(day + timedelta(days=1)).isoformat()} 00:00:00"},
                blocking=True, return_response=True,
            ), _FETCH_TIMEOUT_S)
        for rows in ((response or {}).get("prices") or {}).values():
            out = [(_local(r["start_time"]), float(r["price"]) * 100.0) for r in rows]
            if out:
                return out
        return []

    async def _async_fetch_pv(self, day: date) -> list[tuple[datetime, float]]:
        """Energy per period from the energy platform of the Forecast.Solar entries ([] = no forecast)."""
        total: dict[datetime, float] = {}
        try:
            entries = self.hass.config_entries.async_entries("forecast_solar")
            if not entries:
                return []
            from homeassistant.loader import async_get_integration  # noqa: PLC0415

            integration = await async_get_integration(self.hass, "forecast_solar")
            platform = await integration.async_get_platform("energy")
            for entry in entries:
                data = await asyncio.wait_for(
                    platform.async_get_solar_forecast(self.hass, entry.entry_id), _FETCH_TIMEOUT_S)
                for stamp, wh in ((data or {}).get("wh_hours") or {}).items():
                    value = to_float(wh)
                    at = _local(stamp)
                    if value is not None and at.date() == day:
                        total[at] = total.get(at, 0.0) + value
        except Exception as err:  # noqa: BLE001 - prices alone are enough for a plan
            LOGGER.warning("Smart Pool: PV forecast not available: %s %s", type(err).__name__, err)
            return []
        return sorted(total.items())
