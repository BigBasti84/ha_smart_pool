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
