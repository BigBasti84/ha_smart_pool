"""Unit tests for write tracking (tracking.py): own writes, verify, statistics."""

from datetime import datetime, timedelta, timezone

from conftest import tracking as T

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
WINDOW = timedelta(minutes=15)
REAPPLY = timedelta(seconds=120)
TIMEOUT = timedelta(minutes=15)


def test_values_equal():
    assert T.values_equal("09:00:00", "09:00:00")
    assert T.values_equal("09:00:00", "09:00")
    assert T.values_equal("31.0", "31")
    assert not T.values_equal("auto", "manual")
    assert not T.values_equal("auto", None)


def test_own_write_by_context_or_value():
    own = T.OwnWrites()
    own.record("select.mode", "manual", "ctx1", NOW)
    assert own.is_own("select.mode", "x", ("ctx1",), NOW, WINDOW)
    assert own.is_own("select.mode", "x", (None, "ctx1"), NOW, WINDOW)  # parent context
    # cloud poll with a fresh context but our value -> own
    assert own.is_own("select.mode", "manual", ("other",), NOW + timedelta(minutes=5), WINDOW)
    # different value -> manual change
    assert not own.is_own("select.mode", "auto", ("other",), NOW + timedelta(minutes=5), WINDOW)
    # after the window -> manual change
    assert not own.is_own("select.mode", "manual", ("other",), NOW + timedelta(minutes=20), WINDOW)


def test_verify_waits_while_unavailable_then_verifies():
    p = T.PendingVerify(written={"select.mode": "auto", "time.i1": "09:00:00"}, written_at=NOW)
    act, _ = p.update(NOW + timedelta(seconds=10), {"select.mode": None, "time.i1": None}, REAPPLY, TIMEOUT)
    assert act == "wait"
    act, _ = p.update(NOW + timedelta(seconds=100), {"select.mode": "auto", "time.i1": "09:00"}, REAPPLY, TIMEOUT)
    assert act == "verified"
    assert p.unavailable_total_s == 90


def test_verify_reapplies_once_then_fails_after_timeout():
    p = T.PendingVerify(written={"select.mode": "auto"}, written_at=NOW)
    wrong = {"select.mode": "manual"}
    assert p.update(NOW + timedelta(seconds=5), wrong, REAPPLY, TIMEOUT)[0] == "wait"
    act, ents = p.update(NOW + timedelta(seconds=130), wrong, REAPPLY, TIMEOUT)
    assert act == "reapply" and ents == ["select.mode"]
    assert p.update(NOW + timedelta(seconds=400), wrong, REAPPLY, TIMEOUT)[0] == "wait"
    assert p.update(NOW + timedelta(minutes=15), wrong, REAPPLY, TIMEOUT)[0] == "failed"


def test_verify_fails_when_unavailable_too_long():
    p = T.PendingVerify(written={"select.mode": "auto"}, written_at=NOW)
    assert p.update(NOW + timedelta(minutes=16), {"select.mode": None}, REAPPLY, TIMEOUT)[0] == "failed"


def test_unavailability_stats_30_days():
    s = T.UnavailabilityStats()
    old = (NOW - timedelta(days=31)).isoformat()
    s.events.append({"at": old, "unavailable_s": 999, "verified_s": 999, "result": "verified"})
    s.add({"at": NOW.isoformat(), "unavailable_s": 60, "verified_s": 90, "result": "verified"}, NOW)
    s.add({"at": NOW.isoformat(), "unavailable_s": 120, "verified_s": None, "result": "failed"}, NOW)
    attrs = s.attributes()
    assert attrs["events_30d"] == 2 and attrs["failed_30d"] == 1
    assert attrs["unavailable_last_s"] == 120 and attrs["unavailable_avg_s"] == 90
    assert attrs["unavailable_max_s"] == 120 and attrs["verified_max_s"] == 90


SETTLE = timedelta(seconds=90)
LIVE = {"time.i1_start": "09:00:00", "time.i1_end": "09:30:00"}
OLD = {"time.i1_start": "18:00:00", "time.i1_end": "19:00:00"}


def test_optimistic_state_is_not_verified_before_settle():
    """1.0.2 logged 'verified after 0 s' from the optimistic state."""
    p = T.PendingVerify(written=dict(LIVE), written_at=NOW, previous=dict(OLD))
    assert p.update(NOW, dict(LIVE), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=60), dict(LIVE), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=91), dict(LIVE), REAPPLY, TIMEOUT, SETTLE)[0] == "verified"


def test_optimistic_then_revert_sequence():
    """Real revert (the pool keeps the old value): decided only when the old value is stable for settle."""
    p = T.PendingVerify(written=dict(LIVE), written_at=NOW, previous=dict(OLD))
    assert p.update(NOW, dict(LIVE), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    assert p.is_revert("time.i1_start", "18:00:00")
    assert not p.is_revert("time.i1_start", "09:00:00")
    assert not p.is_revert("time.other", "18:00:00")
    # old values back after 35 s: not a revert yet (could be a stale cloud snapshot)
    assert p.update(NOW + timedelta(seconds=35), dict(OLD), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=100), dict(OLD), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    act, ents = p.update(NOW + timedelta(seconds=125), dict(OLD), REAPPLY, TIMEOUT, SETTLE)
    assert act == "reverted" and sorted(ents) == sorted(LIVE)  # stable 90 s since 35 s
    assert not p.reapplied
    # controller re-applies once and restarts the verify window
    t = NOW + timedelta(seconds=130)
    p.restart(t)
    assert p.reapplied
    assert p.update(t, dict(LIVE), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    assert p.update(t + timedelta(seconds=30), dict(OLD), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    act, _ = p.update(t + timedelta(seconds=121), dict(OLD), REAPPLY, TIMEOUT, SETTLE)
    assert act == "reverted" and p.reapplied  # second revert → controller fails (backoff)
    # elapsed time counts from the first write
    assert p.elapsed_s(t + timedelta(seconds=121)) == 251


def test_revert_after_unavailable_is_detected():
    p = T.PendingVerify(written=dict(LIVE), written_at=NOW, previous=dict(OLD))
    p.update(NOW, dict(LIVE), REAPPLY, TIMEOUT, SETTLE)
    assert p.update(NOW + timedelta(seconds=10), {k: None for k in LIVE}, REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=50), dict(OLD), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=141), dict(OLD), REAPPLY, TIMEOUT, SETTLE)[0] == "reverted"


# --- 1.0.7: later revert decision, retry backoff ------------------------------
SETTLE_180 = timedelta(seconds=180)
W_0711 = {"time.i2_end": "02:30:00"}
OLD_0711 = {"time.i2_end": "02:00:00"}


def test_stale_snapshot_is_not_a_revert_live_2026_12_10():
    """Live 11:36: written 02:30, stale 02:00 reported ~35 s later, real 02:30 ~70 s after the write."""
    p = T.PendingVerify(written=dict(W_0711), written_at=NOW, previous=dict(OLD_0711))
    assert p.update(NOW + timedelta(seconds=5), dict(W_0711), REAPPLY, TIMEOUT, SETTLE_180)[0] == "wait"
    # stale snapshot: v1.0.6 decided "reverted" here and re-applied while the first write was in flight
    assert p.update(NOW + timedelta(seconds=35), dict(OLD_0711), REAPPLY, TIMEOUT, SETTLE_180)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=60), dict(OLD_0711), REAPPLY, TIMEOUT, SETTLE_180)[0] == "wait"
    # the real value arrives
    assert p.update(NOW + timedelta(seconds=70), dict(W_0711), REAPPLY, TIMEOUT, SETTLE_180)[0] == "wait"
    # settle since the write is over, but the value is stable only since 70 s
    assert p.update(NOW + timedelta(seconds=200), dict(W_0711), REAPPLY, TIMEOUT, SETTLE_180)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=250), dict(W_0711), REAPPLY, TIMEOUT, SETTLE_180)[0] == "verified"
    assert not p.reapplied


def test_rejected_heat_target_is_a_revert_after_settle():
    """Live 11:33: number 32 written, the pool shows 34 again exactly 30 s later and keeps it."""
    p = T.PendingVerify(written={"number.heat": "32.0"}, written_at=NOW, previous={"number.heat": "34.0"})
    assert p.update(NOW, {"number.heat": "32.0"}, REAPPLY, TIMEOUT, SETTLE_180)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=30), {"number.heat": "34.0"}, REAPPLY, TIMEOUT, SETTLE_180)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=180), {"number.heat": "34.0"}, REAPPLY, TIMEOUT, SETTLE_180)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=211), {"number.heat": "34.0"}, REAPPLY, TIMEOUT, SETTLE_180)[0] == "reverted"


def test_flapping_value_fails_at_timeout():
    p = T.PendingVerify(written=dict(W_0711), written_at=NOW, previous=dict(OLD_0711))
    p.update(NOW, dict(W_0711), REAPPLY, TIMEOUT, SETTLE_180)
    t = NOW
    for i in range(1, 16):
        t = NOW + timedelta(minutes=i)
        act, _ = p.update(t, dict(OLD_0711) if i % 2 else dict(W_0711), REAPPLY, TIMEOUT, SETTLE_180)
    assert act == "failed"


def test_backoff_sequence_30_60_120_then_give_up():
    b = T.RetryBackoff(timedelta(minutes=30), 4)
    t0 = datetime(2026, 12, 10, 11, 40, tzinfo=timezone.utc)
    assert b.allowed("schedule", t0)
    assert b.failed("schedule", t0) == (1, t0 + timedelta(minutes=30))
    assert not b.allowed("schedule", t0 + timedelta(minutes=29))
    assert b.allowed("schedule", t0 + timedelta(minutes=30))
    assert b.allowed("mode", t0)  # per write kind
    t1 = t0 + timedelta(minutes=35)
    assert b.failed("schedule", t1) == (2, t1 + timedelta(minutes=60))
    t2 = t1 + timedelta(minutes=65)
    assert b.failed("schedule", t2) == (3, t2 + timedelta(minutes=120))
    t3 = t2 + timedelta(minutes=125)
    assert b.allowed("schedule", t3)
    assert b.failed("schedule", t3) == (4, None)  # 4 attempts per day used up
    assert b.gave_up("schedule", t3) and not b.allowed("schedule", t3 + timedelta(hours=5))
    assert b.status(t3)["schedule"]["gave_up_today"]


def test_backoff_reset_by_success_new_day_and_state_change():
    t0 = datetime(2026, 12, 10, 11, 40, tzinfo=timezone.utc)
    b = T.RetryBackoff(timedelta(minutes=30), 4)
    b.failed("schedule", t0)
    assert b.succeeded("schedule") and b.allowed("schedule", t0) and not b.succeeded("schedule")
    for _ in range(4):
        b.failed("mode", t0)
    assert not b.allowed("mode", t0)
    assert b.allowed("mode", datetime(2026, 12, 11, 0, 0, 30, tzinfo=timezone.utc))  # new day
    b.failed("switch", t0)
    b.failed("heat_target", t0)
    assert sorted(b.reset_all()) == ["heat_target", "switch"]
    assert b.allowed("switch", t0) and b.allowed("heat_target", t0)
    # persisted and restored
    b.failed("schedule", t0)
    restored = T.RetryBackoff(timedelta(minutes=30), 4, entries=b.to_dict())
    assert not restored.allowed("schedule", t0 + timedelta(minutes=10))
    assert restored.allowed("schedule", t0 + timedelta(minutes=30))


def test_frost_is_never_blocked_by_the_backoff():
    t0 = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)
    b = T.RetryBackoff(timedelta(minutes=30), 4)
    for key in ("mode", "switch", "speed", "schedule", "heat_target"):
        for _ in range(4):
            b.failed(key, t0)
    for key in ("mode", "switch", "speed"):
        assert T.write_allowed(b, key, True, t0)  # frost: written on every check
        assert not T.write_allowed(b, key, False, t0)
    assert not T.write_allowed(b, "schedule", True, t0)  # the schedule is not frost protection


def test_verified_watch_does_not_block_new_writes():
    p = T.PendingVerify(written=dict(LIVE), written_at=NOW)
    assert T.entities_in([p]) == set(LIVE)
    p.verified_at = NOW
    assert T.entities_in([p]) == set()


# ---------------------------------------------------------------- 1.0.8: false manual hold
SWITCH = "switch.pool_filtration_2"
MODE = "select.pool_pumpenmodus"


def _classify(entity_id, value, ctx, own, *, pending=(), writing=(), mode_state="manual", now=NOW):
    return T.classify_hw_change(
        entity_id, value, ctx, now, own=own, window=WINDOW, pending=list(pending), writing=set(writing),
        switch_entity=SWITCH, mode_entity=MODE, mode_state=mode_state, manual_mode="manual",
    )


def test_state_change_during_service_call_is_own_live_2026_12_11():
    # live 16:33:15: the optimistic state arrived 4 ms before the service call returned.
    # 1.0.8 records the write before the call, so the change is ours.
    own = T.OwnWrites()
    own.record(MODE, "manual", "ctx-ours", NOW)  # before the service call
    assert _classify(MODE, "manual", ("ctx-ours", None), own, mode_state="manual") == T.HW_OWN
    own.record(SWITCH, "on", "ctx-ours-2", NOW)
    assert _classify(SWITCH, "on", ("ctx-ours-2", None), own) != T.HW_MANUAL


def test_entity_of_running_batch_never_starts_a_hold():
    own = T.OwnWrites()  # nothing recorded yet (batch started, write not issued)
    assert _classify(MODE, "manual", ("cloud", None), own, writing={MODE, SWITCH}) == T.HW_IN_BATCH
    # switch change while the mode write of the same batch is running → no hold
    assert _classify(SWITCH, "on", ("cloud", None), own, writing={MODE}, mode_state="manual") == T.HW_AUTO_SWITCH
    # mode in flight only via the running batch (no PendingVerify yet)
    assert _classify(SWITCH, "on", ("cloud", None), own, writing={MODE, SWITCH}) != T.HW_MANUAL


def test_failed_write_record_is_removed():
    own = T.OwnWrites()
    own.record(MODE, "manual", "ctx-fail", NOW)
    own.forget(MODE, "manual", "ctx-fail", NOW)
    assert not own.is_own(MODE, "manual", ("ctx-fail",), NOW, WINDOW)
    assert not own.is_own(MODE, "manual", ("other",), NOW, WINDOW)
    # a real manual change to the same value later → hold
    assert _classify(MODE, "manual", ("app", None), own, now=NOW + timedelta(minutes=1)) == T.HW_MANUAL


def test_forget_keeps_earlier_records_of_the_same_value():
    own = T.OwnWrites()
    own.record(MODE, "manual", "ctx1", NOW)
    later = NOW + timedelta(seconds=30)
    own.record(MODE, "manual", "ctx2", later)
    own.forget(MODE, "manual", "ctx2", later)
    assert own.is_own(MODE, "manual", ("ctx1",), later, WINDOW)
    assert own.is_own(MODE, "manual", ("other",), later, WINDOW)
    assert not own.is_own(MODE, "auto", ("ctx2",), later, WINDOW)


def test_real_manual_change_after_own_write_starts_hold():
    own = T.OwnWrites()
    own.record(MODE, "manual", "ctx-ours", NOW)
    own.record(SWITCH, "on", "ctx-ours2", NOW)
    later = NOW + timedelta(minutes=3)
    # foreign context, different value, batch finished → manual change
    assert _classify(MODE, "auto", ("app", None), own, now=later) == T.HW_MANUAL
    assert _classify(SWITCH, "off", ("app", None), own, now=later, mode_state="manual") == T.HW_MANUAL
    # in auto the pool switches by its schedule → never a hold (unchanged)
    assert _classify(SWITCH, "off", ("app", None), own, now=later, mode_state="auto") == T.HW_AUTO_SWITCH


def test_revert_of_pending_write_is_not_manual():
    own = T.OwnWrites()
    p = T.PendingVerify(written={MODE: "manual"}, written_at=NOW, label="x", previous={MODE: "auto"})
    assert _classify(MODE, "auto", ("cloud", None), own, pending=[p], now=NOW + timedelta(seconds=40)) == T.HW_REVERT


# --- 1.0.9: store writes only when something changed, log restore, power trigger ---
def _payload(**kw):
    base = {
        "season": "winter", "runtime_date": "2026-12-11", "runtime_today": 10.0,
        "water_temp": 8.0, "water_temp_at": "2026-12-11T12:00:00+00:00",
        "hold_until": None, "retry_backoff": {}, "unavailability_events": [], "log": [],
    }
    base.update(kw)
    return base


def test_save_gate_first_payload_is_due():
    gate = T.SaveGate()
    assert gate.due(_payload(), NOW)
    gate.mark(_payload(), NOW)
    assert not gate.due(_payload(), NOW + timedelta(hours=3))  # nothing changed: never written


def test_save_gate_runtime_only_at_most_every_5_minutes():
    gate = T.SaveGate()
    gate.mark(_payload(), NOW)
    # the pump runs: runtime (and the trusted water temperature) change on every evaluation
    for minute in range(1, 5):
        later = _payload(runtime_today=10.0 + minute, water_temp=8.1,
                         water_temp_at=f"2026-12-11T12:0{minute}:00+00:00")
        assert not gate.due(later, NOW + timedelta(minutes=minute))
    later = _payload(runtime_today=15.0)
    assert gate.due(later, NOW + timedelta(minutes=5))
    gate.mark(later, NOW + timedelta(minutes=5))
    assert not gate.due(_payload(runtime_today=16.0), NOW + timedelta(minutes=6))
    assert gate.due(_payload(runtime_today=20.0), NOW + timedelta(minutes=10))


def test_save_gate_real_change_is_due_at_once():
    gate = T.SaveGate()
    gate.mark(_payload(), NOW)
    soon = NOW + timedelta(seconds=10)
    assert gate.due(_payload(hold_until="2026-12-11T14:00:00+00:00"), soon)
    assert gate.due(_payload(season="summer"), soon)
    # midnight reset: new runtime date
    assert gate.due(_payload(runtime_date="2026-12-12", runtime_today=0.0), soon)
    # a new decision log entry counts as a change
    entry = {"at": "2026-12-11T12:00:05+00:00", "action": "state", "entity": "", "value": "frost",
             "current": "winter_normal", "reason": "x", "verified": None}
    assert gate.due(_payload(log=[entry]), soon)
    # the saved payload is a snapshot: mutating the list later is still seen as a change
    events = []
    gate.mark(_payload(unavailability_events=events), NOW)
    events.append({"at": "x"})
    assert gate.due(_payload(unavailability_events=events), soon)


def test_restore_log_keeps_format_and_order():
    entries = [
        {"at": f"2026-12-11T18:{59 - i:02d}:00+01:00", "action": "set", "entity": "select.mode",
         "value": "manual", "current": "auto", "reason": "frost", "verified": None}
        for i in range(60)
    ]
    restored = T.restore_log(entries)
    assert len(restored) == 50 and restored == entries[:50]  # newest first, last 50
    assert list(restored[0]) == list(T.LOG_FIELDS)


def test_restore_log_drops_invalid_entries():
    assert T.restore_log(None) == []
    assert T.restore_log({"at": "x"}) == []
    raw = ["text", {"action": "set"}, {"at": "2026-12-11T18:00:00+01:00", "action": "state", "extra": 1}]
    assert T.restore_log(raw) == [{
        "at": "2026-12-11T18:00:00+01:00", "action": "state", "entity": None, "value": None,
        "current": None, "reason": None, "verified": None,
    }]


def test_power_sensor_triggers_only_when_crossing_the_threshold():
    assert not T.crossed_threshold(480.0, 495.0, 150.0)  # running, value changes: no evaluation
    assert not T.crossed_threshold(0.0, 3.0, 150.0)
    assert not T.crossed_threshold(None, 3.0, 150.0)
    assert T.crossed_threshold(3.0, 150.0, 150.0)  # pump started
    assert T.crossed_threshold(480.0, 0.0, 150.0)  # pump stopped
    assert T.crossed_threshold(480.0, None, 150.0)  # sensor unavailable while running
    assert T.crossed_threshold(None, 480.0, 150.0)


def test_backoff_fast_first_retry_then_doubles_as_before():
    now = datetime(2026, 12, 22, 0, 12, 56)
    b = T.RetryBackoff(timedelta(minutes=30), 4, fast_delay=timedelta(minutes=5))
    assert b.failed("schedule", now, fast=True) == (1, now + timedelta(minutes=5))
    assert b.failed("schedule", now, fast=True) == (2, now + timedelta(minutes=60))
    assert b.failed("schedule", now) == (3, now + timedelta(minutes=120))
    assert b.failed("schedule", now, fast=True) == (4, None)
    assert T.RetryBackoff().fast_delay == timedelta(minutes=5)
