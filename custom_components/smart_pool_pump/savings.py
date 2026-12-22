"""Measured savings of the price plan against the fixed schedule (1.2.0, reporting only).

- SavingsLedger: today / month / total and the last 30 days (no Home Assistant objects).
- SavingsMixin: feeds the ledger from the evaluations. The time since the last evaluation
  is counted with the pump state read then, so nothing is estimated for a restart.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from homeassistant.util import dt as dt_util

from . import logic as L
from .const import CONF_PUMP_POWER_SENSOR, CONF_UPDATE_INTERVAL_MIN, MODE_AUTO
from .price_plan import SLOT, SLOTS
from .util import to_float

HISTORY_DAYS = 30
_SUMS = ("saving_ct", "kwh", "paid_ct", "fixed_ct", "unplanned_ct")


def _day(value: Any) -> Optional[str]:
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        return None


class SavingsLedger:
    """Sums in ct; `day` is the local day the today values belong to."""

    def __init__(self, data: Any = None) -> None:
        data = data if isinstance(data, dict) else {}
        self.since: Optional[str] = _day(data.get("since"))
        self.day: Optional[str] = _day(data.get("day"))
        self.total_ct = to_float(data.get("total_ct")) or 0.0
        self.month_ct = to_float(data.get("month_ct")) or 0.0
        self.days_counted = int(to_float(data.get("days_counted")) or 0)
        today = data.get("today") if isinstance(data.get("today"), dict) else {}
        self.today: dict[str, float] = {k: to_float(today.get(k)) or 0.0 for k in _SUMS}
        self.counted_today = bool(data.get("counted_today", False))
        rows = data.get("history")
        self._history: list[dict[str, Any]] = [
            {"day": r["day"], "saving_ct": to_float(r.get("saving_ct")) or 0.0, "kwh": to_float(r.get("kwh")) or 0.0}
            for r in (rows if isinstance(rows, list) else []) if isinstance(r, dict) and _day(r.get("day"))
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "since": self.since,
            "day": self.day,
            "total_ct": round(self.total_ct, 6),
            "month_ct": round(self.month_ct, 6),
            "days_counted": self.days_counted,
            "today": {k: round(v, 6) for k, v in self.today.items()},
            "counted_today": self.counted_today,
            "history": [dict(r) for r in self._history],
        }

    def roll(self, day: date) -> None:
        """Start `day`: close the day before, reset today and (in a new month) the month."""
        new = day.isoformat()
        if self.day is not None and new <= self.day:
            return
        if self.day is not None:
            self._history = self.history
            if self.day[:7] != new[:7]:
                self.month_ct = 0.0
        self.day = new
        self.today = {k: 0.0 for k in _SUMS}
        self.counted_today = False
        oldest = (day - timedelta(days=HISTORY_DAYS - 1)).isoformat()
        self._history = [r for r in self._history if r["day"] >= oldest]

    def add(self, kwh: float, price_ct: float, fixed_avg_ct: float, planned: bool) -> None:
        """Energy of the current day at the effective slot price."""
        if kwh <= 0:
            return
        if not self.counted_today:
            self.counted_today = True
            self.days_counted += 1
        t = self.today
        if planned:
            saving = kwh * (fixed_avg_ct - price_ct)
            t["kwh"] += kwh
            t["paid_ct"] += kwh * price_ct
            t["fixed_ct"] += kwh * fixed_avg_ct
        else:
            saving = -kwh * price_ct
            t["unplanned_ct"] += kwh * price_ct
        t["saving_ct"] += saving
        self.month_ct += saving
        self.total_ct += saving

    @property
    def history(self) -> list[dict[str, Any]]:
        """Counted days, oldest first, the current day included."""
        rows = [dict(r) for r in self._history]
        if self.counted_today:
            rows.append({"day": self.day, "saving_ct": round(self.today["saving_ct"], 2),
                         "kwh": round(self.today["kwh"], 3)})
        return rows

    def today_attrs(self) -> dict[str, Any]:
        t = self.today
        kwh = t["kwh"]
        return {
            "energy_kwh": round(kwh, 3),
            "paid_avg_ct": round(t["paid_ct"] / kwh, 2) if kwh > 0 else None,
            "fixed_avg_ct": round(t["fixed_ct"] / kwh, 2) if kwh > 0 else None,
            "unplanned_cost_ct": round(t["unplanned_ct"], 2),
        }

    def total_attrs(self) -> dict[str, Any]:
        return {"since": self.since, "days_counted": self.days_counted, "history": self.history}


@dataclass
class _Running:
    """The pump runs in `auto` with this power since `at` (UTC)."""

    at: datetime
    power_w: float


def slot_prices(plan: Optional[dict[str, Any]]) -> Optional[list]:
    """Effective slot prices of a stored plan; None for plans made before 1.2.0."""
    prices = plan.get("slot_prices_ct") if plan else None
    if not isinstance(prices, list) or len(prices) != SLOTS or plan.get("fixed_avg_price_ct") is None:
        return None
    return prices


class SavingsMixin:
    """Savings accounting (part of `SmartPoolController`). Never influences a decision."""

    def _init_savings(self) -> None:
        self.savings = SavingsLedger()  # persisted
        self._savings_run: Optional[_Running] = None  # runtime only: a restart leaves a gap

    def _load_savings(self, data: dict[str, Any], now: datetime) -> None:
        self.savings = SavingsLedger(data.get("price_savings"))
        self.savings.roll(now.date())

    def _account_savings(self, now: datetime) -> None:
        """Count the time since the last evaluation, minute by minute (block edges, slots, midnight)."""
        run, end = self._savings_run, now.astimezone(timezone.utc)
        if run is not None:
            limit = timedelta(minutes=2 * max(1, int(self.cfg.get(CONF_UPDATE_INTERVAL_MIN) or 1)) + 3)
            if run.at < end and end - run.at <= limit:  # longer = evaluations were suspended
                at = run.at
                while at < end:
                    upto = min(end, at.replace(second=0, microsecond=0) + timedelta(minutes=1))
                    self._count_savings(at, run.power_w * (upto - at).total_seconds() / 3_600_000.0)
                    at = upto
            run.at = end
        self.savings.roll(now.date())

    def _count_savings(self, at: datetime, kwh: float) -> None:
        local = at.astimezone(dt_util.DEFAULT_TIME_ZONE)
        plan = self._plan_for(local.date())
        prices = slot_prices(plan)
        if prices is None:
            return  # fallback day or a plan stored without slot prices
        minute = local.hour * 60 + local.minute
        price = prices[minute // SLOT]
        if price is None:
            return
        self.savings.roll(local.date())
        planned = any(a != b and L.contains((a, b), minute) for a, b in plan["blocks"])
        self.savings.add(kwh, price, plan["fixed_avg_price_ct"], planned)

    def _watch_savings(self, d: L.Decision, mode: Optional[str], running: Optional[str], now: datetime) -> None:
        """Remember whether the pump runs in a way that counts until the next evaluation."""
        self._savings_run = None
        if not self.price_optimization:
            return
        if self.savings.since is None and slot_prices(self._plan_for(now.date())) is not None:
            self.savings.since = now.date().isoformat()
        power = to_float(self._value(self._e(CONF_PUMP_POWER_SENSOR)))
        if (
            running == "on"
            and power is not None
            and mode == MODE_AUTO  # not PV heating (heat), not frost / max runtime (manual)
            and d.frost_level == L.FROST_NONE
            and not d.heat_active
            and not self.hold_active
            and not self.test_mode  # nothing is written, the pool does not follow the plan
        ):
            self._savings_run = _Running(now.astimezone(timezone.utc), max(0.0, power))
