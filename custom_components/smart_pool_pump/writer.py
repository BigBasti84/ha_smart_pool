"""Writing the decision to the Vistapool entities (only values that differ).

`_apply` builds one write batch per evaluation: schedule times in a safe order,
then speeds, heating target, mode, speed, switch. Every write is registered as an
own write before the service call, and the batch is handed to the verification
(`verification.py`) as one `PendingVerify`.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Optional

from homeassistant.core import Context

from . import logic as L
from .const import (
    CONF_HEAT_TARGET_NUMBER,
    CONF_INTERVAL_ENDS,
    CONF_INTERVAL_SPEEDS,
    CONF_INTERVAL_STARTS,
    CONF_PUMP_MODE_SELECT,
    CONF_PUMP_SPEED_SELECT,
    CONF_PUMP_SWITCH,
    CONF_VERIFY_SETTLE_S,
)
from .tracking import FROST_EXEMPT_KEYS, PendingVerify, entities_in, values_equal, write_allowed
from .util import LOGGER

_SCHEDULE_WRITE_PAUSE_S = 2.0  # pause between single schedule writes (the cloud applies them one by one)

# One write of a batch: (entity_id, kind, value, current value)
Todo = tuple[str, str, str, Optional[str]]


class WriterMixin:
    """Write batch and single writes (part of `SmartPoolController`)."""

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
            LOGGER.warning("Smart Pool: writing %s = %s failed: %s", entity_id, value, err)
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

    # ------------------------------------------------------------ the batch
    def _writes_needed(self, d: L.Decision, why: str, in_flight: set[str], schedule_ents: set[str]) -> list[Todo]:
        """Desired writes that differ from the pool and can be written now (test mode: only logged)."""
        todo: list[Todo] = []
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
        return todo

    def _without_waiting(self, todo: list[Todo], d: L.Decision, now: datetime) -> list[Todo]:
        """1.0.7: retry backoff per write kind instead of a day-long suspension (frost never delayed)."""
        today = now.date().isoformat()
        waiting: dict[str, Optional[datetime]] = {}
        for w in todo:
            key = self._write_key(w[0])
            if not self._backoff_allows(key, d, now):
                waiting[key] = self.backoff.next_at(key, now)
        if not waiting:
            return todo
        todo = [w for w in todo if self._write_key(w[0]) not in waiting]
        for key, nxt in waiting.items():
            tag = f"retry_wait_{key}_{nxt.isoformat() if nxt else today}"
            if tag not in self._notified:
                self._notified.add(tag)
                self._log("retry_wait", key, nxt.strftime("%H:%M") if nxt else "tomorrow", "",
                          f"previous {key} write failed → next attempt "
                          + (f"at {nxt.strftime('%H:%M')}" if nxt else "tomorrow (attempts used up)"),
                          always=True)
        return todo

    async def _write_batch(self, todo: list[Todo], sched: list[Todo], schedule_ents: set[str],
                           now: datetime, why: str) -> tuple[dict[str, str], set[str]]:
        """Write the batch in order. Returns (entity -> written value, failed write kinds)."""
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
        return batch, failed_keys

    def _track_batch(self, batch: dict[str, str], previous: dict[str, Optional[str]], d: L.Decision,
                     now: datetime, schedule_ents: set[str]) -> None:
        """Hand the written batch to the verification."""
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
            if self._price_active is not None:
                self._log("price_plan_written", "", ", ".join(f"{L.fmt_time(a)[:5]}-{L.fmt_time(b)[:5]}"
                          for a, b in sorted(map(tuple, self._price_active["blocks"])) if a != b), "",
                          f"price plan for {self._price_active['day']} written to the pool", always=True)
        label = ", ".join(f"{e.split('.', 1)[1]}={v}" for e, v in batch.items())
        self._pending.append(PendingVerify(written=batch, written_at=now, label=label,
                                           previous={e: previous.get(e) for e in batch}, tags=tags))
        # check back when the settle time is over; state reports also trigger a run
        self.request_run(delay=float(self.cfg[CONF_VERIFY_SETTLE_S]) + 1)

    async def _apply(self, d: L.Decision, now: datetime) -> None:
        in_flight = entities_in(self._pending)
        why = d.reason + (f"; schedule: {d.schedule_reason}" if d.schedule_reason else "")
        schedule_ents = set(self._schedule_entities)
        todo = self._writes_needed(d, why, in_flight, schedule_ents)
        todo = self._without_waiting(todo, d, now)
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
            batch, failed_keys = await self._write_batch(todo, sched, schedule_ents, now, why)
            for key in failed_keys:
                await self._attempt_failed(key, d, now, "write error (see decision log)")
            if batch:
                self._track_batch(batch, previous, d, now, schedule_ents)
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
