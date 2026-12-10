"""Unit tests for the pure decision logic (logic.py)."""

from datetime import datetime, timedelta

import pytest

from conftest import logic as L

CFG = L.LogicConfig()
NOON = datetime(2026, 7, 1, 12, 0)


def inputs(**kw):
    base = dict(
        now=NOON,
        season="summer",
        outdoor_temp=20.0,
        water_temp=20.0,
        runtime_today=0.0,
        pv_active=False,
        heating_enabled=True,
        hold_active=False,
    )
    base.update(kw)
    return L.LogicInputs(**base)


def with_active(inp, schedule, speed):
    inp.active_schedule = schedule
    inp.active_speeds = [speed] * 3
    return inp


# --- time helpers -----------------------------------------------------------
def test_parse_and_format():
    assert L.parse_hhmm("09:30") == 570
    assert L.parse_hhmm("22:00:00") == 1320
    assert L.parse_hhmm("unknown") is None
    assert L.parse_hhmm("25:00") is None
    assert L.fmt_time(1320) == "22:00:00"
    assert L.fmt_time(1440) == "00:00:00"


def test_merge_blocks_midnight_and_overlap():
    # 1.0.5: a block crossing midnight is split at midnight (pool rejects 22:00-02:00)
    merged, notes = L.merge_blocks_info([(1320, 120), (540, 570)])
    assert merged == [(0, 120), (540, 570), (1320, 1439)]
    assert "split" in notes[0]
    assert L.merge_blocks([(540, 700), (600, 800)]) == [(540, 800), (0, 0), (0, 0)]
    # more blocks than slots: smallest gap closed, no runtime lost
    merged = L.merge_blocks([(0, 10), (20, 30), (100, 110), (500, 510)])
    assert len(merged) == 3 and L.total_minutes(merged) >= 40
    # split + refill windows = 4 blocks: smallest gap closed and noted, never crosses midnight
    merged, notes = L.merge_blocks_info([(1320, 120), (540, 570), (1080, 1110)])
    assert merged == [(0, 120), (540, 570), (1080, 1439)]
    assert any("closed" in n for n in notes)
    assert all(iv[0] <= iv[1] for iv in merged)
    # full day is not representable: 00:00-23:59
    assert L.merge_blocks([(0, 0 + 1439), (1439, 0)])[0] == (0, 1439)


def test_validate_schedule_detects_overlap_and_unknown():
    assert L.validate_schedule([(540, 600), (1080, 1110), (0, 0)]) == []
    assert "overlap" in L.validate_schedule([(540, 600), (590, 700), (0, 0)])[0]
    problems = L.validate_schedule([(1320, 120), (60, 90), (0, 0)])
    assert "interval 1 crosses midnight" in problems and "intervals 1 and 2 overlap" in problems
    assert "unknown" in L.validate_schedule([None, (0, 0), (0, 0)])[0]
    # unused (start == end) intervals never overlap
    assert L.validate_schedule([(0, 0), (0, 0), (540, 600)]) == []



def test_validate_schedule_touching_intervals_do_not_overlap():
    # Live pool schedule 2026-12-09: 1 = 18:00-19:00, 2 = 04:00-06:00, 3 = 06:00-11:00
    live = [(1080, 1140), (240, 360), (360, 660)]
    assert L.validate_schedule(live) == []
    # split night block: 22:00-23:59 and 00:00-02:00
    assert L.validate_schedule([(1320, 1439), (0, 120), (0, 0)]) == []
    # 22:00-00:00 ends "at 24:00" = crosses midnight for the pool
    assert L.validate_schedule([(1320, 0), (0, 120), (0, 0)]) == ["interval 1 crosses midnight"]
    # end of one == start of the other, either order
    assert L.validate_schedule([(360, 660), (240, 360), (0, 0)]) == []


def test_live_schedule_read_with_swapped_interval_3_overlaps():
    # Before 1.0.2 interval 3 was read as 11:00-06:00 (start/end entities swapped).
    # That is what produced the false "overlap" problems; the mapping fix restores 06:00-11:00.
    swapped = [(1080, 1140), (240, 360), (660, 360)]
    assert L.validate_schedule(swapped) == [
        "interval 3 crosses midnight", "intervals 1 and 3 overlap", "intervals 2 and 3 overlap"]
    parsed = (L.parse_hhmm("06:00:00"), L.parse_hhmm("11:00:00"))
    assert parsed == (360, 660)
    assert L.validate_schedule([(1080, 1140), (240, 360), parsed]) == []

# --- summer runtime -----------------------------------------------------------
def test_summer_runtime_rule_of_thumb():
    # 45 m³ / 6 m³/h = 7.5 h at 20 °C
    assert L.summer_target_runtime(CFG, 20.0) == 450
    # warmer water -> more runtime (25 °C: factor 1.5)
    assert L.summer_target_runtime(CFG, 25.0) == 675
    # unknown water temperature -> factor 1
    assert L.summer_target_runtime(CFG, None) == 450
    # limits
    assert L.summer_target_runtime(CFG, 35.0) == CFG.summer_max_runtime
    assert L.summer_target_runtime(L.LogicConfig(pool_volume_m3=5), 10.0) == CFG.summer_min_runtime


def test_summer_schedule_contains_refill_windows_and_target():
    for target in (60, 120, 450, 540, 675, 720, 1000):
        sched = L.build_summer_schedule(CFG, target)
        assert len(sched) == 3
        assert L.validate_schedule(sched) == []
        assert all(iv[0] <= iv[1] for iv in sched)  # never crosses midnight
        for win in CFG.refill_windows:
            assert any(L.covers(iv, win) for iv in sched)
        # union = target; a block split at midnight loses at most the minute 23:59-24:00
        assert max(target, 60) - 1 <= L.total_minutes(sched) <= max(target, 60)


def test_summer_schedule_runtime_follows_first_window():
    sched = L.build_summer_schedule(CFG, 450)
    assert sched[0] == (540, 540 + 420)  # 09:00–16:00
    assert sched[1] == (1080, 1110)  # 18:00–18:30


def test_summer_decision_auto_with_medium_schedule():
    d = L.decide(inputs(), CFG)
    assert d.status == L.STATUS_SUMMER_FILTRATION
    assert d.mode == "auto" and d.switch is None
    assert d.schedule_speed == "medium" and d.schedule is not None
    assert d.heat_target == CFG.heat_target_c


def test_summer_max_runtime_switches_off():
    d = L.decide(inputs(runtime_today=CFG.summer_max_runtime), CFG)
    assert d.max_runtime_reached
    assert d.status == L.STATUS_SUMMER_IDLE
    assert d.mode == "manual" and d.switch is False
    assert d.schedule is None


def test_summer_idle_outside_intervals():
    inp = inputs(now=datetime(2026, 7, 1, 23, 0))
    assert L.decide(inp, CFG).status == L.STATUS_SUMMER_IDLE


# --- heating ------------------------------------------------------------------
def test_pv_heating_on_and_min_switch_time():
    d = L.decide(inputs(pv_active=True), CFG)
    assert d.mode == "heat" and d.heat_active and d.status == L.STATUS_SUMMER_HEATING
    # PV goes off 5 min later: stays heating (min on time 15 min)
    d2 = L.decide(inputs(pv_active=False, heat_active=True, heat_changed_at=NOON - timedelta(minutes=5)), CFG)
    assert d2.heat_active and d2.mode == "heat"
    # after 15 min: back to auto
    d3 = L.decide(inputs(pv_active=False, heat_active=True, heat_changed_at=NOON - timedelta(minutes=15)), CFG)
    assert not d3.heat_active and d3.mode == "auto"
    assert d3.heat_changed_at == NOON


def test_heating_disabled_or_max_runtime_blocks_heat():
    assert L.decide(inputs(pv_active=True, heating_enabled=False), CFG).mode == "auto"
    d = L.decide(inputs(pv_active=True, runtime_today=10_000), CFG)
    assert d.mode == "manual" and not d.heat_active


# --- winter -------------------------------------------------------------------
def test_winter_schedule_night_block_only():
    sched = L.build_winter_schedule(CFG)
    # 22:00–23:59 + 00:00–02:00 (split at midnight, 1.0.5), no refill windows
    assert [iv for iv in sched if L.length(iv)] == [(0, 120), (1320, 1439)]
    assert L.validate_schedule(sched) == []


def test_winter_planned_schedule_has_no_refill_windows():
    d = L.decide(inputs(season="winter", outdoor_temp=5.0), CFG)
    assert [iv for iv in d.planned_schedule if L.length(iv)] == [(0, 120), (1320, 1439)]
    assert "split" in d.reason
    for win in CFG.refill_windows:
        assert not any(L.covers(iv, win) for iv in d.planned_schedule)


def test_winter_missing_refill_window_is_no_rewrite_reason():
    planned = L.build_winter_schedule(CFG)
    active = list(planned)
    d = L.decide(with_active(inputs(season="winter", outdoor_temp=5.0), active, "slow"), CFG)
    assert d.schedule is None


def test_winter_old_schedule_with_refill_windows_rewritten_by_threshold():
    active = [(540, 570), (1080, 1110), (1320, 1439)]  # 179 min, old winter schedule without crossing
    inp = with_active(inputs(season="winter", outdoor_temp=5.0, runtime_today=0.0), active, "slow")
    cfg = L.LogicConfig(schedule_threshold=30, winter_runtime=360)
    d = L.decide(inp, cfg)
    assert d.schedule == L.build_winter_schedule(cfg) and d.schedule_by_threshold


def test_summer_schedule_unchanged_with_refill_windows():
    sched = L.build_summer_schedule(CFG, 120)
    for win in CFG.refill_windows:
        assert any(L.covers(iv, win) for iv in sched)


def test_winter_normal_decision():
    d = L.decide(inputs(season="winter", outdoor_temp=5.0), CFG)
    assert d.status == L.STATUS_WINTER_NORMAL
    assert d.mode == "auto" and d.schedule_speed == "slow"


# --- frost --------------------------------------------------------------------
@pytest.mark.parametrize(
    "temp,prev,expected",
    [
        (1.9, L.FROST_NONE, L.FROST),
        (2.0, L.FROST_NONE, L.FROST_NONE),
        (2.5, L.FROST, L.FROST),  # hysteresis: needs >= 3.0 to leave
        (3.0, L.FROST, L.FROST_NONE),
        (-10.0, L.FROST, L.FROST_EXTREME),
        (-9.5, L.FROST_EXTREME, L.FROST_EXTREME),
        (-9.0, L.FROST_EXTREME, L.FROST),
        (None, L.FROST_NONE, L.FROST),
    ],
)
def test_frost_thresholds_and_hysteresis(temp, prev, expected):
    assert L.frost_level(temp, prev, CFG) == expected


@pytest.mark.parametrize("season", ["winter", "summer"])
def test_frost_runs_pump_manual_in_both_seasons(season):
    d = L.decide(inputs(season=season, outdoor_temp=0.0), CFG)
    assert d.status == L.STATUS_FROST
    assert (d.mode, d.speed, d.switch) == ("manual", "slow", True)
    d = L.decide(inputs(season=season, outdoor_temp=-12.0), CFG)
    assert d.status == L.STATUS_FROST_EXTREME
    assert (d.mode, d.speed, d.switch) == ("manual", "medium", True)


def test_no_outdoor_source_is_frost():
    d = L.decide(inputs(season="winter", outdoor_temp=None), CFG)
    assert d.status == L.STATUS_FROST and d.switch is True
    assert "no valid outdoor" in d.reason


def test_frost_beats_max_runtime():
    d = L.decide(inputs(outdoor_temp=0.0, runtime_today=10_000), CFG)
    assert d.status == L.STATUS_FROST and d.switch is True


# --- outdoor source chain -----------------------------------------------------
def test_source_fallback_chain():
    now = NOON
    fresh, old = now - timedelta(minutes=5), now - timedelta(minutes=180)
    chain = [("sensor.netatmo", None, None), ("weather.home", 4.4, fresh), ("sensor.garage", 1.0, fresh)]
    value, src, skipped = L.pick_outdoor_source(chain, now, 120)
    assert (value, src) == (4.4, "weather.home") and "unavailable" in skipped[0]
    chain = [("sensor.netatmo", 2.0, old), ("weather.home", None, None), ("sensor.garage", 1.0, fresh)]
    assert L.pick_outdoor_source(chain, now, 120)[:2] == (1.0, "sensor.garage")
    chain = [("sensor.netatmo", 2.0, old), ("weather.home", None, None), ("sensor.garage", None, None)]
    assert L.pick_outdoor_source(chain, now, 120)[:2] == (None, None)


# --- manual hold --------------------------------------------------------------
def test_manual_hold_no_writes():
    d = L.decide(inputs(hold_active=True), CFG)
    assert d.status == L.STATUS_MANUAL_HOLD
    assert d.mode is d.switch is d.speed is d.schedule is None


def test_manual_hold_respected_in_frost_while_pump_runs():
    d = L.decide(inputs(season="winter", outdoor_temp=0.0, hold_active=True,
                        current_mode="manual", current_switch=True), CFG)
    assert d.status == L.STATUS_FROST and d.mode is None and d.switch is None
    assert not d.frost_overrides_hold


def test_frost_overrides_hold_when_manual_change_stops_pump():
    d = L.decide(inputs(season="winter", outdoor_temp=0.0, hold_active=True,
                        current_mode="manual", current_switch=False), CFG)
    assert d.frost_overrides_hold
    assert d.mode == "manual" and d.switch is True and d.speed is None  # user's speed kept
    d = L.decide(inputs(season="winter", outdoor_temp=0.0, hold_active=True,
                        current_mode="auto", pump_running=False), CFG)
    assert d.frost_overrides_hold and d.switch is True


# --- schedule change threshold ------------------------------------------------
def test_schedule_kept_within_threshold():
    planned = L.build_summer_schedule(CFG, 450)
    # active schedule 30 min shorter -> within 60 min threshold -> no rewrite
    active = [(540, 930), (1080, 1110), (0, 0)]
    assert L.total_minutes(planned) - L.total_minutes(active) == 30
    d = L.decide(with_active(inputs(), active, "medium"), CFG)
    assert d.schedule is None


def test_schedule_rewritten_beyond_threshold_once_per_day():
    active = [(540, 570), (1080, 1110), (0, 0)]  # 60 min vs 450 planned
    d = L.decide(with_active(inputs(), active, "medium"), CFG)
    assert d.schedule is not None and d.schedule_by_threshold
    inp = with_active(inputs(last_threshold_rewrite_day=NOON.date().isoformat()), active, "medium")
    assert L.decide(inp, CFG).schedule is None


def test_schedule_rewritten_on_state_change_and_wrong_speed():
    planned = L.build_summer_schedule(CFG, 450)
    # winter schedule (slow) still active after season change -> rewrite
    d = L.decide(with_active(inputs(), planned, "slow"), CFG)
    assert d.schedule is not None and "speed" in d.schedule_reason
    inp = with_active(inputs(force_schedule=True,
                             last_threshold_rewrite_day=NOON.date().isoformat()), planned, "medium")
    assert L.decide(inp, CFG).schedule is not None


def test_invalid_schedule_on_pool_is_rewritten():
    active = [(540, 1000), (900, 1110), (0, 0)]
    d = L.decide(with_active(inputs(), active, "medium"), CFG)
    assert d.schedule is not None and "overlap" in d.schedule_reason
    assert d.schedule_problems


def test_missing_refill_window_triggers_rewrite():
    active = [(600, 1050), (0, 0), (0, 0)]
    d = L.decide(with_active(inputs(), active, "medium"), CFG)
    assert d.schedule is not None and "refill" in d.schedule_reason


# --- unavailable ----------------------------------------------------------------
def test_waiting_unavailable_status_but_frost_wins():
    d = L.decide(inputs(pool_available=False), CFG)
    assert d.status == L.STATUS_WAITING_UNAVAILABLE
    d = L.decide(inputs(pool_available=False, outdoor_temp=0.0), CFG)
    assert d.status == L.STATUS_FROST


# ---------------------------------------------------------------------------
# Safe schedule write order (1.0.3)
# ---------------------------------------------------------------------------
def _apply_steps(current, steps):
    state = [list(iv) for iv in current]
    seen = []
    for slot, fld, minutes in steps:
        state[slot][0 if fld == "start" else 1] = minutes
        seen.append([tuple(iv) for iv in state])
    return state, seen


def _hm(text):
    return L.parse_hhmm(text)


LIVE_OLD = [(_hm("18:00"), _hm("19:00")), (_hm("04:00"), _hm("06:00")), (_hm("06:00"), _hm("11:00"))]
WINTER_NEW = [(_hm("22:00"), _hm("23:59")), (_hm("00:00"), _hm("02:00")), (_hm("02:00"), _hm("02:01"))]


def _strict_problems(schedule):
    out = set(L.validate_schedule(schedule))
    out |= {f"zero {i}" for i, iv in enumerate(schedule) if iv is not None and iv[0] == iv[1]}
    return out


def test_plain_order_of_the_live_case_passes_through_overlaps():
    """What 1.0.2 did: 1_start=09:00 first → 09:00–19:00 overlaps 06:00–11:00 (pool rejects it)."""
    state = [list(iv) for iv in LIVE_OLD]
    state[0][0] = _hm("09:00")
    assert L.validate_schedule([tuple(iv) for iv in state])


def test_safe_write_order_live_case_never_overlaps():
    steps = L.plan_schedule_writes(LIVE_OLD, WINTER_NEW)
    assert steps
    final, seen = _apply_steps(LIVE_OLD, steps)
    assert [tuple(iv) for iv in final] == WINTER_NEW
    for schedule in seen:
        assert _strict_problems(schedule) == set(), schedule
    assert len(steps) <= 8


def test_safe_write_order_summer_to_winter_and_back():
    summer = L.schedule_for_pool(L.build_summer_schedule(CFG, 450), [(None, None)] * 3)
    winter_raw = [tuple(iv) for iv in summer]
    for old, planned in ((summer, L.build_winter_schedule(CFG)), (WINTER_NEW, L.build_summer_schedule(CFG, 450))):
        new = L.schedule_for_pool(planned, old)
        steps = L.plan_schedule_writes(old, new)
        assert steps is not None
        final, seen = _apply_steps(old, steps)
        assert [tuple(iv) for iv in final] == new
        assert all(_strict_problems(s) == set() for s in seen)
    assert winter_raw


def test_safe_write_order_nothing_to_do_and_invalid_start():
    assert L.plan_schedule_writes(WINTER_NEW, WINTER_NEW) == []
    # pool already has overlapping intervals: no new problem on the way
    bad = [(_hm("08:00"), _hm("12:00")), (_hm("10:00"), _hm("14:00")), (0, 0)]
    new = L.schedule_for_pool(L.build_winter_schedule(CFG), bad)
    steps = L.plan_schedule_writes(bad, new)
    final, seen = _apply_steps(bad, steps)
    assert [tuple(iv) for iv in final] == new
    sets = [_strict_problems(bad)] + [_strict_problems(s) for s in seen]
    assert all(b <= a for a, b in zip(sets, sets[1:]))
    assert sets[-1] == set()


def test_safe_write_order_unknown_time():
    raw = [(_hm("18:00"), None), (_hm("04:00"), _hm("06:00")), (_hm("06:00"), _hm("11:00"))]
    current = [None, raw[1], raw[2]]
    steps = L.plan_schedule_writes(current, WINTER_NEW, raw)
    assert steps
    state = [list(iv) for iv in raw]
    for slot, fld, minutes in steps:
        state[slot][0 if fld == "start" else 1] = minutes
    assert [tuple(iv) for iv in state] == WINTER_NEW


# ---------------------------------------------------------------------------
# 1.0.5: midnight split, unused-interval representation, repair (live 2026-12-10)
# ---------------------------------------------------------------------------
# Pool at 06:30 on 2026-12-10 after the rejected v1.0.4 write of 22:00-02:00:
# 1 = 22:00-unknown, 2 = 00:00-00:00, 3 = 00:00-11:00 (all slow, auto)
LIVE_0610_RAW = [(_hm("22:00"), None), (_hm("00:00"), _hm("00:00")), (_hm("00:00"), _hm("11:00"))]


def test_winter_default_split_at_midnight():
    assert L.build_winter_schedule(CFG) == [(0, 120), (1320, 1439), L.UNUSED]
    assert L.fill_unused(L.build_winter_schedule(CFG)) == [(0, 120), (1320, 1439), (120, 121)]


def test_summer_block_crossing_midnight_is_split():
    cfg = L.LogicConfig(refill_windows=((1200, 1230), (1080, 1110)))  # run starts at 18:00
    sched = L.build_summer_schedule(cfg, 600)  # 18:00 + 600 min → 04:00
    assert all(iv[0] <= iv[1] for iv in sched)
    assert (0, 240) in sched and (1080, 1439) in sched
    assert L.validate_schedule(sched) == []


def test_unused_written_as_one_minute_filler():
    filled = L.fill_unused([(540, 810), (1080, 1110), L.UNUSED])
    assert filled[2] == (810, 811)  # directly after the first used interval, no extra start
    assert L.validate_schedule(filled) == []
    # never zero length, never crossing midnight
    for sched in ([(1320, 1439), L.UNUSED, L.UNUSED], [L.UNUSED] * 3, [(0, 1439), L.UNUSED, L.UNUSED]):
        filled = L.fill_unused(sched)
        assert all(0 < iv[1] - iv[0] for iv in filled), filled
        assert L.validate_schedule(filled) == [], filled
    assert L.fill_unused([(1320, 1439), L.UNUSED, L.UNUSED]) == [(1320, 1439), (1319, 1320), (1318, 1319)]
    assert L.fill_unused([L.UNUSED] * 3) == [(0, 1), (1, 2), (2, 3)]
    assert L.fill_unused([(0, 1439), L.UNUSED, L.UNUSED]) == [(0, 1437), (1438, 1439), (1437, 1438)]


def test_unused_representation_read_back():
    assert L.normalize_active([(0, 120), (1320, 1439), (120, 121)]) == [(0, 120), (1320, 1439), L.UNUSED]
    assert L.normalize_active([None, (0, 0), (0, 660)]) == [None, L.UNUSED, (0, 660)]
    active = L.normalize_active([(1320, 1439), (0, 120), (120, 121)])
    assert L.total_minutes(active) == 239 and L.validate_schedule(active) == []
    # written winter schedule read back → no rewrite reason
    inp = with_active(inputs(season="winter", outdoor_temp=5.0), active, "slow")
    d = L.decide(inp, CFG)
    assert d.schedule is None and d.schedule_problems == []


def test_live_2026_12_10_schedule_is_repaired():
    current = [(a, b) if a is not None and b is not None else None for a, b in LIVE_0610_RAW]
    active = L.normalize_active(current)
    inp = with_active(inputs(season="winter", outdoor_temp=2.9, now=datetime(2026, 12, 10, 6, 30),
                             last_threshold_rewrite_day="2026-12-10"), active, "slow")
    d = L.decide(inp, CFG)
    assert d.schedule_problems == ["interval 1 has an unknown/invalid time"]
    assert d.schedule is not None and d.schedule_repair and "invalid schedule" in d.schedule_reason
    new = L.schedule_for_pool(d.schedule, LIVE_0610_RAW)
    assert sorted(new) == [(0, 120), (120, 121), (1320, 1439)]
    assert new[0] == (1320, 1439)  # slot 1 keeps its start 22:00: fewest writes
    steps = L.plan_schedule_writes(current, new, LIVE_0610_RAW)
    assert steps is not None and len(steps) <= 5
    state = [list(iv) for iv in LIVE_0610_RAW]
    prev = _strict_problems([None if None in iv else tuple(iv) for iv in state])
    for slot, fld, minutes in steps:
        state[slot][0 if fld == "start" else 1] = minutes
        now_p = _strict_problems([None if None in iv else tuple(iv) for iv in state])
        assert now_p <= prev, (state, now_p)  # never a new overlap / crossing / zero-length state
        prev = now_p
    assert [tuple(iv) for iv in state] == new and prev == set()


def test_overlapping_pool_schedule_is_repaired():
    active = [(540, 1000), (900, 1110), L.UNUSED]
    d = L.decide(with_active(inputs(), active, "medium"), CFG)
    assert d.schedule_repair and "overlap" in d.schedule_reason


def test_threshold_rewrite_is_not_a_repair():
    active = [(540, 600), (1080, 1110), L.UNUSED]
    d = L.decide(with_active(inputs(), active, "medium"), CFG)
    assert d.schedule is not None and not d.schedule_repair


def test_repair_allowed_once_then_no_loop():
    today = "2026-12-10"
    # normal day: always allowed
    assert L.schedule_write_allowed(today, None, None, False, False) == (True, False)
    # today's verify failed (00:00:40 live) → no threshold rewrite …
    assert L.schedule_write_allowed(today, today, None, False, False) == (False, False)
    # … but one repair of the invalid schedule
    assert L.schedule_write_allowed(today, today, None, False, True) == (True, True)
    # the repair write sets repair_day; if it fails again (failed_day = today): no further attempt
    assert L.schedule_write_allowed(today, today, today, False, True) == (False, False)
    # season/state change still writes; next day everything is allowed again
    assert L.schedule_write_allowed(today, today, today, True, True) == (True, False)
    assert L.schedule_write_allowed("2026-12-11", today, today, False, True) == (True, False)
