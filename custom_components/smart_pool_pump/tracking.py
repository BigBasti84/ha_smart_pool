"""Write tracking without Home Assistant imports (unit tested).

- OwnWrites: decides whether a state change was caused by our own write.
- PendingVerify: read-back verification of one batch of writes, including the
  time the Vistapool entities were unavailable afterwards.
- UnavailabilityStats: 30-day statistics of those times.
"""

from __future__ import annotations

from dataclasses import dataclass, field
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
    sets it before the cloud confirms). A batch therefore counts as verified only
    after `settle` has passed since the write and the values still match; a value
    that matched and then changes back (the pool rejected the write) is a revert.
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

    def __post_init__(self) -> None:
        if self.first_written_at is None:
            self.first_written_at = self.written_at

    def update(
        self,
        now: datetime,
        states: Dict[str, Optional[str]],
        reapply_after: timedelta,
        timeout: timedelta,
        settle: timedelta = timedelta(0),
    ) -> Tuple[str, List[str]]:
        """Return (action, entities).

        action: "wait" (still unavailable or settling), "verified", "reverted"
        (values matched and then changed back), "reapply" (entities to write once
        more), "failed" (still wrong after timeout).
        """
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
        reverted = [e for e in wrong if e in self.seen_match]
        if reverted:
            return "reverted", reverted
        if not wrong:
            if now - self.written_at >= settle:
                return "verified", []
            return "wait", []
        if self.mismatch_since is None:
            self.mismatch_since = now
        if now - self.written_at >= timeout:
            return "failed", wrong
        if not self.reapplied and now - self.mismatch_since >= reapply_after:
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


def entities_in(pending: List[PendingVerify]) -> Set[str]:
    """Entities still waiting for verification (verified batches that are only
    watched for a late revert do not block new writes)."""
    out: Set[str] = set()
    for p in pending:
        if p.verified_at is None:
            out.update(p.written)
    return out
