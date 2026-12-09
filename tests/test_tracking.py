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
    """Live sequence 2026-12-09: written values shown at once, old values back 30 s later."""
    p = T.PendingVerify(written=dict(LIVE), written_at=NOW, previous=dict(OLD))
    assert p.update(NOW, dict(LIVE), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    assert p.is_revert("time.i1_start", "18:00:00")
    assert not p.is_revert("time.i1_start", "09:00:00")
    assert not p.is_revert("time.other", "18:00:00")
    act, ents = p.update(NOW + timedelta(seconds=35), dict(OLD), REAPPLY, TIMEOUT, SETTLE)
    assert act == "reverted" and sorted(ents) == sorted(LIVE)
    assert not p.reapplied
    # controller re-applies once and restarts the verify window
    p.restart(NOW + timedelta(seconds=40))
    assert p.reapplied
    t = NOW + timedelta(seconds=40)
    assert p.update(t, dict(LIVE), REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    act, _ = p.update(t + timedelta(seconds=30), dict(OLD), REAPPLY, TIMEOUT, SETTLE)
    assert act == "reverted" and p.reapplied  # second revert → controller fails + notifies
    # elapsed time counts from the first write
    assert p.elapsed_s(t + timedelta(seconds=30)) == 70


def test_revert_after_unavailable_is_detected():
    p = T.PendingVerify(written=dict(LIVE), written_at=NOW, previous=dict(OLD))
    p.update(NOW, dict(LIVE), REAPPLY, TIMEOUT, SETTLE)
    assert p.update(NOW + timedelta(seconds=10), {k: None for k in LIVE}, REAPPLY, TIMEOUT, SETTLE)[0] == "wait"
    assert p.update(NOW + timedelta(seconds=50), dict(OLD), REAPPLY, TIMEOUT, SETTLE)[0] == "reverted"


def test_verified_watch_does_not_block_new_writes():
    p = T.PendingVerify(written=dict(LIVE), written_at=NOW)
    assert T.entities_in([p]) == set(LIVE)
    p.verified_at = NOW
    assert T.entities_in([p]) == set()
