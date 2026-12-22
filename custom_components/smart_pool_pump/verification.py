"""Read-back verification of the write batches and the pump power check.

`_verify` asks every `PendingVerify` (tracking.py) for its verdict and acts on it:
verified, re-apply once, reverted by the pool, failed (→ retry backoff).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from . import logic as L
from .const import (
    CONF_PUMP_MIN_POWER_W,
    CONF_PUMP_MODE_SELECT,
    CONF_PUMP_POWER_SENSOR,
    CONF_PUMP_SWITCH,
    CONF_PUMP_VERIFY_S,
    CONF_REAPPLY_AFTER_S,
    CONF_VERIFY_SETTLE_S,
    MODE_MANUAL,
)
from .tracking import PendingVerify, values_equal
from .util import to_float

_SWITCH_ON_EXPECT = timedelta(minutes=5)


@dataclass
class _VerifyTimes:
    reapply_after: timedelta
    settle: timedelta
    timeout: timedelta


class VerificationMixin:
    """Verification of written values and of the running pump (part of `SmartPoolController`)."""

    def _still_wanted(self, p: PendingVerify, ents: list[str], desired: dict[str, str]) -> list[str]:
        """Entities of a batch the current decision still wants with the same value (1.0.7)."""
        return [e for e in ents if e in desired and values_equal(p.written[e], desired[e])]

    async def _verify(self, d: L.Decision, now: datetime) -> None:
        if not self._pending:
            return
        desired = self._desired_values(d)
        times = _VerifyTimes(
            reapply_after=timedelta(seconds=int(self.cfg[CONF_REAPPLY_AFTER_S])),
            settle=timedelta(seconds=int(self.cfg[CONF_VERIFY_SETTLE_S])),
            timeout=self._verify_window,
        )
        still: list[PendingVerify] = []
        for p in self._pending:
            if await self._verify_one(p, d, now, desired, times):
                still.append(p)
        self._pending = still

    async def _verify_one(self, p: PendingVerify, d: L.Decision, now: datetime, desired: dict[str, str],
                          times: _VerifyTimes) -> bool:
        """Check one batch. Returns True while it stays pending (or watched for a late revert)."""
        settle = times.settle
        self._check_schedule_lost(p)
        states = {e: self._value(e) for e in p.written}
        action, ents = p.update(now, states, times.reapply_after, times.timeout, settle)
        if p.verified_at is not None and action != "reverted":
            # verified earlier: only watched for a late revert for one more settle time
            # (a revert is decided only after it has been stable for `settle`, so watch 2 × settle)
            return action in ("verified", "wait") and now - p.verified_at < max(2 * settle, timedelta(seconds=60))
        if action == "wait":
            return True
        if action == "reapply":
            return await self._reapply_mismatch(p, ents, desired, now)
        if action == "reverted":
            kept = await self._handle_revert(p, ents, states, desired, now, settle, d)
            if kept is not None:
                return kept
            action = "failed"
        return await self._conclude(p, action, ents, states, d, now, settle)

    async def _reapply_mismatch(self, p: PendingVerify, ents: list[str], desired: dict[str, str],
                                now: datetime) -> bool:
        """The read-back never matched: write once more what the decision still wants."""
        wanted = self._still_wanted(p, ents, desired)
        if not wanted:
            self._log("reapply_skipped", ", ".join(ents), "", "",
                      f"read-back differs, but the current decision no longer wants these values ({p.label})",
                      always=True)
            return False
        await self._rewrite(p, wanted, now, f"re-apply ({p.label})", self._planned_times(desired))
        self._log("reapply", ", ".join(wanted), "", "", f"read-back differs, re-applied once ({p.label})",
                  verified=False, always=True)
        return True

    # ------------------------------------------------- 1.1.1: lost schedule
    def _check_schedule_lost(self, p: PendingVerify) -> list[str]:
        """Times the batch did not write that changed since the write; logged once per batch."""
        changed = [e for e, before in p.others.items()
                   if before is not None and self._value(e) is not None and not values_equal(before, self._value(e))]
        if changed and not p.lost_logged:
            p.lost_logged = True
            self._log("schedule_lost", ", ".join(changed), "", "",
                      f"interval times this write did not touch changed during the verification ({p.label}); "
                      f"pool reports {self._reported_schedule()}",
                      verified=False, always=True)
        return changed

    def _reported_schedule(self) -> str:
        """All 6 times as the pool reports them (with seconds), e.g. '1: 00:00:00-00:00:00, 2: …'."""
        times = self._time_entities()
        return ", ".join(f"{i // 2 + 1}: {self._value(times[i])}-{self._value(times[i + 1])}"
                         for i in range(0, len(times) - 1, 2))

    def _full_repair_reason(self, p: PendingVerify, d: L.Decision, desired: dict[str, str]) -> str:
        """Why the complete planned schedule has to be re-applied instead of the batch ('' = not needed)."""
        if (not any(e in p.written for e in self._time_entities()) or not self._planned_times(desired)
                or d.frost_level != L.FROST_NONE or d.status == L.STATUS_MANUAL_HOLD
                or any(self._unavailable(e) for e in self._schedule_entities)):
            return ""
        lost = self._check_schedule_lost(p)
        if lost:
            return "interval times outside the batch changed (" + ", ".join(e.split(".", 1)[1] for e in lost) + ")"
        problems = self._pool_schedule_problems()
        if problems:
            return "pool schedule invalid (" + "; ".join(problems) + ")"
        return ""

    async def _reapply_complete(self, p: PendingVerify, desired: dict[str, str], now: datetime, why: str) -> None:
        """Write the complete planned schedule (times in a fresh safe order, then the speeds that
        differ) and verify all 6 times as this batch."""
        planned = self._planned_times(desired)
        before = {e: self._value(e) for e in self._schedule_entities}
        speeds = {e: desired[e] for e in self._schedule_entities
                  if e not in planned and e in desired and not values_equal(desired[e], before.get(e))}
        times = {e: v for e, v in planned.items() if not values_equal(v, before.get(e))}
        self._writing = set(self._schedule_entities)
        try:
            written = await self._write_schedule(times, now, why) if times else {}
            all_times = all(e in written for e in times)
            for e, value in speeds.items():
                if all_times:  # like `_write_batch`: speeds only after all times
                    await self._write(e, self._kind(e), value, now, why)
        finally:
            self._writing = set()
        p.written = {**planned, **(speeds if all_times else {})}
        p.previous = {e: before.get(e) for e in p.written}
        p.others = {}
        p.label = ", ".join(f"{e.split('.', 1)[1]}={v}" for e, v in p.written.items())

    async def _handle_revert(self, p: PendingVerify, ents: list[str], states: dict[str, Optional[str]],
                             desired: dict[str, str], now: datetime, settle: timedelta,
                             d: L.Decision) -> Optional[bool]:
        """The pool took the values and went back. Returns True (re-applied, keep), False
        (no longer wanted, drop) or None (already re-applied once → failed)."""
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
            return False
        if p.reapplied:
            return None
        complete = self._full_repair_reason(p, d, desired)
        if complete:
            # 1.1.1: repair the whole schedule, not only the reverted batch
            label = p.label
            await self._reapply_complete(p, desired, now, f"complete schedule re-apply after revert ({label})")
            p.restart(now)
            self._log("reapply", ", ".join(p.written), "", "",
                      f"pool reverted and {complete} → complete planned schedule re-applied once, "
                      f"all 6 times verified ({label})",
                      verified=False, always=True)
            self.request_run(delay=float(settle.total_seconds()) + 1)
            return True
        p.written = {e: p.written[e] for e in wanted}  # only what the decision still wants
        await self._rewrite(p, wanted, now, f"re-apply after revert ({p.label})", self._planned_times(desired))
        p.restart(now)
        self._log("reapply", ", ".join(p.written), "", "", f"pool reverted, re-applied once ({p.label})",
                  verified=False, always=True)
        self.request_run(delay=float(settle.total_seconds()) + 1)
        return True

    async def _conclude(self, p: PendingVerify, action: str, ents: list[str], states: dict[str, Optional[str]],
                        d: L.Decision, now: datetime, settle: timedelta) -> bool:
        """Final verdict of a batch: "verified" (kept for the late-revert watch) or "failed"."""
        event = {
            "at": now.isoformat(timespec="seconds"),
            "written": p.label,
            "unavailable_s": round(p.unavailable_s(now), 1),
            "verified_s": round(p.elapsed_s(now), 1) if action == "verified" else None,
            "result": action,
        }
        self.stats.add(event, now)
        if action == "verified":
            self._on_verified(p, event, now, settle)
            return True
        details = ", ".join(f"{e}: wrote {p.written[e]}, reads {states.get(e)}" for e in ents)
        self._log("verify_failed", ", ".join(ents), "", "", details, verified=False, always=True)
        for key in sorted({self._write_key(e) for e in (ents or list(p.written))}):
            await self._attempt_failed(key, d, now, details)
        return False

    def _on_verified(self, p: PendingVerify, event: dict, now: datetime, settle: timedelta) -> None:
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
        self.request_run(delay=max(settle.total_seconds(), 60.0) + 1)

    async def _check_pump(self, d: L.Decision, now: datetime) -> None:
        """Critical: in frost (or after we switched it on) the pump must draw power."""
        min_w = float(self.cfg[CONF_PUMP_MIN_POWER_W])
        verify_s = int(self.cfg[CONF_PUMP_VERIFY_S])
        self.pump_power = to_float(self._value(self._e(CONF_PUMP_POWER_SENSOR)))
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
