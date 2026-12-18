"""Status attributes of the status sensor, backwash reminder and the entity update signal."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Optional

from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from . import logic as L
from .const import CONF_BACKWASH_INTERVAL_SUMMER_DAYS, CONF_BACKWASH_INTERVAL_WINTER_DAYS, SEASON_SUMMER
from .util import iso


def _fmt_interval(iv: Optional[L.Interval], speed: Optional[str] = None) -> str:
    if iv is None:
        return "invalid"
    if L.length(iv) == 0:
        return "unused"
    text = f"{L.fmt_time(iv[0])[:5]}-{L.fmt_time(iv[1])[:5]}"
    return f"{text} {speed}" if speed else text


def _next_schedule_change(schedule: list, now: datetime) -> Optional[datetime]:
    """Next start or end of a used interval of the active schedule."""
    minute = now.hour * 60 + now.minute
    boundaries = sorted({m for iv in schedule if iv and L.length(iv) for m in iv})
    if not boundaries:
        return None
    later = [m for m in boundaries if m > minute]
    nxt = later[0] if later else boundaries[0]
    day = now.date() if later else now.date() + timedelta(days=1)
    return dt_util.start_of_local_day(day) + timedelta(minutes=nxt)


class StatusMixin:
    """What the entities show (part of `SmartPoolController`)."""

    def _update_status_attrs(self, d: L.Decision, now: datetime, outdoor: Optional[float], source: Optional[str],
                             skipped: list[str], schedule: list, speeds: list, pool_available: bool) -> None:
        self.status_attrs = {
            "season": self.season,
            "reason": d.reason,
            "test_mode": self.test_mode,
            "target_runtime": d.target_runtime,
            "actual_runtime": round(self.runtime_today, 1),
            "active_schedule": [_fmt_interval(iv, sp) for iv, sp in zip(schedule, speeds)],
            "planned_schedule": [_fmt_interval(iv) for iv in d.planned_schedule],
            "schedule_matches": d.schedule_matches,
            "schedule_problems": d.schedule_problems,
            "next_schedule_change": iso(_next_schedule_change(schedule, now)),
            "outdoor_temp": outdoor,
            "outdoor_source": source,
            "outdoor_skipped": skipped,
            "water_temp": self.water_temp,
            "water_temp_at": iso(self.water_temp_at),
            "frost_level": d.frost_level,
            "heating": self.heat_active,
            "max_runtime_reached": d.max_runtime_reached,
            "manual_hold_until": iso(self.hold_until) if self.hold_active else None,
            "pool_available": pool_available,
            "pending_verifications": [p.label for p in self._pending if p.verified_at is None],
            "retry": self.backoff.status(now),
            "price_plan": self._price_plan_attr(d, now),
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
