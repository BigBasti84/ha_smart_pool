"""Decision log and notifications (persistent notification + optional notify service)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from . import logic as L
from .const import CONF_NOTIFY_SERVICE, DOMAIN, UID_STATUS
from .pool_state import PoolReadings
from .util import LOGGER

_LOG_REPEAT = timedelta(minutes=60)  # repeat an unchanged "would_set" entry at most hourly


class NotificationsMixin:
    """Decision log, logbook and notifications (part of `SmartPoolController`)."""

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
        LOGGER.debug("Smart Pool decision: %s", entry)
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
                LOGGER.warning("Smart Pool: notify via %s failed: %s", service, err)

    async def _resolve(self, key: str, title: str, message: str) -> None:
        if key not in self._notified:
            return
        self._notified.discard(key)
        await self.hass.services.async_call(
            "persistent_notification", "dismiss", {"notification_id": f"{DOMAIN}_{key}"}, blocking=False
        )
        self._log("resolved", "", title, "", message, always=True)

    def _log_schedule_problems(self, d: L.Decision, schedule_readable: bool) -> None:
        """Log an invalid pool schedule once per episode."""
        if d.schedule_problems:
            key = "schedule_problem"
            if key not in self._notified:
                self._notified.add(key)
                self._log("schedule_problem", "", "; ".join(d.schedule_problems), "", "pool schedule is invalid", always=True)
        elif schedule_readable:
            self._notified.discard("schedule_problem")

    async def _notify_conditions(self, d: L.Decision, now: datetime, r: PoolReadings) -> None:
        """Notifications of an evaluation: outdoor source, pool offline during frost."""
        if r.outdoor is None:
            await self._notify("no_source", "Smart Pool: no outdoor temperature",
                               "No valid outdoor temperature source (" + "; ".join(r.skipped) + "). "
                               "Frost protection runs the pump continuously.", high=True)
        else:
            await self._resolve("no_source", "outdoor temperature", f"source {r.source} valid again")
        if not r.pool_available:
            self._pool_unavailable_since = self._pool_unavailable_since or now
            if d.frost_level != L.FROST_NONE and now - self._pool_unavailable_since >= self._verify_window:
                await self._notify("offline_frost", "Smart Pool: pool controller offline during frost",
                                   f"The Vistapool entities have been unavailable since "
                                   f"{self._pool_unavailable_since.strftime('%H:%M')} while frost protection is needed.",
                                   high=True)
        else:
            self._pool_unavailable_since = None
            await self._resolve("offline_frost", "pool controller", "Vistapool entities available again")
