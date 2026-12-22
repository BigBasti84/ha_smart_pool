"""Write tracking without Home Assistant imports (unit tested).

- OwnWrites: decides whether a state change was caused by our own write.
- PendingVerify: read-back verification of one batch of writes, including the
  time the Vistapool entities were unavailable afterwards.
- UnavailabilityStats: 30-day statistics of those times.
- SaveGate: decides when the stored data has to be written (1.0.9).
- restore_log / crossed_threshold: decision log restore, power-sensor trigger (1.0.9).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

UNAVAILABLE = None  # value used for "entity unavailable/unknown" in state maps


def values_equal(expected: str, actual: Optional[str]) -> bool:
    """Compare a written value with a read-back state (numbers and times tolerant)."""
    if actual is None:
        return False
    if expected == actual:
        return True
    try:
        return abs(float(expected) - float(actual)) < 0.05
    except (TypeError, ValueError):
        pass
    e, a = str(expected), str(actual)
    if e.count(":") == 2 and e.endswith(":00") and a.count(":") == 1:
        return e[:5] == a
    if a.count(":") == 2 and a.endswith(":00") and e.count(":") == 1:
        return a[:5] == e
    return e.lower() == a.lower()


class OwnWrites:
    """Remember our writes: by context id and by (entity, value) within a window."""

    def __init__(self) -> None:
        self._contexts: Dict[str, datetime] = {}
        self._values: Dict[str, List[Tuple[str, datetime]]] = {}

    def record(self, entity_id: str, value: str, context_id: Optional[str], now: datetime) -> None:
        if context_id:
            self._contexts[context_id] = now
        self._values.setdefault(entity_id, []).append((str(value), now))

    def forget(self, entity_id: str, value: str, context_id: Optional[str], at: datetime) -> None:
        """Remove one record again (1.0.8: the service call failed), so a failed write
        does not hide a later real manual change to the same value. Earlier records of
        the same value stay."""
        if context_id and self._contexts.get(context_id) == at:
            del self._contexts[context_id]
        entries = self._values.get(entity_id)
        if not entries:
            return
        for idx in range(len(entries) - 1, -1, -1):
            if entries[idx] == (str(value), at):
                del entries[idx]
                break
        if not entries:
            del self._values[entity_id]

    def prune(self, now: datetime, window: timedelta) -> None:
        self._contexts = {c: t for c, t in self._contexts.items() if now - t <= window}
        for ent in list(self._values):
            kept = [(v, t) for v, t in self._values[ent] if now - t <= window]
            if kept:
                self._values[ent] = kept
            else:
                del self._values[ent]

    def is_own(
        self,
        entity_id: str,
        new_value: str,
        context_ids: Tuple[Optional[str], ...],
        now: datetime,
        window: timedelta,
    ) -> bool:
        """Own change if its context (or parent) is ours, or the new value equals
        a value we wrote to that entity within the window."""
        self.prune(now, window)
        if any(c and c in self._contexts for c in context_ids):
            return True
        return any(values_equal(v, new_value) for v, _ in self._values.get(entity_id, []))


@dataclass
class PendingVerify:
    """One batch of writes waiting for read-back.

    The state HA shows right after a write is optimistic (the Vistapool entity
    sets it before the cloud confirms), and the cloud can report a stale snapshot
    (the old value) 30–35 s after the write before the real value arrives (~70 s+,
    live 2026-12-10). So a verdict is made only when `settle` has passed since the
    write AND every value involved has not changed for `settle` (since 1.0.7):
    - "verified": all values match and are stable;
    - "reverted": a value that matched went back and has stayed back for `settle`
      (an early stale report that is followed by the written value is no revert);
    - "reapply": a value that never matched, stable and wrong after `reapply_after`.
    """

    written: Dict[str, str]
    written_at: datetime
    label: str = ""
    previous: Dict[str, Optional[str]] = field(default_factory=dict)
    unavailable_since: Optional[datetime] = None
    unavailable_total_s: float = 0.0
    mismatch_since: Optional[datetime] = None
    reapplied: bool = False
    seen_unavailable: bool = False
    seen_match: Set[str] = field(default_factory=set)
    first_written_at: Optional[datetime] = None
    verified_at: Optional[datetime] = None  # verified, still watched for a late revert
    tags: Set[str] = field(default_factory=set)  # e.g. "structure", "threshold" (set the day markers on success)
    last_seen: Dict[str, Optional[str]] = field(default_factory=dict)
    changed_at: Dict[str, datetime] = field(default_factory=dict)
    # 1.1.1: schedule time entities this batch did not write, with their value at the write
    # (a change of one of them during the verification = the pool lost part of its schedule)
    others: Dict[str, Optional[str]] = field(default_factory=dict)
    lost_logged: bool = False

    def __post_init__(self) -> None:
        if self.first_written_at is None:
            self.first_written_at = self.written_at

    def _track(self, now: datetime, states: Dict[str, Optional[str]]) -> None:
        """Remember when each value last changed (the optimistic written value counts as seen at the write)."""
        for e, value in self.written.items():
            if e not in self.last_seen:
                self.last_seen[e] = value
                self.changed_at[e] = self.written_at
            cur = states.get(e)
            before = self.last_seen[e]
            same = (before is None and cur is None) or (
                before is not None and cur is not None and values_equal(before, cur))
            if not same:
                self.last_seen[e] = cur
                self.changed_at[e] = now

    def stable(self, entities, now: datetime, settle: timedelta) -> bool:
        """True if none of `entities` changed during the last `settle`."""
        return all(now - self.changed_at.get(e, self.written_at) >= settle for e in entities)

    def update(
        self,
        now: datetime,
        states: Dict[str, Optional[str]],
        reapply_after: timedelta,
        timeout: timedelta,
        settle: timedelta = timedelta(0),
    ) -> Tuple[str, List[str]]:
        """Return (action, entities).

        action: "wait" (still unavailable, settling or not stable yet), "verified",
        "reverted" (values matched, went back and stayed back), "reapply" (entities
        to write once more), "failed" (still wrong after timeout).
        """
        self._track(now, states)
        unavailable = [e for e in self.written if states.get(e) is UNAVAILABLE]
        if unavailable:
            self.seen_unavailable = True
            if self.unavailable_since is None:
                self.unavailable_since = now
            self.mismatch_since = None
            if now - self.written_at >= timeout:
                return "failed", unavailable
            return "wait", unavailable
        if self.unavailable_since is not None:
            self.unavailable_total_s += (now - self.unavailable_since).total_seconds()
            self.unavailable_since = None
        wrong = [e for e, v in self.written.items() if not values_equal(v, states.get(e))]
        self.seen_match.update(e for e in self.written if e not in wrong)
        settled = now - self.written_at >= settle
        reverted = [e for e in wrong if e in self.seen_match]
        if reverted:
            if settled and self.stable(reverted, now, settle):
                return "reverted", reverted
            if now - self.written_at >= timeout:
                return "failed", reverted
            return "wait", reverted  # maybe a stale cloud snapshot: decide later
        if not wrong:
            if settled and self.stable(self.written, now, settle):
                return "verified", []
            return "wait", []
        if self.mismatch_since is None:
            self.mismatch_since = now
        if now - self.written_at >= timeout:
            return "failed", wrong
        if (not self.reapplied and now - self.mismatch_since >= reapply_after
                and settled and self.stable(wrong, now, settle)):
            self.reapplied = True
            self.mismatch_since = None
            return "reapply", wrong
        return "wait", wrong

    def restart(self, now: datetime) -> None:
        """Start a new verify window after a re-apply."""
        self.reapplied = True
        self.written_at = now
        self.mismatch_since = None
        self.seen_match = set()
        self.verified_at = None
        self.last_seen = {}
        self.changed_at = {}

    def is_revert(self, entity_id: str, new_value: Optional[str]) -> bool:
        """True if `new_value` is the value the entity had before our write."""
        if entity_id not in self.written or new_value is None:
            return False
        before = self.previous.get(entity_id)
        return before is not None and values_equal(before, new_value) and not values_equal(
            self.written[entity_id], new_value
        )

    def elapsed_s(self, now: datetime) -> float:
        return (now - (self.first_written_at or self.written_at)).total_seconds()

    def unavailable_s(self, now: datetime) -> float:
        extra = (now - self.unavailable_since).total_seconds() if self.unavailable_since else 0.0
        return self.unavailable_total_s + extra


@dataclass
class UnavailabilityStats:
    """Events: {at, written, unavailable_s, verified_s, result}; kept 30 days."""

    events: List[dict] = field(default_factory=list)
    keep_days: int = 30

    def add(self, event: dict, now: datetime) -> None:
        self.events.append(event)
        self.prune(now)

    def prune(self, now: datetime) -> None:
        limit = now - timedelta(days=self.keep_days)
        kept = []
        for ev in self.events:
            try:
                at = datetime.fromisoformat(str(ev.get("at")))
            except ValueError:
                continue
            if at.tzinfo is None and limit.tzinfo is not None:
                at = at.replace(tzinfo=limit.tzinfo)
            if at >= limit:
                kept.append(ev)
        self.events = kept

    @staticmethod
    def _summary(values: List[float]) -> Dict[str, Optional[float]]:
        if not values:
            return {"last": None, "avg": None, "max": None}
        return {
            "last": round(values[-1], 1),
            "avg": round(sum(values) / len(values), 1),
            "max": round(max(values), 1),
        }

    def attributes(self) -> dict:
        unavail = [float(e.get("unavailable_s") or 0) for e in self.events]
        verified = [float(e["verified_s"]) for e in self.events if e.get("verified_s") is not None]
        u, v = self._summary(unavail), self._summary(verified)
        failed = sum(1 for e in self.events if e.get("result") != "verified")
        return {
            "events_30d": len(self.events),
            "failed_30d": failed,
            "unavailable_last_s": u["last"],
            "unavailable_avg_s": u["avg"],
            "unavailable_max_s": u["max"],
            "verified_last_s": v["last"],
            "verified_avg_s": v["avg"],
            "verified_max_s": v["max"],
            "last_event": self.events[-1] if self.events else None,
        }


FROST_EXEMPT_KEYS = ("mode", "switch", "speed")  # write kinds frost protection needs


def write_allowed(backoff: RetryBackoff, key: str, frost: bool, now: datetime) -> bool:
    """May a write of this kind be made now? Frost protection is never delayed by the backoff."""
    if frost and key in FROST_EXEMPT_KEYS:
        return True
    return backoff.allowed(key, now)


def entities_in(pending: List[PendingVerify]) -> Set[str]:
    """Entities still waiting for verification (verified batches that are only
    watched for a late revert do not block new writes)."""
    out: Set[str] = set()
    for p in pending:
        if p.verified_at is None:
            out.update(p.written)
    return out


HW_REVERT = "revert"
HW_AUTO_SWITCH = "auto_switch"
HW_IN_BATCH = "in_batch"
HW_OWN = "own"
HW_MANUAL = "manual"


def classify_hw_change(
    entity_id: str,
    new_value: str,
    context_ids: Tuple[Optional[str], ...],
    now: datetime,
    *,
    own: OwnWrites,
    window: timedelta,
    pending: List[PendingVerify],
    writing: Set[str],
    switch_entity: Optional[str],
    mode_entity: Optional[str],
    mode_state: Optional[str],
    manual_mode: str,
) -> str:
    """Classify a state change of a pool entity (changes from/to unavailable are
    filtered out before). Only HW_MANUAL starts a manual hold.

    `writing`: entities of the write batch that is running right now (1.0.8). They
    count as in flight from the start of the batch, before their PendingVerify exists.
    """
    if any(p.is_revert(entity_id, new_value) for p in pending):
        # back to the value before our write: a rejected write, verification handles it
        return HW_REVERT
    if entity_id == switch_entity:
        mode_in_flight = mode_entity in entities_in(pending) or mode_entity in writing
        if mode_state is None or mode_state != manual_mode or mode_in_flight:
            # in auto/heat the pool switches filtration itself by its schedule
            return HW_AUTO_SWITCH
    if entity_id in writing:
        # 1.0.8: an entity of the running batch never starts a manual hold
        return HW_IN_BATCH
    if own.is_own(entity_id, new_value, context_ids, now, window):
        return HW_OWN
    return HW_MANUAL


class RetryBackoff:
    """Retry failed writes later instead of suspending them for the day (since 1.0.7).

    Per write kind (key, e.g. "schedule", "mode", "switch", "speed", "heat_target"):
    after a failed attempt (a verify that failed incl. its one re-apply, or a write
    error) the next attempt is allowed after `first_delay`, then 2×, 4× … (defaults
    30, 60, 120 min). At most `max_attempts` attempts per day (default 4); after the
    last one the key gives up until the next day. A success, a new day or `reset_all`
    (state change) clears the key. Frost protection does not ask this class.

    1.1.1: `failed(..., fast=True)` uses `fast_delay` (default 5 min) instead of
    `first_delay` for the first retry only (the caller sets it for a failed schedule
    write that left an invalid schedule on the pool). Later retries are unchanged
    (`first_delay` × 2, × 4 …).
    """

    def __init__(self, first_delay: timedelta = timedelta(minutes=30), max_attempts: int = 4,
                 entries: Optional[Dict[str, dict]] = None,
                 fast_delay: timedelta = timedelta(minutes=5)) -> None:
        self.first_delay = first_delay
        self.fast_delay = fast_delay
        self.max_attempts = max(1, int(max_attempts))
        self.entries: Dict[str, dict] = {}
        for key, ent in (entries or {}).items():
            if isinstance(ent, dict) and ent.get("day"):
                self.entries[key] = {
                    "day": str(ent["day"]),
                    "failures": int(ent.get("failures") or 0),
                    "next_at": ent.get("next_at"),
                }

    @staticmethod
    def _day(now: datetime) -> str:
        return now.date().isoformat()

    def _get(self, key: str, now: datetime) -> Optional[dict]:
        ent = self.entries.get(key)
        if ent is not None and ent["day"] != self._day(now):
            del self.entries[key]  # new day → fresh attempts
            return None
        return ent

    def next_at(self, key: str, now: datetime) -> Optional[datetime]:
        ent = self._get(key, now)
        if ent is None or not ent.get("next_at"):
            return None
        try:
            parsed = datetime.fromisoformat(str(ent["next_at"]))
        except ValueError:
            return None
        if parsed.tzinfo is None and now.tzinfo is not None:
            parsed = parsed.replace(tzinfo=now.tzinfo)
        return parsed

    def failures(self, key: str, now: datetime) -> int:
        ent = self._get(key, now)
        return 0 if ent is None else int(ent["failures"])

    def gave_up(self, key: str, now: datetime) -> bool:
        return self.failures(key, now) >= self.max_attempts

    def allowed(self, key: str, now: datetime) -> bool:
        ent = self._get(key, now)
        if ent is None:
            return True
        if int(ent["failures"]) >= self.max_attempts:
            return False
        nxt = self.next_at(key, now)
        return nxt is None or now >= nxt

    def failed(self, key: str, now: datetime, fast: bool = False) -> Tuple[int, Optional[datetime]]:
        """Record a failed attempt. Returns (failures today, next attempt time or None = gave up today).

        `fast`: the first retry comes after `fast_delay` instead of `first_delay` (1.1.1).
        """
        ent = self._get(key, now)
        if ent is None:
            ent = {"day": self._day(now), "failures": 0, "next_at": None}
            self.entries[key] = ent
        ent["failures"] = int(ent["failures"]) + 1
        if ent["failures"] >= self.max_attempts:
            ent["next_at"] = None
            return ent["failures"], None
        if fast and ent["failures"] == 1:
            nxt = now + self.fast_delay
        else:
            nxt = now + self.first_delay * (2 ** (ent["failures"] - 1))
        ent["next_at"] = nxt.isoformat()
        return ent["failures"], nxt

    def succeeded(self, key: str) -> bool:
        """A verified write clears the key. True if there was a failure to clear."""
        return self.entries.pop(key, None) is not None

    def reset_all(self) -> List[str]:
        """State change: every key starts again. Returns the keys that were cleared."""
        keys = list(self.entries)
        self.entries.clear()
        return keys

    def to_dict(self) -> Dict[str, dict]:
        return {k: dict(v) for k, v in self.entries.items()}

    def status(self, now: datetime) -> Dict[str, dict]:
        out: Dict[str, dict] = {}
        for key in list(self.entries):
            ent = self._get(key, now)
            if ent is None:
                continue
            out[key] = {
                "failures": int(ent["failures"]),
                "next_attempt": ent.get("next_at"),
                "gave_up_today": int(ent["failures"]) >= self.max_attempts,
            }
        return out


# ---------------------------------------------------------------------------
# 1.0.9: store writes, decision log restore, power-sensor trigger
# ---------------------------------------------------------------------------
# Values that change on (nearly) every evaluation while the pump runs. They alone never
# cause a store write; they are persisted at most `interval` late.
VOLATILE_KEYS = ("runtime_today", "water_temp", "water_temp_at", "price_savings")
SAVE_INTERVAL = timedelta(minutes=5)
LOG_FIELDS = ("at", "action", "entity", "value", "current", "reason", "verified")
LOG_SIZE = 50


class SaveGate:
    """Decides whether the store has to be written.

    A write is due when the payload differs from the last saved one ignoring the
    volatile keys (runtime today, trusted water temperature, price savings), or when only volatile
    keys differ and the last save is at least `interval` old. Pump stop, unload and
    HA stop save explicitly (the caller calls `mark`).
    """

    def __init__(self, interval: timedelta = SAVE_INTERVAL, volatile: Tuple[str, ...] = VOLATILE_KEYS) -> None:
        self.interval = interval
        self.volatile = tuple(volatile)
        self._stable: Optional[str] = None
        self._volatile: Optional[str] = None
        self._saved_at: Optional[datetime] = None

    def _split(self, payload: dict) -> Tuple[str, str]:
        stable = {k: v for k, v in payload.items() if k not in self.volatile}
        volatile = {k: payload.get(k) for k in self.volatile}
        return (json.dumps(stable, sort_keys=True, default=str),
                json.dumps(volatile, sort_keys=True, default=str))

    def due(self, payload: dict, now: datetime) -> bool:
        if self._stable is None or self._saved_at is None:
            return True
        stable, volatile = self._split(payload)
        if stable != self._stable:
            return True
        return volatile != self._volatile and now - self._saved_at >= self.interval

    def mark(self, payload: dict, now: datetime) -> None:
        """Remember `payload` as saved at `now`."""
        self._stable, self._volatile = self._split(payload)
        self._saved_at = now


def restore_log(raw: object, limit: int = LOG_SIZE) -> List[dict]:
    """Stored decision log entries (newest first) in the entry format; invalid ones are dropped."""
    if not isinstance(raw, list):
        return []
    out: List[dict] = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("at") or not item.get("action"):
            continue
        out.append({key: item.get(key) for key in LOG_FIELDS})
        if len(out) >= limit:
            break
    return out


def crossed_threshold(old: Optional[float], new: Optional[float], threshold: float) -> bool:
    """True if a value moved from below `threshold` to at/above it or back (None = below)."""
    return (old is not None and old >= threshold) != (new is not None and new >= threshold)
