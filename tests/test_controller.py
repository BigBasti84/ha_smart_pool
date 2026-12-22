"""Controller tests on stubbed Home Assistant objects (tests/ha_stubs.py).

They pin the behaviour of the HA glue: one evaluation run, the write batch
(`_apply`), read-back verification (`_verify`), manual-change detection
(`_on_hw_change`), notifications, the frost override, the pump check, the
v1.0.10 startup/exit rules and the store format. Written against the 1.0.10
controller before it was split into modules (1.0.11) and unchanged by the split.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

import ha_stubs
from conftest import const as K, controller as C, logic as L
from ha_stubs import Context, Event, FakeEntry, FakeHass, State, clock

D = K.DEFAULTS
MODE = D[K.CONF_PUMP_MODE_SELECT]
SWITCH = D[K.CONF_PUMP_SWITCH]
SPEED = D[K.CONF_PUMP_SPEED_SELECT]
STARTS = [D[k] for k in K.CONF_INTERVAL_STARTS]
ENDS = [D[k] for k in K.CONF_INTERVAL_ENDS]
SPEEDS = [D[k] for k in K.CONF_INTERVAL_SPEEDS]
HEAT = D[K.CONF_HEAT_TARGET_NUMBER]
RUNNING = D[K.CONF_PUMP_RUNNING_SENSOR]
POOL_TEMP = D[K.CONF_POOL_TEMP_SENSOR]
POWER = D[K.CONF_PUMP_POWER_SENSOR]
OUTDOOR = D[K.CONF_OUTDOOR_TEMP_SENSOR]
WEATHER = D[K.CONF_OUTDOOR_WEATHER]
GARAGE = D[K.CONF_OUTDOOR_TEMP_FALLBACK_SENSOR]
PV = D[K.CONF_SOLAR_EXCESS_SENSOR]
STORE_KEY = f"{K.DOMAIN}_entry1_state"
START = ha_stubs._dt.datetime(2026, 12, 9, 12, 0, tzinfo=ha_stubs.UTC)

# Winter default plan in pool slot order: 01:00–02:30, 04:30–06:00, 13:00–14:00
WINTER = [(60, 150), (270, 360), (780, 840)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    """Fixed clock; `asyncio.sleep` (pause between schedule writes) is recorded, not waited."""
    clock.set(START)
    sleeps = []

    async def _sleep(seconds, *args, **kwargs):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", _sleep)
    return sleeps


def run(scenario):
    asyncio.run(scenario())


def set_schedule(hass, slots, speed="slow"):
    for i, (start, end) in enumerate(slots):
        hass.states.set(STARTS[i], L.fmt_time(start))
        hass.states.set(ENDS[i], L.fmt_time(end))
        hass.states.set(SPEEDS[i], speed)


def set_outdoor(hass, value):
    hass.states.set(OUTDOOR, value)


async def make(*, test_mode=False, running=True, store=None, cfg=None, season="winter", detailed_log=False,
               price=False):
    """Controller in winter with the pool in sync with the plan (no write needed).

    Price optimization (1.1.0) is off here, so these tests pin the behaviour with the switch off.
    """
    hass = FakeHass()
    hass.is_running = running
    hass.states.set(MODE, "auto")
    hass.states.set(SWITCH, "off")
    hass.states.set(SPEED, "slow")
    set_schedule(hass, WINTER)
    hass.states.set(HEAT, "28.0")
    hass.states.set(RUNNING, "off")
    hass.states.set(POOL_TEMP, "10.0")
    hass.states.set(POWER, "0")
    hass.states.set(OUTDOOR, "5.0")
    hass.states.set(WEATHER, "sunny", {"temperature": 5.5})
    hass.states.set(GARAGE, "6.5")
    hass.states.set(PV, "off")
    hass.stores[STORE_KEY] = {"season": season, "test_mode": test_mode, "detailed_log": detailed_log,
                              "price_optimization": price,
                              **(store or {})}
    ctrl = C.SmartPoolController(hass, FakeEntry(data=cfg or {}))
    await ctrl.async_setup()
    return hass, ctrl


async def evaluate(hass, ctrl, **tick):
    if tick:
        clock.tick(**tick)
    await ctrl._async_evaluate()
    await hass.drain()


def actions(ctrl):
    """Decision log actions, oldest first."""
    return [e["action"] for e in reversed(ctrl.log)]


def entries(ctrl, action):
    return [e for e in reversed(ctrl.log) if e["action"] == action]


def hw_event(hass, entity_id, old, new, context=None):
    old_state = State(entity_id, old)
    new_state = hass.states.set(entity_id, new, context=context or Context())
    return Event({"entity_id": entity_id, "old_state": old_state, "new_state": new_state})


def notifications(hass, service="create"):
    return [c["data"]["notification_id"] for c in hass.services.by_domain("persistent_notification", service)]


# ---------------------------------------------------------------------------
# Setup, store format, lifecycle
# ---------------------------------------------------------------------------
def test_setup_tracks_the_pool_entities_and_timers():
    async def scenario():
        hass, ctrl = await make()
        tracked = [(sorted(ids), action.__name__) for ids, action in hass.tracked]
        assert ([RUNNING], "_on_running_change") in tracked
        assert (sorted([MODE, SWITCH, SPEED]), "_on_hw_change") in tracked
        assert (sorted([PV, HEAT] + STARTS + ENDS + SPEEDS), "_on_other_change") in tracked
        assert ([POWER], "_on_power_change") in tracked
        assert len(tracked) == 4
        kinds = [(kind, action.__name__, arg) for kind, action, arg in hass.time_listeners]
        assert ("interval", "_on_interval", timedelta(minutes=1)) in kinds
        assert ("time", "_on_midnight", (0, 0, 5)) in kinds
        # HA already running: started, only the stop listener
        assert ctrl._started is True
        assert [name for name, _ in hass.bus.listeners] == ["homeassistant_stop"]

        await ctrl.async_unload()
        assert hass.tracked == [] and hass.time_listeners == [] and hass.bus.listeners == []
        assert hass.saved and hass.saved[-1][0] == STORE_KEY

    run(scenario)


def test_store_format_is_unchanged():
    async def scenario():
        hass, ctrl = await make()
        assert list(ctrl._payload()) == [
            "season", "heating_enabled", "test_mode", "detailed_log", "runtime_date", "runtime_today",
            "water_temp", "water_temp_at", "last_backwash_date", "hold_until", "heat_active",
            "heat_changed_at", "frost_level", "frost_exit_since", "last_threshold_rewrite_day",
            "last_structure_rewrite_day", "retry_backoff", "unavailability_events",
            "price_optimization", "price_plans", "price_fallback_day", "price_savings", "log",
        ]
        assert C.STORE_VERSION == 1
        assert ctrl._store.key == STORE_KEY

    run(scenario)


def test_load_restores_the_stored_state():
    async def scenario():
        hold = (START + timedelta(hours=1)).isoformat()
        log = [{"at": "2026-12-09T11:00:00+00:00", "action": "state", "entity": "", "value": "winter_normal",
                "current": "frost", "reason": "r", "verified": None}]
        hass, ctrl = await make(store={
            "season": "summer", "heating_enabled": False, "test_mode": True, "detailed_log": True,
            "runtime_date": "2026-12-09", "runtime_today": 33.5, "water_temp": 24.5,
            "water_temp_at": "2026-12-09T10:00:00+00:00", "last_backwash_date": "2026-12-01",
            "hold_until": hold, "heat_active": True, "heat_changed_at": "2026-12-09T09:00:00+00:00",
            "frost_level": "frost", "frost_exit_since": "2026-12-09T11:55:00+00:00",
            "last_threshold_rewrite_day": "2026-12-08", "last_structure_rewrite_day": "2026-12-09",
            "retry_backoff": {"mode": {"day": "2026-12-09", "failures": 1,
                                       "next_at": "2026-12-09T12:30:00+00:00"}},
            "unavailability_events": [{"at": "2026-12-09T08:00:00+00:00", "result": "verified"}],
            "log": log,
        })
        assert (ctrl.season, ctrl.heating_enabled, ctrl.test_mode, ctrl.detailed_log) == ("summer", False, True, True)
        assert (ctrl.runtime_date, ctrl.runtime_today, ctrl.water_temp) == ("2026-12-09", 33.5, 24.5)
        assert ctrl.last_backwash_date == "2026-12-01"
        assert ctrl.hold_until.isoformat() == hold and ctrl.hold_active
        assert ctrl.heat_active is True and ctrl.frost_level == "frost"
        assert ctrl.frost_exit_since == START - timedelta(minutes=5)
        assert ctrl.last_threshold_rewrite_day == "2026-12-08"
        assert ctrl.last_structure_rewrite_day == "2026-12-09"
        assert ctrl.backoff.failures("mode", START) == 1
        assert len(ctrl.stats.events) == 1
        assert list(ctrl.log) == log
        # a loaded payload is the saved one: nothing to write
        assert not ctrl._gate.due(ctrl._payload(), START)

    run(scenario)


def test_first_start_defaults_and_old_runtime_store():
    async def scenario():
        hass = FakeHass()
        hass.stores[f"{K.DOMAIN}_entry1_runtime"] = {
            "last_backwash_date": "2026-11-30", "runtime_date": "2026-12-09", "actual_runtime_minutes": 12.0}
        ctrl = C.SmartPoolController(hass, FakeEntry())
        await ctrl.async_setup()
        assert ctrl.test_mode is True and ctrl.season is None and ctrl.detailed_log is False
        assert ctrl.last_backwash_date == "2026-11-30" and ctrl.runtime_today == 12.0

    run(scenario)


def test_stop_saves_and_setters_log():
    async def scenario():
        hass, ctrl = await make()
        stop = [action for name, action in hass.bus.listeners if name == "homeassistant_stop"][0]
        stop(Event({}))
        assert hass.delayed_saves[-1][:2] == (STORE_KEY, 5)

        ctrl.set_test_mode(True)
        await hass.drain()
        assert entries(ctrl, "test_mode")[-1]["value"] == "on"
        ctrl.set_detailed_log(True)
        assert ctrl.detailed_log is True and hass.dispatched[-1] == ctrl.signal
        ctrl.backwash_done()
        assert ctrl.last_backwash_date == "2026-12-09"
        state, attrs = ctrl.backwash_attrs()
        assert state == "ok" and attrs == {"days_remaining": 21, "interval_days": 21,
                                            "last_backwash_date": "2026-12-09"}
        ctrl.set_heating_enabled(False)
        await hass.drain()
        assert ctrl.heating_enabled is False

    run(scenario)


def test_season_change_forces_the_schedule_and_drops_pending():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl)  # writes mode auto → pending
        assert [p.label for p in ctrl._pending] == ["pool_pumpenmodus=auto"]
        ctrl.set_season("summer")
        assert ctrl.season == "summer" and ctrl._pending == []
        await hass.drain()
        assert "season" in actions(ctrl)
        dropped = entries(ctrl, "verify_dropped")
        assert dropped and "pool_pumpenmodus=auto" in dropped[0]["reason"]
        assert ctrl.force_schedule is False  # consumed by the evaluation that followed
        # the summer schedule was written (times and speeds)
        written = [e for e, _v in hass.services.writes()]
        assert set(SPEEDS) <= set(written) and any(e in written for e in STARTS + ENDS)
        # same season again: nothing happens
        before = len(ctrl.log)
        ctrl.set_season("summer")
        assert len(ctrl.log) == before

    run(scenario)


# ---------------------------------------------------------------------------
# One evaluation run: decision → writes → status attributes
# ---------------------------------------------------------------------------
def test_evaluation_in_sync_writes_nothing_and_publishes():
    async def scenario():
        hass, ctrl = await make()
        await evaluate(hass, ctrl)
        assert hass.services.writes() == []
        assert ctrl.status == L.STATUS_WINTER_NORMAL
        assert ctrl.decision.mode == "auto" and ctrl.decision.schedule is None
        assert hass.dispatched == [ctrl.signal]
        assert actions(ctrl) == ["state"]
        first = ctrl.log[0]
        assert (first["value"], first["current"]) == ("winter_normal", "waiting_unavailable")
        assert first["at"] == START.isoformat(timespec="seconds")
        assert list(first) == ["at", "action", "entity", "value", "current", "reason", "verified"]
        assert ctrl.status_attrs == {
            "season": "winter",
            "reason": ctrl.decision.reason,
            "test_mode": False,
            "target_runtime": 240,
            "actual_runtime": 0.0,
            "active_schedule": ["01:00-02:30 slow", "04:30-06:00 slow", "13:00-14:00 slow"],
            "planned_schedule": ["01:00-02:30", "04:30-06:00", "13:00-14:00"],
            "schedule_matches": True,
            "schedule_problems": [],
            "next_schedule_change": "2026-12-09T13:00:00+00:00",
            "outdoor_temp": 5.0,
            "outdoor_source": OUTDOOR,
            "outdoor_skipped": [],
            "water_temp": None,
            "water_temp_at": None,
            "frost_level": "none",
            "heating": False,
            "max_runtime_reached": False,
            "manual_hold_until": None,
            "pool_available": True,
            "pending_verifications": [],
            "retry": {},
            "price_plan": None,
        }
        # a second run without a change: no new log entry, one more publish
        await evaluate(hass, ctrl, minutes=1)
        assert actions(ctrl) == ["state"] and len(hass.dispatched) == 2

    run(scenario)


def test_evaluation_writes_the_difference_and_tracks_it():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl)
        assert hass.services.writes() == [(MODE, "auto")]
        call = hass.services.calls[0]
        assert (call["domain"], call["service"], call["blocking"]) == ("select", "select_option", True)
        assert call["data"] == {"entity_id": MODE, "option": "auto"}
        assert len(ctrl._pending) == 1
        p = ctrl._pending[0]
        assert p.written == {MODE: "auto"} and p.previous == {MODE: "manual"} and p.written_at == START
        assert p.label == "pool_pumpenmodus=auto" and p.tags == set()
        assert ctrl.status_attrs["pending_verifications"] == ["pool_pumpenmodus=auto"]
        # check back after the settle time (180 s + 1)
        assert [t["delay"] for t in hass.pending_timers()] == [181.0]
        assert ctrl._writing == set()
        # in flight: not written again
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl, seconds=20)
        assert hass.services.writes() == [(MODE, "auto")]

    run(scenario)


def test_test_mode_logs_would_set_once_per_hour_and_never_writes():
    async def scenario():
        hass, ctrl = await make(test_mode=True)
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, minutes=1)
        assert hass.services.writes() == [] and ctrl._pending == []
        would = entries(ctrl, "would_set")
        assert len(would) == 1
        assert (would[0]["entity"], would[0]["value"], would[0]["current"]) == (MODE, "auto", "manual")
        assert ctrl.status_attrs["test_mode"] is True
        await evaluate(hass, ctrl, minutes=60)
        assert len(entries(ctrl, "would_set")) == 2

    run(scenario)


def test_no_writes_before_ha_has_started():
    async def scenario():
        hass, ctrl = await make(running=False)
        hass.states.set(MODE, "manual")
        assert ctrl._started is False
        await evaluate(hass, ctrl)
        assert hass.services.writes() == []
        started = [action for name, action in hass.bus.listeners if name == "homeassistant_started"][0]
        started(Event({}))
        await hass.drain()
        assert ctrl._started is True
        assert hass.services.writes() == [(MODE, "auto")]

    run(scenario)


def test_request_run_coalesces_delayed_and_overlapping_requests():
    async def scenario():
        hass, ctrl = await make()
        ctrl.request_run(delay=5)
        ctrl.request_run(delay=2)
        assert [t["delay"] for t in hass.pending_timers()] == [5]
        hass.fire(hass.pending_timers()[0])
        await hass.drain()
        assert len(hass.dispatched) == 1
        ctrl.request_run(delay=3)  # a new timer after the first one fired
        assert [t["delay"] for t in hass.pending_timers()] == [3]

        # a request while an evaluation runs is not dropped: one more run follows
        runs = []
        original = ctrl._async_evaluate

        async def counting():
            runs.append(1)
            if len(runs) == 1:
                ctrl.request_run()
            await original()

        ctrl._async_evaluate = counting
        ctrl.request_run()
        await hass.drain()
        assert len(runs) == 2

    run(scenario)


def test_evaluation_error_is_caught():
    async def scenario():
        hass, ctrl = await make()

        async def boom():
            raise RuntimeError("x")

        ctrl._async_evaluate = boom
        ctrl.request_run()
        await hass.drain()
        assert not ctrl._lock.locked()

    run(scenario)


def test_water_temperature_is_trusted_only_after_the_pump_ran():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(POOL_TEMP, "11.5")
        await evaluate(hass, ctrl)
        assert ctrl.water_temp is None
        hass.states.set(RUNNING, "on")
        ctrl._on_running_change(Event({"new_state": hass.states.get(RUNNING)}))
        await evaluate(hass, ctrl, minutes=4)
        assert ctrl.water_temp is None
        await evaluate(hass, ctrl, minutes=1)
        assert ctrl.water_temp == 11.5 and ctrl.water_temp_at == clock.now
        assert ctrl.runtime_today == 5.0
        assert ctrl.status_attrs["actual_runtime"] == 5.0
        # pump stop: runtime accounted and saved
        clock.tick(minutes=2)
        saves = len(hass.delayed_saves)
        hass.states.set(RUNNING, "off")
        ctrl._on_running_change(Event({"new_state": hass.states.get(RUNNING)}))
        assert ctrl.runtime_today == 7.0 and len(hass.delayed_saves) == saves + 1

    run(scenario)


def test_power_sensor_triggers_only_when_crossing_the_threshold():
    async def scenario():
        hass, ctrl = await make()

        def power(old, new):
            ctrl._on_power_change(Event({"old_state": State(POWER, old), "new_state": State(POWER, new)}))

        power("300", "310")
        power("0", "20")
        assert hass.pending_timers() == []
        power("20", "300")
        assert [t["delay"] for t in hass.pending_timers()] == [5]

    run(scenario)


def test_store_is_written_only_when_something_changed():
    async def scenario():
        hass, ctrl = await make()
        await evaluate(hass, ctrl)
        saves = len(hass.delayed_saves)
        assert saves >= 1  # status log entry + new runtime date
        await evaluate(hass, ctrl, minutes=1)
        await evaluate(hass, ctrl, minutes=1)
        assert len(hass.delayed_saves) == saves

    run(scenario)


def test_log_goes_to_the_logbook_of_the_status_entity():
    async def scenario():
        hass, ctrl = await make()
        hass.status_entity = "sensor.smart_pool_status"
        hass.services.registered.add(("logbook", "log"))
        await evaluate(hass, ctrl)
        calls = hass.services.by_domain("logbook", "log")
        assert len(calls) == 1
        data = calls[0]["data"]
        assert data["name"] == "Smart Pool" and data["entity_id"] == "sensor.smart_pool_status"
        assert data["domain"] == K.DOMAIN
        assert data["message"] == f"state: winter_normal ({ctrl.decision.reason})"[:250]

    run(scenario)


def test_detailed_log_records_sets_and_state_reports():
    async def scenario():
        hass, ctrl = await make(detailed_log=True)
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl)
        sets = entries(ctrl, "set")
        assert [(e["entity"], e["value"], e["current"]) for e in sets] == [(MODE, "auto", "manual")]
        clock.tick(seconds=33)
        ctx = hass.services.calls[0]["context"]
        ctrl._on_hw_change(hw_event(hass, MODE, "manual", "auto", context=ctx))
        report = entries(ctrl, "report")[-1]
        assert report["entity"] == MODE and report["verified"] is True
        assert report["reason"] == "state report 33.0 s after write (expected auto)"

    run(scenario)


# ---------------------------------------------------------------------------
# _apply: batch order, schedule write order, own-write marking
# ---------------------------------------------------------------------------
def _full_decision(schedule):
    return L.Decision(status="frost", reason="test reason", mode="manual", speed="medium", switch=True,
                      heat_target=31.0, schedule=schedule, schedule_speed="medium",
                      schedule_reason="season/state change", frost_level=L.FROST)


def test_apply_batch_order(_env):
    async def scenario():
        hass, ctrl = await make()
        raw = ctrl._raw_schedule()
        schedule = L.schedule_for_pool([(540, 600), (1080, 1140), L.UNUSED], raw)
        d = _full_decision(schedule)
        await ctrl._apply(d, clock.now)
        writes = hass.services.writes()
        ents = [e for e, _v in writes]
        times = [e for e in ents if e.startswith("time.")]
        assert times and ents[:len(times)] == times  # schedule times first
        rest = writes[len(times):]
        assert rest == [(SPEEDS[0], "medium"), (SPEEDS[1], "medium"), (SPEEDS[2], "medium"),
                        (HEAT, "31.0"), (MODE, "manual"), (SPEED, "medium"), (SWITCH, "on")]
        # service per kind
        by_entity = {c["entity_id"]: (c["domain"], c["service"], c["data"]) for c in hass.services.calls}
        assert by_entity[HEAT] == ("number", "set_value", {"entity_id": HEAT, "value": 31.0})
        assert by_entity[SWITCH] == ("switch", "turn_on", {"entity_id": SWITCH})
        assert by_entity[times[0]][:2] == ("time", "set_value")
        assert set(by_entity[times[0]][2]) == {"entity_id", "time"}
        # 2 s pause between the single schedule writes
        assert _env == [2.0] * (len(times) - 1)
        # one pending batch with the final value of every touched entity
        assert len(ctrl._pending) == 1
        p = ctrl._pending[0]
        for i, (start, end) in enumerate(schedule):
            if STARTS[i] in p.written:
                assert p.written[STARTS[i]] == L.fmt_time(start)
            if ENDS[i] in p.written:
                assert p.written[ENDS[i]] == L.fmt_time(end)
        assert set(p.written) == set(ents)
        assert p.label == ", ".join(f"{e.split('.', 1)[1]}={v}" for e, v in p.written.items())
        assert p.previous[MODE] == "auto" and p.previous[SWITCH] == "off"
        assert ctrl._switch_on_at == clock.now
        # the pool has the planned schedule now
        assert ctrl._raw_schedule() == [tuple(iv) for iv in schedule]

    run(scenario)


def test_apply_schedule_write_order_never_overlaps():
    async def scenario():
        hass, ctrl = await make()
        # plain order would write 1_start=09:00 while 1_end is still 19:00: overlaps 06:00–11:00
        set_schedule(hass, [(1080, 1140), (1140, 1141), (360, 660)])
        desired = [(540, 570), (1140, 1141), (360, 480)]
        raw = ctrl._raw_schedule()
        current = [tuple(iv) for iv in raw]
        plan = L.plan_schedule_writes(current, desired, raw)
        assert plan
        expected = [((STARTS if fld == "start" else ENDS)[slot], L.fmt_time(minutes)) for slot, fld, minutes in plan]
        seen = []

        def on_write(entity_id, value, context):
            sched = [(a, b) if a is not None and b is not None else None for a, b in ctrl._raw_schedule()]
            seen.append(L.validate_schedule(sched))

        hass.services.on_write = on_write
        d = L.Decision(status="x", reason="r", schedule=desired, schedule_speed="slow")
        await ctrl._apply(d, clock.now)
        assert hass.services.writes() == expected == [
            (ENDS[2], "08:00:00"), (STARTS[0], "09:00:00"), (ENDS[0], "09:30:00")]
        assert all(problems == [] for problems in seen)
        assert ctrl._raw_schedule() == desired
        assert "schedule_order" not in actions(ctrl)  # only logged with the detailed log

    run(scenario)


def test_apply_schedule_plain_order_when_no_safe_order_exists(_env):
    async def scenario():
        hass, ctrl = await make()
        desired = [(540, 600), (1080, 1140), (600, 601)]
        assert L.plan_schedule_writes(list(WINTER), desired, list(WINTER)) is None
        d = L.Decision(status="x", reason="r", schedule=desired, schedule_speed="slow")
        await ctrl._apply(d, clock.now)
        assert hass.services.writes() == [
            (STARTS[0], "09:00:00"), (ENDS[0], "10:00:00"), (STARTS[1], "18:00:00"), (ENDS[1], "19:00:00"),
            (STARTS[2], "10:00:00"), (ENDS[2], "10:01:00")]
        order = entries(ctrl, "schedule_order")
        assert len(order) == 1 and order[0]["value"] == "plain order"
        assert order[0]["reason"] == "no write order without overlapping intervals found"
        assert _env == [2.0] * 5

    run(scenario)


def test_apply_detailed_log_shows_the_schedule_write_order():
    async def scenario():
        hass, ctrl = await make(detailed_log=True)
        set_schedule(hass, [(1080, 1140), (1140, 1141), (360, 660)])
        d = L.Decision(status="x", reason="why", schedule=[(540, 570), (1140, 1141), (360, 480)],
                       schedule_speed="slow", schedule_reason="season/state change")
        await ctrl._apply(d, clock.now)
        order = entries(ctrl, "schedule_order")
        assert len(order) == 1 and order[0]["reason"] == "write order without overlapping intervals"
        assert order[0]["value"] == ("pool_filtrationsintervall_3_ende=08:00 → pool_filtrationsintervall_1_start=09:00"
                                     " → pool_filtrationsintervall_1_ende=09:30")
        sets = entries(ctrl, "set")
        assert [e["entity"] for e in sets] == [ENDS[2], STARTS[0], ENDS[0]]
        assert sets[0]["reason"] == "why; schedule: season/state change"

    run(scenario)


def test_apply_marks_own_writes_before_the_service_call():
    async def scenario():
        hass, ctrl = await make()
        seen = []

        def on_write(entity_id, value, context):
            seen.append((
                entity_id,
                ctrl._own.is_own(entity_id, "other", (context.id, None), clock.now, ctrl._verify_window),
                set(ctrl._writing),
            ))

        hass.services.on_write = on_write
        d = L.Decision(status="frost", reason="r", mode="manual", speed="medium", switch=True, frost_level=L.FROST)
        await ctrl._apply(d, clock.now)
        assert [e for e, _own, _w in seen] == [MODE, SPEED, SWITCH]
        assert all(own for _e, own, _w in seen)
        assert all(writing == {MODE, SPEED, SWITCH} for _e, _own, writing in seen)
        assert ctrl._writing == set()
        # by value (cloud report with a foreign context) inside the verify window
        later = clock.now + timedelta(minutes=5)
        assert ctrl._own.is_own(MODE, "manual", ("foreign", None), later, ctrl._verify_window)

    run(scenario)


def test_apply_schedule_batch_marks_all_schedule_entities_as_writing():
    async def scenario():
        hass, ctrl = await make()
        seen = []
        hass.services.on_write = lambda e, v, c: seen.append(set(ctrl._writing))
        d = L.Decision(status="x", reason="r", schedule=[(60, 150), (270, 360), (780, 850)], schedule_speed="slow")
        await ctrl._apply(d, clock.now)
        assert hass.services.writes() == [(ENDS[2], "14:10:00")]
        assert seen == [set(STARTS + ENDS + SPEEDS)]

    run(scenario)


def test_apply_write_error_forgets_the_own_write_and_starts_the_backoff():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        hass.services.fail.add(MODE)
        await evaluate(hass, ctrl)
        assert ctrl._pending == []
        assert not ctrl._own.is_own(MODE, "auto", ("foreign", None), clock.now, ctrl._verify_window)
        failed = entries(ctrl, "write_failed")
        assert [(e["entity"], e["value"], e["current"]) for e in failed] == [(MODE, "auto", "manual")]
        retry = entries(ctrl, "retry_scheduled")
        assert [(e["entity"], e["value"], e["current"]) for e in retry] == [("mode", "12:30", "1")]
        assert retry[0]["reason"] == "attempt 1/4 failed → next attempt at 12:30"
        assert ctrl.status_attrs["retry"]["mode"]["failures"] == 1

        # waiting: no write, one retry_wait entry per waiting time
        hass.services.fail.clear()
        await evaluate(hass, ctrl, minutes=1)
        await evaluate(hass, ctrl, minutes=1)
        assert len(hass.services.writes()) == 1
        wait = entries(ctrl, "retry_wait")
        assert len(wait) == 1 and wait[0]["reason"] == "previous mode write failed → next attempt at 12:30"
        # next attempt at 12:30
        await evaluate(hass, ctrl, minutes=28)
        assert hass.services.writes()[-1] == (MODE, "auto") and len(hass.services.writes()) == 2

    run(scenario)


def test_apply_frost_writes_are_never_delayed_by_the_backoff():
    async def scenario():
        hass, ctrl = await make()
        for key in ("mode", "switch", "speed", "heat_target"):
            ctrl.backoff.failed(key, clock.now)
        d = L.Decision(status="frost", reason="r", mode="manual", speed="medium", switch=True, heat_target=31.0,
                       frost_level=L.FROST)
        await ctrl._apply(d, clock.now)
        assert hass.services.writes() == [(MODE, "manual"), (SPEED, "medium"), (SWITCH, "on")]
        assert [e["entity"] for e in entries(ctrl, "retry_wait")] == ["heat_target"]

    run(scenario)


def test_apply_waits_for_unavailable_entities_and_repairs_unknown_times():
    async def scenario():
        hass, ctrl = await make()
        # unavailable mode entity: no write
        hass.states.set(MODE, "unavailable")
        d = L.Decision(status="x", reason="r", mode="manual")
        await ctrl._apply(d, clock.now)
        assert hass.services.writes() == []
        hass.states.set(MODE, "auto")

        # one schedule entity unavailable: no part of the schedule is written
        hass.states.set(ENDS[1], "unavailable")
        d = L.Decision(status="x", reason="r", schedule=[(60, 150), (270, 370), (780, 850)], schedule_speed="slow")
        await ctrl._apply(d, clock.now)
        assert hass.services.writes() == []

        # an 'unknown' interval time is overwritten (repair)
        hass.states.set(ENDS[1], "unknown")
        d = L.Decision(status="x", reason="r", schedule=list(WINTER), schedule_speed="slow", schedule_repair=True,
                       schedule_problems=["interval 2 is incomplete"])
        await ctrl._apply(d, clock.now)
        assert hass.services.writes() == [(ENDS[1], "06:00:00")]
        repair = entries(ctrl, "schedule_repair")
        assert repair[0]["reason"] == "pool schedule is invalid (interval 2 is incomplete) → repair write"

    run(scenario)


def test_apply_failed_time_write_leaves_the_speeds_alone():
    async def scenario():
        hass, ctrl = await make()
        hass.services.fail.add(ENDS[2])
        d = L.Decision(status="x", reason="r", schedule=[(60, 150), (270, 360), (780, 850)], schedule_speed="medium")
        await ctrl._apply(d, clock.now)
        assert hass.services.writes() == [(ENDS[2], "14:10:00")]  # attempted, speeds not written
        assert ctrl._pending == []
        assert ctrl.backoff.failures("schedule", clock.now) == 1

    run(scenario)


def test_schedule_rewrite_day_markers_are_set_on_verification():
    async def scenario():
        hass, ctrl = await make()
        d = L.Decision(status="x", reason="r", schedule=[(60, 150), (270, 360), (780, 850)], schedule_speed="slow",
                       schedule_by_threshold=True, schedule_by_structure=True)
        await ctrl._apply(d, clock.now)
        assert ctrl._pending[0].tags == {"threshold", "structure"}
        assert ctrl.last_threshold_rewrite_day is None
        clock.tick(seconds=181)
        await ctrl._verify(d, clock.now)
        assert ctrl.last_threshold_rewrite_day == "2026-12-09"
        assert ctrl.last_structure_rewrite_day == "2026-12-09"

    run(scenario)


# ---------------------------------------------------------------------------
# _verify: verified / reverted / re-apply / backoff
# ---------------------------------------------------------------------------
def test_verify_verified_then_watched_for_a_late_revert():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        ctrl.backoff.failed("mode", clock.now - timedelta(hours=1))
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, seconds=60)
        assert "verified" not in actions(ctrl)  # settle time not over
        await evaluate(hass, ctrl, seconds=121)
        verified = entries(ctrl, "verified")
        assert len(verified) == 1 and verified[0]["verified"] is True
        assert verified[0]["value"] == "pool_pumpenmodus=auto"
        assert verified[0]["reason"] == "read-back OK after 181 s (settle 180 s, unavailable 0 s)"
        reset = entries(ctrl, "retry_reset")
        assert reset[-1]["reason"] == "mode write verified → retry counter reset"
        assert ctrl.backoff.failures("mode", clock.now) == 0
        assert ctrl.stats.events[-1] == {"at": clock.now.isoformat(timespec="seconds"),
                                         "written": "pool_pumpenmodus=auto", "unavailable_s": 0.0,
                                         "verified_s": 181.0, "result": "verified"}
        # still watched (not blocking new writes), dropped after 2 × settle
        assert len(ctrl._pending) == 1 and ctrl._pending[0].verified_at == clock.now
        assert ctrl.status_attrs["pending_verifications"] == []
        assert 181.0 in [t["delay"] for t in hass.timers]
        await evaluate(hass, ctrl, seconds=200)
        assert len(ctrl._pending) == 1
        await evaluate(hass, ctrl, seconds=161)
        assert ctrl._pending == []
        assert len(entries(ctrl, "verified")) == 1 and len(ctrl.stats.events) == 1

    run(scenario)


def test_verify_counts_the_time_the_pool_was_unavailable():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl)
        hass.states.set(MODE, "unavailable")
        await evaluate(hass, ctrl, seconds=10)
        hass.states.set(MODE, "auto")
        await evaluate(hass, ctrl, seconds=50)
        await evaluate(hass, ctrl, seconds=181)
        assert ctrl.stats.events[-1]["result"] == "verified"
        assert ctrl.stats.events[-1]["unavailable_s"] == 50.0

    run(scenario)


def test_verify_revert_reapplies_once_then_fails_into_the_backoff():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl)  # write auto
        await evaluate(hass, ctrl, seconds=10)  # read-back matches
        hass.states.set(MODE, "manual")  # the pool reverts
        await evaluate(hass, ctrl, seconds=30)
        assert "verify_failed" not in actions(ctrl)  # not stable yet
        await evaluate(hass, ctrl, seconds=190)
        failed = entries(ctrl, "verify_failed")
        assert len(failed) == 1 and failed[0]["entity"] == MODE and failed[0]["verified"] is False
        assert failed[0]["reason"] == (
            f"pool reverted the write after 230 s: {MODE}: wrote auto, pool reports manual again")
        reapply = entries(ctrl, "reapply")
        assert len(reapply) == 1
        assert reapply[0]["reason"] == "pool reverted, re-applied once (pool_pumpenmodus=auto)"
        assert hass.services.writes() == [(MODE, "auto"), (MODE, "auto")]
        assert ctrl.stats.events[-1]["result"] == "reverted"
        p = ctrl._pending[0]
        assert p.reapplied and p.written_at == clock.now

        await evaluate(hass, ctrl, seconds=10)
        hass.states.set(MODE, "manual")  # reverted again
        await evaluate(hass, ctrl, seconds=10)
        await evaluate(hass, ctrl, seconds=200)
        assert ctrl._pending == []
        assert [e["result"] for e in ctrl.stats.events] == ["reverted", "reverted", "failed"]
        assert len(entries(ctrl, "verify_failed")) == 3
        assert entries(ctrl, "verify_failed")[-1]["reason"] == f"{MODE}: wrote auto, reads manual"
        retry = entries(ctrl, "retry_scheduled")
        assert len(retry) == 1 and retry[0]["entity"] == "mode"
        assert ctrl.backoff.failures("mode", clock.now) == 1
        assert notifications(hass) == []  # a notification only when the attempts are used up
        assert len(hass.services.writes()) == 2
        # backoff: no new write on the next evaluation
        await evaluate(hass, ctrl, minutes=1)
        assert len(hass.services.writes()) == 2 and len(entries(ctrl, "retry_wait")) == 1

    run(scenario)


def test_verify_reapplies_a_value_that_never_arrived_then_fails_at_the_timeout():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        hass.services.ignore.add(MODE)  # the pool never takes the value
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, seconds=10)
        await evaluate(hass, ctrl, seconds=180)
        reapply = entries(ctrl, "reapply")
        assert len(reapply) == 1 and reapply[0]["entity"] == MODE
        assert reapply[0]["reason"] == "read-back differs, re-applied once (pool_pumpenmodus=auto)"
        assert hass.services.writes() == [(MODE, "auto"), (MODE, "auto")]
        await evaluate(hass, ctrl, minutes=5)
        assert len(hass.services.writes()) == 2 and len(ctrl._pending) == 1
        await evaluate(hass, ctrl, minutes=7)  # 15 min after the write
        assert ctrl._pending == []
        assert ctrl.stats.events[-1]["result"] == "failed" and ctrl.stats.events[-1]["verified_s"] is None
        assert entries(ctrl, "verify_failed")[-1]["reason"] == f"{MODE}: wrote auto, reads manual"
        assert ctrl.backoff.failures("mode", clock.now) == 1

    run(scenario)


def test_verify_skips_a_reapply_the_decision_no_longer_wants():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        hass.services.ignore.add(MODE)
        await evaluate(hass, ctrl)
        other = L.Decision(status="x", reason="r", mode="manual")
        clock.tick(seconds=10)
        await ctrl._verify(other, clock.now)
        clock.tick(seconds=180)
        await ctrl._verify(other, clock.now)
        skipped = entries(ctrl, "reapply_skipped")
        assert len(skipped) == 1 and skipped[0]["reason"] == (
            "read-back differs, but the current decision no longer wants these values (pool_pumpenmodus=auto)")
        assert ctrl._pending == [] and len(hass.services.writes()) == 1

    run(scenario)


def test_verify_failure_during_frost_notifies_without_backoff():
    async def scenario():
        hass, ctrl = await make()
        set_outdoor(hass, "0.5")
        hass.services.ignore.update({MODE, SWITCH})
        await evaluate(hass, ctrl)
        assert ctrl.status == L.STATUS_FROST
        assert hass.services.writes() == [(MODE, "manual"), (SWITCH, "on")]
        set_outdoor(hass, "0.5")
        await evaluate(hass, ctrl, minutes=15)
        assert "verify_failed" in actions(ctrl)
        assert ctrl.backoff.entries == {}
        assert f"{K.DOMAIN}_verify_failed" in notifications(hass)
        # frost: written again on the next check
        writes = len(hass.services.writes())
        set_outdoor(hass, "0.5")
        await evaluate(hass, ctrl, minutes=1)
        assert hass.services.writes()[writes:writes + 2] == [(MODE, "manual"), (SWITCH, "on")]

    run(scenario)


def test_attempts_used_up_notifies_once_for_the_day():
    async def scenario():
        hass, ctrl = await make()
        d = L.Decision(status="x", reason="r")
        for _ in range(3):
            await ctrl._attempt_failed("mode", d, clock.now, "details")
        assert notifications(hass) == []
        await ctrl._attempt_failed("mode", d, clock.now, "details")
        await ctrl._attempt_failed("mode", d, clock.now, "details")
        assert notifications(hass) == [f"{K.DOMAIN}_retry_exhausted_mode_2026-12-09"]
        last = entries(ctrl, "retry_exhausted")[0]
        assert last["reason"] == "4 attempts failed today → no further mode write until tomorrow (or a state change)"
        assert ctrl.backoff.gave_up("mode", clock.now)
        # waiting text when the attempts are used up
        hass.states.set(MODE, "manual")
        await ctrl._apply(L.Decision(status="x", reason="r", mode="auto"), clock.now)
        assert entries(ctrl, "retry_wait")[0]["reason"] == (
            "previous mode write failed → next attempt tomorrow (attempts used up)")
        assert hass.services.writes() == []

    run(scenario)


def test_state_change_resets_the_retry_counters():
    async def scenario():
        hass, ctrl = await make()
        ctrl.backoff.failed("schedule", clock.now)
        set_outdoor(hass, "0.5")  # frost entry
        await evaluate(hass, ctrl)
        reset = entries(ctrl, "retry_reset")
        assert reset[0]["value"] == "schedule" and reset[0]["reason"] == "state change → retry counters reset"
        assert ctrl.backoff.entries == {}

    run(scenario)


# ---------------------------------------------------------------------------
# Manual-change detection (_on_hw_change)
# ---------------------------------------------------------------------------
def test_foreign_change_starts_a_manual_hold():
    async def scenario():
        hass, ctrl = await make()
        await evaluate(hass, ctrl)
        ctrl._on_hw_change(hw_event(hass, MODE, "auto", "manual"))
        assert ctrl.hold_until == START + timedelta(minutes=120) and ctrl.hold_active
        entry = entries(ctrl, "manual_change")[0]
        assert (entry["entity"], entry["value"], entry["current"]) == (MODE, "manual", "auto")
        assert entry["reason"] == "changed at the pool/app → manual hold until 14:00"
        assert [t["delay"] for t in hass.pending_timers()] == [2]
        # hold: no writes, status manual_hold
        await evaluate(hass, ctrl, minutes=1)
        assert ctrl.status == L.STATUS_MANUAL_HOLD and hass.services.writes() == []
        assert ctrl.status_attrs["manual_hold_until"] == ctrl.hold_until.isoformat()
        # expiry → automatic again
        clock.tick(minutes=120)
        set_outdoor(hass, "5.0")
        await evaluate(hass, ctrl)
        assert ctrl.hold_until is None
        assert entries(ctrl, "hold_end")[0]["reason"] == "manual hold expired → automatic"
        assert hass.services.writes() == [(MODE, "auto")]

    run(scenario)


def test_cancel_hold():
    async def scenario():
        hass, ctrl = await make()
        ctrl.cancel_hold()
        assert ctrl.log == type(ctrl.log)(maxlen=ctrl.log.maxlen)  # nothing to cancel
        ctrl._on_hw_change(hw_event(hass, SPEED, "slow", "high"))
        assert ctrl.hold_active
        ctrl.cancel_hold()
        await hass.drain()
        assert ctrl.hold_until is None
        assert entries(ctrl, "hold_end")[0]["reason"] == "manual hold cancelled"

    run(scenario)


def test_own_write_is_no_manual_change():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl)
        ctx = hass.services.calls[0]["context"]
        # the state report of our own write (same context)
        ctrl._on_hw_change(hw_event(hass, MODE, "manual", "auto", context=ctx))
        assert ctrl.hold_until is None
        # the check-back timer of the write is still pending: delayed requests are coalesced
        assert [t["delay"] for t in hass.pending_timers()] == [181.0]
        # a child context of our write
        ctrl._on_hw_change(hw_event(hass, MODE, "manual", "auto", context=Context(parent_id=ctx.id)))
        # cloud report with a foreign context but our value, inside the verify window
        clock.tick(minutes=5)
        ctrl._on_hw_change(hw_event(hass, MODE, "manual", "auto"))
        assert ctrl.hold_until is None and "manual_change" not in actions(ctrl)
        # after the window the same value from a foreign context is a manual change
        clock.tick(minutes=11)
        ctrl._pending = []
        ctrl._on_hw_change(hw_event(hass, MODE, "manual", "auto"))
        assert ctrl.hold_active

    run(scenario)


def test_revert_during_verification_is_no_manual_change():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl)
        clock.tick(seconds=30)
        # the pool goes back to the value before our write (foreign context)
        ctrl._on_hw_change(hw_event(hass, MODE, "auto", "manual"))
        assert ctrl.hold_until is None and "manual_change" not in actions(ctrl)
        # a third value is a manual change
        ctrl._on_hw_change(hw_event(hass, MODE, "manual", "heat"))
        assert ctrl.hold_active

    run(scenario)


def test_switch_changes_with_the_mode_in_flight_or_in_auto_are_no_manual_change():
    async def scenario():
        hass, ctrl = await make()
        # auto mode: the pool switches filtration by its schedule
        ctrl._on_hw_change(hw_event(hass, SWITCH, "off", "on"))
        assert ctrl.hold_until is None
        # manual mode, but our mode write is still in flight
        hass.states.set(MODE, "manual")
        await evaluate(hass, ctrl)  # writes mode auto, pending
        hass.states.set(MODE, "manual")
        ctrl._on_hw_change(hw_event(hass, SWITCH, "on", "off"))
        assert ctrl.hold_until is None
        # mode entity in the running write batch
        ctrl._pending = []
        ctrl._writing = {MODE}
        ctrl._on_hw_change(hw_event(hass, SWITCH, "off", "on"))
        assert ctrl.hold_until is None
        # manual mode, nothing in flight: a foreign switch change is manual
        ctrl._writing = set()
        ctrl._on_hw_change(hw_event(hass, SWITCH, "on", "off"))
        assert ctrl.hold_active

    run(scenario)


def test_entity_of_the_running_batch_and_unavailable_changes_are_no_manual_change():
    async def scenario():
        hass, ctrl = await make()
        ctrl._writing = {SPEED}
        ctrl._on_hw_change(hw_event(hass, SPEED, "slow", "high"))
        ctrl._writing = set()
        ctrl._on_hw_change(hw_event(hass, SPEED, "high", "unavailable"))
        ctrl._on_hw_change(hw_event(hass, SPEED, "unavailable", "slow"))
        ctrl._on_hw_change(hw_event(hass, SPEED, "unknown", "slow"))
        timers = len(hass.pending_timers())
        ctrl._on_hw_change(hw_event(hass, SPEED, "slow", "slow"))
        ctrl._on_hw_change(Event({"old_state": None, "new_state": hass.states.get(SPEED)}))
        assert len(hass.pending_timers()) == timers
        assert ctrl.hold_until is None and actions(ctrl) == []

    run(scenario)


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------
def test_notify_and_resolve_once_per_key():
    async def scenario():
        hass, ctrl = await make(cfg={K.CONF_NOTIFY_SERVICE: "notify.mobile_app_phone"})
        await ctrl._notify("k", "Title", "Message", high=True)
        await ctrl._notify("k", "Title", "Message", high=True)
        created = hass.services.by_domain("persistent_notification", "create")
        assert len(created) == 1 and created[0]["blocking"] is False
        assert created[0]["data"] == {"title": "Title", "message": "Message",
                                      "notification_id": f"{K.DOMAIN}_k"}
        pushed = hass.services.by_domain("notify")
        assert len(pushed) == 1 and pushed[0]["service"] == "mobile_app_phone" and pushed[0]["blocking"] is True
        assert pushed[0]["data"] == {"title": "Title", "message": "Message", "data": {
            "priority": "high", "ttl": 0, "push": {"interruption-level": "time-sensitive"}}}
        note = entries(ctrl, "notify")
        assert len(note) == 1 and (note[0]["value"], note[0]["reason"]) == ("Title", "Message")

        await ctrl._resolve("k", "thing", "fine again")
        await ctrl._resolve("k", "thing", "fine again")
        assert notifications(hass, "dismiss") == [f"{K.DOMAIN}_k"]
        resolved = entries(ctrl, "resolved")
        assert len(resolved) == 1 and (resolved[0]["value"], resolved[0]["reason"]) == ("thing", "fine again")
        # a new episode notifies again; without `high` no data block
        await ctrl._notify("k", "Title", "Message")
        assert len(hass.services.by_domain("persistent_notification", "create")) == 2
        assert hass.services.by_domain("notify")[-1]["data"] == {"title": "Title", "message": "Message"}
        await ctrl._resolve("unknown", "x", "y")
        assert len(notifications(hass, "dismiss")) == 1

    run(scenario)


def test_notify_service_fallback_without_data_and_no_service():
    async def scenario():
        hass, ctrl = await make(cfg={K.CONF_NOTIFY_SERVICE: "notify.x"})
        hass.services.fail_services.add(("notify", "x"))
        await ctrl._notify("k", "T", "M", high=True)  # both attempts fail: only a warning
        pushed = hass.services.by_domain("notify")
        assert [("data" in c["data"]) for c in pushed] == [True, False]

        hass2, ctrl2 = await make()
        await ctrl2._notify("k", "T", "M", high=True)
        assert hass2.services.by_domain("notify") == []
        assert len(hass2.services.by_domain("persistent_notification", "create")) == 1

    run(scenario)


def test_no_outdoor_source_notifies_and_resolves():
    async def scenario():
        hass, ctrl = await make()
        for ent in (OUTDOOR, WEATHER, GARAGE):
            hass.states.set(ent, "unavailable")
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, minutes=1)
        assert ctrl.status == L.STATUS_FROST and ctrl.status_attrs["outdoor_temp"] is None
        assert ctrl.status_attrs["outdoor_skipped"] == [f"{e}: unavailable" for e in (OUTDOOR, WEATHER, GARAGE)]
        assert notifications(hass) == [f"{K.DOMAIN}_no_source"]
        note = entries(ctrl, "notify")[0]
        assert note["value"] == "Smart Pool: no outdoor temperature"
        assert note["reason"] == (
            f"No valid outdoor temperature source ({OUTDOOR}: unavailable; {WEATHER}: unavailable; "
            f"{GARAGE}: unavailable). Frost protection runs the pump continuously.")
        set_outdoor(hass, "5.0")
        await evaluate(hass, ctrl, minutes=1)
        assert notifications(hass, "dismiss") == [f"{K.DOMAIN}_no_source"]
        assert entries(ctrl, "resolved")[0]["reason"] == f"source {OUTDOOR} valid again"

    run(scenario)


def test_pool_offline_during_frost_notifies_after_the_verify_window():
    async def scenario():
        hass, ctrl = await make()
        set_outdoor(hass, "0.5")
        for ent in (MODE, SWITCH, SPEED):
            hass.states.set(ent, "unavailable")
        await evaluate(hass, ctrl)
        assert ctrl.status_attrs["pool_available"] is False and notifications(hass) == []
        set_outdoor(hass, "0.5")
        await evaluate(hass, ctrl, minutes=15)
        assert notifications(hass) == [f"{K.DOMAIN}_offline_frost"]
        assert entries(ctrl, "notify")[0]["reason"] == (
            "The Vistapool entities have been unavailable since 12:00 while frost protection is needed.")
        for ent, val in ((MODE, "manual"), (SWITCH, "on"), (SPEED, "slow")):
            hass.states.set(ent, val)
        await evaluate(hass, ctrl, minutes=1)
        assert notifications(hass, "dismiss") == [f"{K.DOMAIN}_offline_frost"]
        assert ctrl._pool_unavailable_since is None

    run(scenario)


def test_schedule_problem_is_logged_once_per_episode():
    async def scenario():
        hass, ctrl = await make(test_mode=True)
        hass.states.set(ENDS[1], "unknown")
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, minutes=1)
        problems = entries(ctrl, "schedule_problem")
        assert len(problems) == 1 and problems[0]["reason"] == "pool schedule is invalid"
        assert ctrl.status_attrs["schedule_problems"] == ctrl.decision.schedule_problems != []
        assert ctrl.status_attrs["active_schedule"][1] == "invalid"
        hass.states.set(ENDS[1], "06:00:00")
        await evaluate(hass, ctrl, minutes=1)
        hass.states.set(ENDS[1], "unknown")
        await evaluate(hass, ctrl, minutes=1)
        assert len(entries(ctrl, "schedule_problem")) == 2

    run(scenario)


def test_no_schedule_problem_while_the_schedule_is_not_readable():
    async def scenario():
        hass, ctrl = await make()
        for ent in STARTS + ENDS + SPEEDS:
            hass.states.set(ent, "unavailable")
        await evaluate(hass, ctrl)
        assert "schedule_problem" not in actions(ctrl) and hass.services.writes() == []
        assert ctrl.status_attrs["schedule_problems"] == []

    run(scenario)


# ---------------------------------------------------------------------------
# Frost: entry, override of a manual hold, pump check
# ---------------------------------------------------------------------------
def test_frost_entry_writes_manual_slow_on():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(SPEED, "high")
        set_outdoor(hass, "1.9")
        await evaluate(hass, ctrl)
        assert ctrl.status == L.STATUS_FROST and ctrl.frost_level == L.FROST
        assert hass.services.writes() == [(MODE, "manual"), (SPEED, "slow"), (SWITCH, "on")]
        assert ctrl.status_attrs["frost_level"] == "frost"
        assert ctrl._payload()["frost_level"] == "frost"

    run(scenario)


def test_frost_overrides_a_manual_hold_that_would_stop_the_pump():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(POWER, "400")
        set_outdoor(hass, "0.5")
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, seconds=181)  # verified
        # later (after the late-revert watch and the own-write window) the user changes the pool
        clock.tick(minutes=20)
        set_outdoor(hass, "0.5")
        await evaluate(hass, ctrl)
        assert ctrl._pending == []
        ctrl._on_hw_change(hw_event(hass, SWITCH, "on", "off"))
        assert ctrl.hold_active
        writes = len(hass.services.writes())
        await evaluate(hass, ctrl, seconds=2)
        assert ctrl.decision.frost_overrides_hold is True and ctrl.status == L.STATUS_FROST
        assert hass.services.writes()[writes:] == [(SWITCH, "on")]
        override = entries(ctrl, "frost_override")
        assert len(override) == 1
        assert (override[0]["entity"], override[0]["value"], override[0]["current"]) == (SWITCH, "on", "off")
        assert "frost protection overrides the hold" in override[0]["reason"]
        assert ctrl.hold_active  # the hold itself stays

    run(scenario)


def test_frost_respects_a_hold_while_the_pump_runs():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(POWER, "400")
        set_outdoor(hass, "0.5")
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, seconds=181)  # verified
        # later (after the late-revert watch and the own-write window) the user changes the pool
        clock.tick(minutes=20)
        set_outdoor(hass, "0.5")
        await evaluate(hass, ctrl)
        assert ctrl._pending == []
        ctrl._on_hw_change(hw_event(hass, SPEED, "slow", "high"))  # user raises the speed
        writes = len(hass.services.writes())
        await evaluate(hass, ctrl, seconds=2)
        assert ctrl.decision.frost_overrides_hold is False
        assert hass.services.writes()[writes:] == [] and "frost_override" not in actions(ctrl)

    run(scenario)


def test_pump_check_reapplies_and_notifies_when_the_pump_draws_no_power():
    async def scenario():
        hass, ctrl = await make()
        set_outdoor(hass, "0.5")
        await evaluate(hass, ctrl)
        assert ctrl.pump_expected is True and ctrl.pump_verified is False and ctrl.pump_power == 0.0
        assert ctrl._pump_check_started == START and ctrl._pump_check_stage == 1
        writes = len(hass.services.writes())
        await evaluate(hass, ctrl, seconds=30)
        assert len(hass.services.writes()) == writes  # verify time not over
        await evaluate(hass, ctrl, seconds=31)
        assert hass.services.writes()[writes:] == [(MODE, "manual"), (SWITCH, "on")]
        reapply = entries(ctrl, "pump_reapply")
        assert len(reapply) == 1 and reapply[0]["reason"] == "pump draws 0 W < 150 W after 60 s → re-applied"
        assert notifications(hass) == []
        await evaluate(hass, ctrl, seconds=61)
        assert notifications(hass) == [f"{K.DOMAIN}_pump_not_running"]
        note = entries(ctrl, "notify")[0]
        assert note["value"] == "Smart Pool: PUMP NOT RUNNING"
        assert note["reason"] == (
            f"The pool pump should run ({ctrl.decision.reason}) but draws 0 W (< 150 W). Retrying every minute.")
        assert len(entries(ctrl, "pump_reapply")) == 2
        hass.states.set(POWER, "480")
        await evaluate(hass, ctrl, seconds=30)
        assert ctrl.pump_verified is True
        assert notifications(hass, "dismiss") == [f"{K.DOMAIN}_pump_not_running"]
        assert entries(ctrl, "resolved")[0]["reason"] == "pump draws 480 W again"
        assert ctrl._pump_check_started is None and ctrl._pump_check_stage == 0

    run(scenario)


def test_pump_check_in_test_mode_only_notifies():
    async def scenario():
        hass, ctrl = await make(test_mode=True)
        set_outdoor(hass, "0.5")
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, seconds=61)
        await evaluate(hass, ctrl, seconds=61)
        assert hass.services.writes() == []
        assert notifications(hass) == [f"{K.DOMAIN}_pump_not_running"]
        assert entries(ctrl, "notify")[0]["reason"].endswith(
            "Test mode is on: the integration does not switch the pump.")
        assert "pump_reapply" not in actions(ctrl)

    run(scenario)


def test_pump_is_not_expected_without_frost():
    async def scenario():
        hass, ctrl = await make()
        await evaluate(hass, ctrl)
        assert ctrl.pump_expected is False and ctrl.pump_verified is False
        hass.states.set(POWER, "300")
        await evaluate(hass, ctrl, minutes=1)
        assert ctrl.pump_verified is True and ctrl.pump_power == 300.0

    run(scenario)


# ---------------------------------------------------------------------------
# v1.0.10: startup / frost-exit rules, fallback offset
# ---------------------------------------------------------------------------
def test_restored_frost_level_is_kept_during_startup_then_exits_after_the_delay():
    async def scenario():
        hass, ctrl = await make(running=False, store={"frost_level": "frost"})
        hass.states.set(MODE, "manual")
        hass.states.set(SWITCH, "on")
        hass.states.set(POWER, "400")
        await evaluate(hass, ctrl)  # outdoor 5.0 ≥ 3.0, but HA has not started
        assert ctrl.frost_level == L.FROST and ctrl.status == L.STATUS_FROST
        assert ctrl.decision.frost_exit_blocked is True and ctrl.frost_exit_since is None
        assert "no frost exit during startup" in ctrl.decision.reason
        assert hass.services.writes() == []

        started = [action for name, action in hass.bus.listeners if name == "homeassistant_started"][0]
        started(Event({}))
        await hass.drain()
        assert ctrl.frost_level == L.FROST and ctrl.frost_exit_since == START
        assert ctrl.decision.frost_exit_wait_min == 10 and "frost exit in 10 min" in ctrl.decision.reason
        assert ctrl._payload()["frost_exit_since"] == START.isoformat()
        assert hass.services.writes() == []  # pool already in the frost state

        set_outdoor(hass, "5.0")
        await evaluate(hass, ctrl, minutes=9)
        assert ctrl.frost_level == L.FROST and ctrl.decision.frost_exit_wait_min == 1
        set_outdoor(hass, "5.0")
        await evaluate(hass, ctrl, minutes=1)
        assert ctrl.frost_level == L.FROST_NONE and ctrl.status == L.STATUS_WINTER_NORMAL
        assert ctrl.frost_exit_since is None
        assert hass.services.writes() == [(MODE, "auto")]
        state = entries(ctrl, "state")[-1]
        assert (state["value"], state["current"]) == ("winter_normal", "frost")

    run(scenario)


def test_frost_exit_wait_restarts_when_it_gets_cold_again():
    async def scenario():
        hass, ctrl = await make(store={"frost_level": "frost"})
        hass.states.set(MODE, "manual")
        hass.states.set(SWITCH, "on")
        await evaluate(hass, ctrl)
        assert ctrl.frost_exit_since == START
        set_outdoor(hass, "2.5")  # below frost temp + hysteresis
        await evaluate(hass, ctrl, minutes=5)
        assert ctrl.frost_exit_since is None and ctrl.frost_level == L.FROST
        set_outdoor(hass, "5.0")
        await evaluate(hass, ctrl, minutes=1)
        assert ctrl.frost_exit_since == clock.now

    run(scenario)


def test_no_frost_exit_while_the_pool_is_not_available():
    async def scenario():
        hass, ctrl = await make(store={"frost_level": "frost"})
        for ent in (MODE, SWITCH, SPEED):
            hass.states.set(ent, "unavailable")
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, minutes=11)
        assert ctrl.frost_level == L.FROST and ctrl.decision.frost_exit_blocked is True
        assert ctrl.frost_exit_since is None

    run(scenario)


def test_frost_entry_is_possible_before_ha_has_started():
    async def scenario():
        hass, ctrl = await make(running=False)
        set_outdoor(hass, "0.0")
        await evaluate(hass, ctrl)
        assert ctrl.frost_level == L.FROST and hass.services.writes() == []

    run(scenario)


def test_fallback_sensor_offset():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(OUTDOOR, "unavailable")
        hass.states.set(WEATHER, "unavailable")
        hass.states.set(GARAGE, "2.95")
        await evaluate(hass, ctrl)
        assert ctrl.status_attrs["outdoor_temp"] == 1.45 and ctrl.status_attrs["outdoor_source"] == GARAGE
        assert ctrl.status_attrs["outdoor_skipped"] == [f"{OUTDOOR}: unavailable", f"{WEATHER}: unavailable"]
        assert ctrl.frost_level == L.FROST
        assert "(fallback sensor 2.95 °C − 1.5 °C offset)" in ctrl.decision.reason
        assert notifications(hass) == []

    run(scenario)


def test_outdoor_source_chain_weather_entity_and_stale_sensor():
    async def scenario():
        hass, ctrl = await make()
        hass.states.set(OUTDOOR, "4.0", last_updated=START - timedelta(minutes=121))
        await evaluate(hass, ctrl)
        assert ctrl.status_attrs["outdoor_source"] == WEATHER and ctrl.status_attrs["outdoor_temp"] == 5.5
        assert ctrl.status_attrs["outdoor_skipped"] == [f"{OUTDOOR}: stale (121 min)"]

    run(scenario)


# ---------------------------------------------------------------------------
# 1.0.12: startup grace period for frost entry from the fallback sensor alone
# ---------------------------------------------------------------------------
def _fallback_only(hass, garage):
    hass.states.set(OUTDOOR, "unavailable")
    hass.states.set(WEATHER, "unavailable")
    hass.states.set(GARAGE, garage)


def _fire_started(hass):
    started = [action for name, action in hass.bus.listeners if name == "homeassistant_started"][0]
    started(Event({}))


def test_startup_fallback_only_then_primary_source_no_frost_entry():
    """Live sequence 2026-12-13 13:42:53: garage 2.60 − 1.5 = 1.1 °C, Netatmo 4.7 °C 2 s later."""
    async def scenario():
        hass, ctrl = await make(running=False, store={"frost_level": "none"})
        _fallback_only(hass, "2.60")
        await evaluate(hass, ctrl)
        assert ctrl.frost_level == L.FROST_NONE and ctrl.status == L.STATUS_WAITING_UNAVAILABLE
        assert ctrl.decision.reason.startswith("startup: waiting for primary outdoor source, 180 s")
        assert hass.services.writes() == []

        set_outdoor(hass, "4.7")
        await evaluate(hass, ctrl, seconds=2)
        assert ctrl.frost_level == L.FROST_NONE and ctrl.status == L.STATUS_WINTER_NORMAL
        _fire_started(hass)
        await hass.drain()
        assert ctrl.status == L.STATUS_WINTER_NORMAL and hass.services.writes() == []
        assert "frost" not in [e["value"] for e in entries(ctrl, "state")]

    run(scenario)


def test_startup_fallback_only_for_the_whole_grace_period_enters_frost():
    async def scenario():
        hass, ctrl = await make(running=False)
        _fallback_only(hass, "2.60")
        await evaluate(hass, ctrl)
        _fire_started(hass)
        await hass.drain()
        assert ctrl.status == L.STATUS_WAITING_UNAVAILABLE and hass.services.writes() == []
        await evaluate(hass, ctrl, minutes=2)
        assert ctrl.frost_level == L.FROST_NONE and "60 s" in ctrl.decision.reason
        assert hass.services.writes() == []
        await evaluate(hass, ctrl, minutes=1)
        assert ctrl.frost_level == L.FROST and ctrl.status == L.STATUS_FROST
        assert (MODE, "manual") in hass.services.writes() and (SWITCH, "on") in hass.services.writes()

    run(scenario)


def test_startup_frost_before_restart_is_kept_with_fallback_only():
    async def scenario():
        hass, ctrl = await make(running=False, store={"frost_level": "frost"})
        _fallback_only(hass, "2.60")
        await evaluate(hass, ctrl)
        assert ctrl.frost_level == L.FROST and ctrl.status == L.STATUS_FROST
        assert ctrl.decision.frost_entry_waiting is False

    run(scenario)


def test_startup_grace_zero_and_reload_while_running_enter_frost_at_once():
    async def scenario():
        hass, ctrl = await make(running=False, cfg={K.CONF_STARTUP_GRACE_MIN: 0})
        _fallback_only(hass, "2.60")
        await evaluate(hass, ctrl)
        assert ctrl.frost_level == L.FROST
        hass, ctrl = await make(running=True)  # integration reload: no HA start, no grace
        _fallback_only(hass, "2.60")
        await evaluate(hass, ctrl)
        assert ctrl.frost_level == L.FROST

    run(scenario)


# ---------------------------------------------------------------------------
# 1.1.1: the pool loses its schedule after a write (live 2026-12-22 00:05)
# ---------------------------------------------------------------------------
def _times(hass):
    return [hass.states.get(e).state for pair in zip(STARTS, ENDS) for e in pair]


async def _write_plan_with_interval_3_kept(hass, ctrl):
    """Pool 1 = 00:30-01:15, 2 = 10:30-13:00, 3 = 13:00-14:00 → plan writes slots 1 and 2 only."""
    set_schedule(hass, [(30, 75), (630, 780), (780, 840)])
    await evaluate(hass, ctrl)
    p = ctrl._pending[0]
    assert STARTS[2] not in p.written and ENDS[2] not in p.written
    assert p.others == {STARTS[2]: "13:00:00", ENDS[2]: "14:00:00"}
    return p


def test_revert_with_a_lost_untouched_interval_reapplies_the_complete_schedule():
    async def scenario():
        hass, ctrl = await make()
        await _write_plan_with_interval_3_kept(hass, ctrl)
        first = len(hass.services.writes())
        await evaluate(hass, ctrl, seconds=10)  # read-back matches
        # the pool resets: 3 (not written) → 00:00:01, 2 → 00:00:00-18:12:16, 1 → 00:00:00-00:00:00
        for ent, val in ((STARTS[2], "00:00:01"), (ENDS[2], "00:00:01"), (STARTS[1], "00:00:00"),
                         (ENDS[1], "18:12:16"), (STARTS[0], "00:00:00"), (ENDS[0], "00:00:00")):
            hass.states.set(ent, val)
        await evaluate(hass, ctrl, seconds=10)
        lost = entries(ctrl, "schedule_lost")
        assert len(lost) == 1 and lost[0]["entity"] == f"{STARTS[2]}, {ENDS[2]}"
        assert lost[0]["reason"].endswith(
            "pool reports 1: 00:00:00-00:00:00, 2: 00:00:00-18:12:16, 3: 00:00:01-00:00:01")
        assert len(hass.services.writes()) == first  # nothing written before the settle time
        await evaluate(hass, ctrl, seconds=181)
        # the re-apply covers the complete schedule, not only the reverted slots 1 and 2
        repair = hass.services.writes()[first:]
        assert {e for e, _v in repair if e.startswith("time.")} == set(STARTS + ENDS)
        reapply = entries(ctrl, "reapply")
        assert len(reapply) == 1
        assert "interval times outside the batch changed" in reapply[0]["reason"]
        assert "complete planned schedule re-applied once" in reapply[0]["reason"]
        assert "plain order" not in [e["value"] for e in entries(ctrl, "schedule_order")]
        p = ctrl._pending[0]
        assert set(p.written) >= set(STARTS + ENDS) and p.others == {}
        # slot assignment computed fresh from the pool values (the slot order may change)
        assert sorted(ctrl._raw_schedule()) == sorted(WINTER)
        assert ctrl._raw_schedule() == [tuple(iv) for iv in ctrl.decision.pool_slots]
        assert len(entries(ctrl, "schedule_lost")) == 1  # once per batch
        # all 6 times verified
        await evaluate(hass, ctrl, seconds=10)
        await evaluate(hass, ctrl, seconds=181)
        assert entries(ctrl, "verified")[-1]["value"] == p.label
        assert all(L.fmt_time(m) in p.written.values() for iv in WINTER for m in iv)
        assert ctrl.backoff.entries == {}

    run(scenario)


def test_revert_into_an_invalid_schedule_reapplies_the_complete_schedule():
    async def scenario():
        hass, ctrl = await make()
        await _write_plan_with_interval_3_kept(hass, ctrl)
        first = len(hass.services.writes())
        await evaluate(hass, ctrl, seconds=10)
        hass.states.set(ENDS[0], "14:30:00")  # 1 = 01:00-14:30 overlaps 2 and the untouched, unchanged 3
        await evaluate(hass, ctrl, seconds=10)
        assert entries(ctrl, "schedule_lost") == []
        await evaluate(hass, ctrl, seconds=181)
        assert "pool schedule invalid (intervals 1 and 2 overlap; intervals 1 and 3 overlap)" in entries(ctrl, "reapply")[-1]["reason"]
        assert ctrl._raw_schedule() == WINTER
        assert set(ctrl._pending[0].written) >= set(STARTS + ENDS)
        assert hass.services.writes()[first:] == [(ENDS[0], "02:30:00")]  # only what differs is written

    run(scenario)


def test_revert_of_part_of_a_valid_schedule_reapplies_the_batch_as_before():
    async def scenario():
        hass, ctrl = await make()
        await _write_plan_with_interval_3_kept(hass, ctrl)
        first = len(hass.services.writes())
        await evaluate(hass, ctrl, seconds=10)
        hass.states.set(ENDS[0], "02:00:00")  # valid, nothing outside the batch changed
        await evaluate(hass, ctrl, seconds=10)
        await evaluate(hass, ctrl, seconds=181)
        assert entries(ctrl, "reapply")[-1]["reason"].startswith("pool reverted, re-applied once")
        assert hass.services.writes()[first:] == [(ENDS[0], "02:30:00")]
        assert STARTS[2] not in ctrl._pending[0].written

    run(scenario)


def test_stale_snapshot_within_the_settle_time_writes_nothing_extra():
    async def scenario():
        hass, ctrl = await make()
        await _write_plan_with_interval_3_kept(hass, ctrl)
        first = len(hass.services.writes())
        await evaluate(hass, ctrl, seconds=30)
        hass.states.set(STARTS[0], "00:30:00")  # stale cloud snapshot: the old value
        hass.states.set(ENDS[0], "01:15:00")
        await evaluate(hass, ctrl, seconds=5)
        hass.states.set(STARTS[0], "01:00:00")  # the real value arrives
        hass.states.set(ENDS[0], "02:30:00")
        await evaluate(hass, ctrl, seconds=35)
        await evaluate(hass, ctrl, seconds=181)
        assert len(hass.services.writes()) == first
        assert "reapply" not in actions(ctrl) and "schedule_lost" not in actions(ctrl)
        assert len(entries(ctrl, "verified")) == 1

    run(scenario)


def test_partial_reapply_without_safe_order_writes_the_complete_schedule(_env):
    async def scenario():
        hass, ctrl = await make()
        set_schedule(hass, [(500, 560), (270, 360), (100, 200)])
        full = {e: L.fmt_time(m) for (s, en), iv in zip(zip(STARTS, ENDS), WINTER) for e, m in ((s, iv[0]), (en, iv[1]))}
        part = {STARTS[0]: "01:00:00", ENDS[0]: "02:30:00"}  # would overlap 3 = 01:40-03:20
        written = await ctrl._write_schedule(part, clock.now, "test", full)
        order = entries(ctrl, "schedule_order")
        assert order[0]["value"] == "complete schedule"
        assert ctrl._raw_schedule() == WINTER
        assert set(written) >= {STARTS[0], ENDS[0], STARTS[2], ENDS[2]}
        # without the complete schedule: the old behaviour (part only)
        hass2, ctrl2 = await make()
        set_schedule(hass2, [(500, 560), (270, 360), (100, 200)])
        await ctrl2._write_schedule(part, clock.now, "test")
        assert {e for e, _v in hass2.services.writes()} <= set(part)

    run(scenario)


def test_failed_schedule_attempt_retries_after_5_min_only_while_the_schedule_is_invalid():
    async def scenario():
        hass, ctrl = await make()
        d = L.Decision(status="x", reason="r")
        set_schedule(hass, [(60, 150), (100, 360), (780, 840)])  # 1 and 2 overlap
        await ctrl._attempt_failed("schedule", d, clock.now, "test")
        assert ctrl.backoff.next_at("schedule", clock.now) == clock.now + timedelta(minutes=5)
        retry = entries(ctrl, "retry_scheduled")[-1]
        assert retry["reason"].endswith("(pool schedule invalid: intervals 1 and 2 overlap)")
        # later retries double as before (30 min × 2)
        await ctrl._attempt_failed("schedule", d, clock.now, "test")
        assert ctrl.backoff.next_at("schedule", clock.now) == clock.now + timedelta(minutes=60)

        hass, ctrl = await make()
        await ctrl._attempt_failed("schedule", d, clock.now, "test")  # valid schedule
        assert ctrl.backoff.next_at("schedule", clock.now) == clock.now + timedelta(minutes=30)
        # other write kinds keep 30 min even with an invalid schedule
        set_schedule(hass, [(60, 150), (100, 360), (780, 840)])
        await ctrl._attempt_failed("mode", d, clock.now, "test")
        assert ctrl.backoff.next_at("mode", clock.now) == clock.now + timedelta(minutes=30)
        # option
        hass, ctrl = await make(cfg={K.CONF_RETRY_DELAY_INVALID_MIN: 12})
        set_schedule(hass, [(60, 150), (100, 360), (780, 840)])
        await ctrl._attempt_failed("schedule", d, clock.now, "test")
        assert ctrl.backoff.next_at("schedule", clock.now) == clock.now + timedelta(minutes=12)

    run(scenario)
