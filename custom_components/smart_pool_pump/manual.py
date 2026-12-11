"""Manual-change detection at the pool hardware / Vistapool app and the manual hold."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from homeassistant.core import Event, State, callback
from homeassistant.util import dt as dt_util

from .const import CONF_HOLD_DURATION_MIN, CONF_PUMP_MODE_SELECT, CONF_PUMP_SWITCH, MODE_MANUAL
from .tracking import HW_MANUAL, classify_hw_change, values_equal
from .util import BAD_STATES


class ManualChangeMixin:
    """Manual hold and the state-change handler of the pool's control entities
    (part of `SmartPoolController`)."""

    hold_until: Optional[datetime]

    @property
    def hold_active(self) -> bool:
        return self.hold_until is not None and dt_util.now() < self.hold_until

    def cancel_hold(self) -> None:
        if self.hold_until is None:
            return
        self.hold_until = None
        self._log("hold_end", "", "", "", "manual hold cancelled", always=True)
        self._save()
        self.request_run()

    def _expire_hold(self, now: datetime) -> None:
        if self.hold_until is not None and now >= self.hold_until:
            self.hold_until = None
            self._log("hold_end", "", "", "", "manual hold expired → automatic", always=True)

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
    def _on_hw_change(self, event: Event) -> None:
        """Manual change detection at the pool hardware / Vistapool app."""
        self._log_report(event)
        old: Optional[State] = event.data.get("old_state")
        new: Optional[State] = event.data.get("new_state")
        if old is None or new is None or old.state == new.state:
            return
        if old.state.lower() in BAD_STATES or new.state.lower() in BAD_STATES:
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
