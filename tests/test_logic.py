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
    assert d.heat_target is None  # 1.0.7: only while PV heating is active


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
def test_winter_schedule_night_blocks_and_day_block():
    sched = L.build_winter_schedule(CFG)
    # 1.0.6: 01:00–02:30, 04:30–06:00 (2 h pause), 13:00–14:00; no refill windows
    assert sched == [(60, 150), (270, 360), (780, 840)]
    assert L.validate_schedule(sched) == []


def test_winter_planned_schedule_has_no_refill_windows():
    d = L.decide(inputs(season="winter", outdoor_temp=5.0), CFG)
    assert sorted(iv for iv in d.planned_schedule if L.length(iv)) == [(60, 150), (270, 360), (780, 840)]
    assert "2 night blocks" in d.reason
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
    # 1.0.6: the structure check comes first (start times differ) …
    assert sorted(d.schedule) == sorted(L.build_winter_schedule(cfg)) and d.schedule_by_structure
    # … and after today's structure rewrite the runtime threshold still applies
    inp.last_structure_rewrite_day = inp.now.date().isoformat()
    d = L.decide(inp, cfg)
    assert sorted(d.schedule) == sorted(L.build_winter_schedule(cfg)) and d.schedule_by_threshold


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


def test_winter_night_block_never_crosses_midnight():
    # 1.0.6 rule: a night block that would cross midnight starts at 00:00 instead (noted)
    notes = []
    cfg = L.LogicConfig(winter_night_start=22 * 60, winter_day_length=0)
    sched = L.build_winter_schedule(cfg, notes)
    assert sched == [(0, 120), (240, 360), L.UNUSED]
    assert any("cross midnight" in n for n in notes)
    assert L.fill_unused(sched) == [(0, 120), (240, 360), (120, 121)]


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
    # written winter schedule (no day block → one unused slot) read back → no rewrite reason
    cfg = L.LogicConfig(winter_day_length=0)
    raw = [(60, 180), (300, 420), (180, 181)]
    inp = with_active(inputs(season="winter", outdoor_temp=5.0), L.normalize_active(raw), "slow")
    inp.active_raw = raw
    d = L.decide(inp, cfg)
    assert d.schedule is None and d.schedule_problems == [] and d.schedule_matches
    assert d.planned_schedule == [(60, 180), (300, 420), L.UNUSED]


def test_live_2026_12_10_schedule_is_repaired():
    current = [(a, b) if a is not None and b is not None else None for a, b in LIVE_0610_RAW]
    active = L.normalize_active(current)
    inp = with_active(inputs(season="winter", outdoor_temp=2.9, now=datetime(2026, 12, 10, 6, 30),
                             last_threshold_rewrite_day="2026-12-10"), active, "slow")
    d = L.decide(inp, CFG)
    assert d.schedule_problems == ["interval 1 has an unknown/invalid time"]
    assert d.schedule is not None and d.schedule_repair and "invalid schedule" in d.schedule_reason
    new = L.schedule_for_pool(d.schedule, LIVE_0610_RAW)
    assert sorted(new) == [(60, 150), (270, 360), (780, 840)]
    assert new == d.schedule  # the decision already carries the pool slot order (1.0.6)
    steps = L.plan_schedule_writes(current, new, LIVE_0610_RAW)
    assert steps is not None and len(steps) <= 6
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


# ---------------------------------------------------------------------------
# 1.0.6: planned schedule in pool slot order (option A), new winter schedule,
# structure-change rewrite
# ---------------------------------------------------------------------------
# Pool at 08:30 on 2026-12-10 (v1.0.5 result): 1 = 22:00-23:59, 2 = 00:00-02:00, 3 = 02:00-02:01
LIVE_0830_RAW = [(_hm("22:00"), _hm("23:59")), (_hm("00:00"), _hm("02:00")), (_hm("02:00"), _hm("02:01"))]


def _winter_live(raw, **kw):
    current = [(a, b) if a is not None and b is not None else None for a, b in raw]
    inp = with_active(inputs(season="winter", outdoor_temp=5.0, now=datetime(2026, 12, 10, 10, 30), **kw),
                      L.normalize_active(current), "slow")
    inp.active_raw = raw
    return inp


def test_planned_schedule_uses_the_written_slot_order():
    d = L.decide(_winter_live(LIVE_0830_RAW), CFG)
    # same total runtime (239 vs 240 min), different structure → one rewrite
    assert d.schedule is not None and d.schedule_by_structure and not d.schedule_by_threshold
    assert sorted(d.schedule) == [(60, 150), (270, 360), (780, 840)]
    # planned_schedule[i] is the plan for pool interval i+1 = exactly what is written
    assert d.planned_schedule == d.schedule
    assert not d.schedule_matches
    current = [tuple(iv) for iv in LIVE_0830_RAW]
    steps = L.plan_schedule_writes(current, d.schedule, LIVE_0830_RAW)
    assert steps is not None  # reachable without an invalid intermediate state
    state = [list(iv) for iv in LIVE_0830_RAW]
    prev = _strict_problems([tuple(iv) for iv in state])
    for slot, fld, minutes in steps:
        state[slot][0 if fld == "start" else 1] = minutes
        now_p = _strict_problems([tuple(iv) for iv in state])
        assert now_p <= prev
        prev = now_p
    # after the write: planned and active slot by slot equal, no further rewrite (no loop)
    d2 = L.decide(_winter_live([tuple(iv) for iv in state]), CFG)
    assert d2.schedule is None and d2.schedule_matches
    assert d2.planned_schedule == [tuple(iv) for iv in state]


def test_planned_slot_order_is_stable_when_pool_matches():
    raw = [(780, 840), (60, 150), (270, 360)]  # not "earliest → interval 1": kept as is
    d = L.decide(_winter_live(raw), CFG)
    assert d.schedule is None and d.schedule_matches and d.planned_schedule == raw


def test_schedule_matches_slot_by_slot_and_speed():
    plan = [(60, 150), (270, 360), (150, 151)]
    assert L.schedule_matches([(60, 150), (270, 360), L.UNUSED], ["slow", "slow", "medium"], plan, "slow")
    assert L.schedule_matches([(60, 150), (270, 360), (360, 361)], ["slow", "slow", None], plan, "slow")
    assert not L.schedule_matches([(270, 360), (60, 150), L.UNUSED], ["slow"] * 3, plan, "slow")  # other slots
    assert not L.schedule_matches([(60, 150), (270, 360), L.UNUSED], ["slow", "medium", "slow"], plan, "slow")
    assert not L.schedule_matches([(60, 150), None, L.UNUSED], ["slow"] * 3, plan, "slow")
    assert not L.schedule_matches([(60, 150), (270, 360), (400, 500)], ["slow"] * 3, plan, "slow")


def test_summer_planned_schedule_uses_slot_order_with_filler():
    planned = L.build_summer_schedule(CFG, 450)
    raw = [(1080, 1110), (540, 960), (960, 961)]
    inp = with_active(inputs(), L.normalize_active(raw), "medium")
    inp.active_raw = raw
    d = L.decide(inp, CFG)
    assert sorted(iv for iv in planned if L.length(iv)) == [(540, 960), (1080, 1110)]
    assert d.schedule is None and d.schedule_matches
    assert d.planned_schedule == [(1080, 1110), (540, 960), L.UNUSED]


@pytest.mark.parametrize(
    "runtime,expected",
    [
        (240, [(60, 150), (270, 360), (780, 840)]),
        (180, [(60, 120), (240, 300), (780, 840)]),  # night 120 → 2 × 60
        (300, [(60, 180), (300, 420), (780, 840)]),  # night 240 → 2 × 120
        (301, [(60, 181), (301, 421), (780, 840)]),  # odd minute goes to block 1
    ],
)
def test_winter_runtime_split(runtime, expected):
    sched = L.build_winter_schedule(L.LogicConfig(winter_runtime=runtime))
    assert sched == expected
    assert L.total_minutes(sched) == runtime


def test_winter_minimum_pause_and_options():
    # a pause below 120 min is raised to 120
    sched = L.build_winter_schedule(L.LogicConfig(winter_night_pause=30))
    assert sched == [(60, 150), (270, 360), (780, 840)]
    sched = L.build_winter_schedule(L.LogicConfig(winter_night_pause=180, winter_night_start=0,
                                                  winter_day_start=12 * 60, winter_day_length=90))
    assert sched == [(0, 75), (255, 330), (720, 810)]  # night 150 → 75 + 75, pause 180


def test_winter_blocks_never_cross_midnight():
    for start in range(0, 1440, 30):
        for day_start in (0, 720, 1400):
            for runtime in (60, 240, 600, 1000):
                notes = []
                cfg = L.LogicConfig(winter_runtime=runtime, winter_night_start=start, winter_day_start=day_start)
                sched = L.build_winter_schedule(cfg, notes)
                assert all(iv[0] <= iv[1] for iv in sched), (cfg, sched)
                assert L.validate_schedule(sched) == [], (cfg, sched)
                used = [iv for iv in sched if L.length(iv)]
                assert all(L.length(iv) > L.FILLER_LEN for iv in used), (cfg, sched)
    notes = []
    sched = L.build_winter_schedule(L.LogicConfig(winter_day_start=23 * 60 + 30), notes)
    assert (1379, 1439) in sched and any("day block" in n for n in notes)


def test_winter_short_runtime():
    # night share too short for two blocks → added to the day block
    notes = []
    sched = L.build_winter_schedule(L.LogicConfig(winter_runtime=62), notes)
    assert [iv for iv in sched if L.length(iv)] == [(780, 842)] and notes
    assert L.build_winter_schedule(L.LogicConfig(winter_runtime=0)) == [L.UNUSED] * 3


def test_structure_rewrite_once_per_day():
    today = "2026-12-10"
    d = L.decide(_winter_live(LIVE_0830_RAW, last_structure_rewrite_day=today), CFG)
    assert d.schedule is None  # already rewritten today → kept (no loop)
    # same structure, only end times differ within the threshold → no rewrite
    raw = [(60, 160), (270, 350), (780, 840)]
    d = L.decide(_winter_live(raw), CFG)
    assert d.schedule is None and not d.schedule_matches
    assert L.plan_structure(L.normalize_active(raw)) == L.plan_structure(L.build_winter_schedule(CFG))
    # different start time → structure change
    assert L.plan_structure([(60, 150), (280, 360), (780, 840)]) != L.plan_structure(raw)
    # slot order alone is not a structure change (option A)
    assert L.plan_structure([(780, 840), (60, 150), (270, 360)]) == L.plan_structure(L.build_winter_schedule(CFG))


# ---------------------------------------------------------------------------
# 1.0.7: filler inside a used interval, heating target only in summer + PV heating,
# frost exit
# ---------------------------------------------------------------------------
# Pool at 11:40 on 2026-12-10: 1 = 13:00-14:00, 2 = 01:00-02:30, 3 = 02:00-02:01 (filler inside 2)
LIVE_1140_RAW = [(_hm("13:00"), _hm("14:00")), (_hm("01:00"), _hm("02:30")), (_hm("02:00"), _hm("02:01"))]


def test_filler_inside_used_interval_is_not_unused():
    assert L.normalize_active(LIVE_1140_RAW) == LIVE_1140_RAW
    # a filler directly after a used interval only touches it → unused
    assert L.normalize_active([(780, 840), (60, 150), (150, 151)]) == [(780, 840), (60, 150), L.UNUSED]
    assert L.validate_schedule(L.normalize_active(LIVE_1140_RAW)) == ["intervals 2 and 3 overlap"]


def test_live_1140_schedule_is_a_mismatch_and_rewritten():
    inp = _winter_live(LIVE_1140_RAW, last_structure_rewrite_day="2026-12-10")
    inp.now = datetime(2026, 12, 10, 12, 10)
    d = L.decide(inp, CFG)
    assert not d.schedule_matches
    assert d.schedule_problems == ["intervals 2 and 3 overlap"]
    assert d.schedule is not None and d.schedule_repair
    assert d.schedule == [(780, 840), (60, 150), (270, 360)]  # 1 = 13:00-14:00, 2 = 01:00-02:30, 3 = 04:30-06:00
    current = [tuple(iv) for iv in LIVE_1140_RAW]
    steps = L.plan_schedule_writes(current, d.schedule, LIVE_1140_RAW)
    assert steps is not None and {(s, f) for s, f, _ in steps} == {(2, "start"), (2, "end")}


def test_heat_target_only_in_summer_while_heating():
    winter = L.decide(inputs(season="winter", outdoor_temp=6.4), CFG)
    assert winter.heat_target is None
    summer_no_pv = L.decide(inputs(pv_active=False), CFG)
    assert summer_no_pv.mode == "auto" and summer_no_pv.heat_target is None
    summer_pv = L.decide(inputs(pv_active=True), CFG)
    assert summer_pv.mode == "heat" and summer_pv.heat_target == CFG.heat_target_c
    no_heating = L.decide(inputs(pv_active=True, heating_enabled=False), CFG)
    assert no_heating.heat_target is None


def test_frost_exit_writes_mode_auto():
    """Frost exit: mode back to auto (a failed write is retried by the backoff, not frost-exempt)."""
    # 1.0.10: the exit condition must have been met for frost_exit_delay_min (10 min)
    d = L.decide(inputs(season="winter", outdoor_temp=3.0, prev_frost_level=L.FROST,
                        frost_exit_since=NOON - timedelta(minutes=10)), CFG)
    assert d.frost_level == L.FROST_NONE and d.mode == "auto" and d.switch is None
    still = L.decide(inputs(season="winter", outdoor_temp=2.9, prev_frost_level=L.FROST), CFG)
    assert still.frost_level == L.FROST and still.mode == "manual" and still.switch is True


# --- 1.0.9: no schedule validation while the pool's schedule entities are not available ---
def test_schedule_not_validated_while_unreadable():
    # HA start 2026-12-11 18:22:30: Vistapool entities not loaded yet → all times unknown
    raw = [(None, None)] * 3
    inp = with_active(inputs(season="winter", outdoor_temp=5.0, now=datetime(2026, 12, 11, 18, 22),
                             pool_available=False), [None, None, None], None)
    inp.active_raw = raw
    inp.schedule_readable = False
    d = L.decide(inp, CFG)
    assert d.status == L.STATUS_WAITING_UNAVAILABLE
    assert d.schedule_problems == []
    assert d.schedule is None and not d.schedule_repair and d.schedule_reason == ""
    # frost protection is not affected
    inp.outdoor_temp = 1.0
    d = L.decide(inp, CFG)
    assert d.status == L.STATUS_FROST and d.mode == "manual" and d.switch is True
    assert d.schedule_problems == []


def test_unknown_times_from_available_entities_still_reported():
    raw = [(None, None)] * 3
    inp = with_active(inputs(season="winter", outdoor_temp=5.0, now=datetime(2026, 12, 11, 18, 23)),
                      [None, None, None], None)
    inp.active_raw = raw
    d = L.decide(inp, CFG)  # schedule_readable defaults to True
    assert d.schedule_problems == [
        "interval 1 has an unknown/invalid time",
        "interval 2 has an unknown/invalid time",
        "interval 3 has an unknown/invalid time",
    ]
    assert d.schedule is not None and d.schedule_repair


# ---------------------------------------------------------------------------
# 1.0.10: delayed frost exit, offset on the fallback sensor, no frost exit during startup
# ---------------------------------------------------------------------------
T0 = datetime(2026, 12, 11, 19, 0)


def _winter(temp, prev, at, **kw):
    return L.decide(inputs(season="winter", now=at, outdoor_temp=temp, prev_frost_level=prev, **kw), CFG)


def test_frost_exit_is_delayed():
    d = _winter(3.2, L.FROST, T0)
    assert d.frost_level == L.FROST and d.status == L.STATUS_FROST
    assert d.frost_exit_since == T0 and d.frost_exit_wait_min == 10
    assert d.mode == "manual" and d.switch is True and d.speed == "slow"  # pump keeps running
    assert "frost exit in 10 min" in d.reason
    d = _winter(3.2, L.FROST, T0 + timedelta(minutes=3), frost_exit_since=d.frost_exit_since)
    assert d.frost_level == L.FROST and d.frost_exit_since == T0
    assert "frost exit in 7 min" in d.reason
    d = _winter(3.2, L.FROST, T0 + timedelta(minutes=9, seconds=59), frost_exit_since=T0)
    assert d.frost_level == L.FROST and d.frost_exit_wait_min == 1
    d = _winter(3.2, L.FROST, T0 + timedelta(minutes=10), frost_exit_since=T0)
    assert d.frost_level == L.FROST_NONE and d.status == L.STATUS_WINTER_NORMAL and d.mode == "auto"
    assert d.frost_exit_since is None and d.frost_exit_wait_min is None


def test_frost_exit_wait_restarts_below_the_exit_threshold():
    d = _winter(2.9, L.FROST, T0 + timedelta(minutes=8), frost_exit_since=T0)
    assert d.frost_level == L.FROST and d.frost_exit_since is None and d.frost_exit_wait_min is None
    assert "frost exit in" not in d.reason
    later = T0 + timedelta(minutes=9)
    d = _winter(3.0, L.FROST, later, frost_exit_since=d.frost_exit_since)
    assert d.frost_level == L.FROST and d.frost_exit_since == later and d.frost_exit_wait_min == 10
    # without the interruption the level would have been lowered at minute 10
    d = _winter(3.0, L.FROST, T0 + timedelta(minutes=10), frost_exit_since=later)
    assert d.frost_level == L.FROST
    d = _winter(3.0, L.FROST, later + timedelta(minutes=10), frost_exit_since=later)
    assert d.frost_level == L.FROST_NONE


def test_frost_exit_wait_survives_a_restart():
    """The stored start is used: a restart neither shortens nor restarts the wait."""
    d = _winter(4.0, L.FROST, T0 + timedelta(minutes=6), frost_exit_since=T0)
    assert d.frost_level == L.FROST and d.frost_exit_since == T0 and d.frost_exit_wait_min == 4
    # a start in the future (clock change) does not count
    d = _winter(4.0, L.FROST, T0, frost_exit_since=T0 + timedelta(hours=1))
    assert d.frost_level == L.FROST and d.frost_exit_since == T0 and d.frost_exit_wait_min == 10


def test_frost_entry_stays_immediate():
    d = _winter(1.9, L.FROST_NONE, T0)
    assert d.frost_level == L.FROST and d.switch is True and d.frost_exit_since is None
    d = _winter(-10.0, L.FROST, T0, frost_exit_since=T0 - timedelta(minutes=5))
    assert d.frost_level == L.FROST_EXTREME and d.speed == "medium" and d.frost_exit_since is None
    # entry also during startup / pool not available
    d = _winter(1.9, L.FROST_NONE, T0, frost_exit_allowed=False, pool_available=False)
    assert d.frost_level == L.FROST and d.status == L.STATUS_FROST and d.switch is True


def test_extreme_frost_is_lowered_one_step_per_wait():
    d = _winter(-9.0, L.FROST_EXTREME, T0)
    assert d.frost_level == L.FROST_EXTREME and d.speed == "medium" and d.frost_exit_wait_min == 10
    d = _winter(-9.0, L.FROST_EXTREME, T0 + timedelta(minutes=10), frost_exit_since=T0)
    assert d.frost_level == L.FROST and d.speed == "slow" and d.frost_exit_since is None
    # warm enough for both steps: extreme → frost, then a new full wait for frost → none
    at = T0 + timedelta(minutes=10)
    d = _winter(5.0, L.FROST_EXTREME, at, frost_exit_since=T0)
    assert d.frost_level == L.FROST and d.frost_exit_since == at and d.frost_exit_wait_min == 10
    d = _winter(5.0, L.FROST, at + timedelta(minutes=10), frost_exit_since=at)
    assert d.frost_level == L.FROST_NONE


def test_no_source_keeps_extreme_and_clears_the_wait():
    assert L.frost_level_delayed(None, L.FROST_EXTREME, CFG, T0, T0 - timedelta(minutes=5)) == (
        L.FROST_EXTREME, None, None, False)
    assert L.frost_level_delayed(None, L.FROST_NONE, CFG, T0)[0] == L.FROST


def test_frost_exit_delay_zero_is_immediate():
    cfg = L.LogicConfig(frost_exit_delay_min=0)
    assert L.frost_level_delayed(3.0, L.FROST, cfg, T0) == (L.FROST_NONE, None, None, False)
    assert L.frost_level_delayed(5.0, L.FROST_EXTREME, cfg, T0) == (L.FROST_NONE, None, None, False)
    assert L.frost_level_delayed(2.9, L.FROST, cfg, T0)[0] == L.FROST


def test_no_frost_exit_during_startup_or_while_pool_unavailable():
    # exit condition met for longer than the delay, but exit not allowed → level kept
    d = _winter(6.0, L.FROST, T0, frost_exit_since=T0 - timedelta(minutes=30), frost_exit_allowed=False)
    assert d.frost_level == L.FROST and d.status == L.STATUS_FROST and d.frost_exit_blocked
    assert d.frost_exit_since == T0 - timedelta(minutes=30)  # stored wait is kept, not shortened
    assert "no frost exit during startup" in d.reason
    # no wait is started while exit is not allowed
    d = _winter(6.0, L.FROST, T0, frost_exit_allowed=False, pool_available=False)
    assert d.frost_level == L.FROST and d.frost_exit_since is None and d.frost_exit_wait_min is None
    d = _winter(-5.0, L.FROST_EXTREME, T0, frost_exit_allowed=False)
    assert d.frost_level == L.FROST_EXTREME
    # the first normal evaluation starts the wait (rule 1)
    d = _winter(6.0, L.FROST, T0 + timedelta(minutes=1))
    assert d.frost_level == L.FROST and d.frost_exit_wait_min == 10


def test_fallback_offset_only_for_the_fallback_sensor():
    main, weather, garage = "sensor.netatmo", "weather.forecast_home", "sensor.garage"
    assert L.apply_fallback_offset(3.01, garage, main, garage, 1.5) == (1.51, 3.01)
    assert L.apply_fallback_offset(3.01, main, main, garage, 1.5) == (3.01, None)
    assert L.apply_fallback_offset(3.01, weather, main, garage, 1.5) == (3.01, None)
    assert L.apply_fallback_offset(None, None, main, garage, 1.5) == (None, None)
    assert L.apply_fallback_offset(3.01, main, main, main, 1.5) == (3.01, None)  # same entity as main
    assert L.apply_fallback_offset(3.01, garage, main, "", 1.5) == (3.01, None)
    # the corrected value decides: 3.4 raw − 1.5 = 1.9 → frost entry
    used, raw = L.apply_fallback_offset(3.4, garage, main, garage, 1.5)
    d = _winter(used, L.FROST_NONE, T0, outdoor_raw=raw, outdoor_offset=1.5)
    assert d.frost_level == L.FROST
    assert "fallback sensor 3.40 °C − 1.5 °C offset" in d.reason


def test_live_2026_12_11_restart_keeps_frost():
    """Restored `frost`; fallback 3.01 °C during startup; then the main sensor with 2.0 °C."""
    main, garage = "sensor.weather_station_netatmo_outdoor_temperatur", "sensor.thermometer_garage_temperatur"
    start = datetime(2026, 12, 11, 19, 1, 35)
    chain = [(main, None, None), ("weather.forecast_home", None, None), (garage, 3.01, start)]
    value, source, _ = L.pick_outdoor_source(chain, start, 120)
    used, raw = L.apply_fallback_offset(value, source, main, garage, 1.5)
    assert (used, raw, source) == (1.51, 3.01, garage)
    # startup: HA not started, pool not loaded
    d = _winter(used, L.FROST, start, frost_exit_allowed=False, pool_available=False,
                outdoor_raw=raw, outdoor_offset=1.5)
    assert d.frost_level == L.FROST and d.status == L.STATUS_FROST and d.frost_exit_since is None
    # even without the offset the startup evaluation keeps the restored level
    d0 = _winter(3.01, L.FROST, start, frost_exit_allowed=False, pool_available=False)
    assert d0.frost_level == L.FROST and d0.frost_exit_blocked and d0.frost_exit_since is None
    # 19:01:43 main sensor back with 2.0 °C (< 3.0 exit threshold) → still frost, pump on
    back = datetime(2026, 12, 11, 19, 1, 43)
    chain = [(main, 2.0, back), ("weather.forecast_home", None, None), (garage, 3.01, start)]
    value, source, _ = L.pick_outdoor_source(chain, back, 120)
    used, raw = L.apply_fallback_offset(value, source, main, garage, 1.5)
    assert (used, raw, source) == (2.0, None, main)
    d = _winter(used, d.frost_level, back, frost_exit_since=d.frost_exit_since)
    assert d.frost_level == L.FROST and d.status == L.STATUS_FROST
    assert d.mode == "manual" and d.switch is True and d.frost_exit_since is None
    # same at 19:02:10, when 1.0.9 wrote mode auto
    d = _winter(2.0, d.frost_level, datetime(2026, 12, 11, 19, 2, 10), frost_exit_since=d.frost_exit_since)
    assert d.status == L.STATUS_FROST and d.mode == "manual"


def test_new_options_have_defaults():
    from conftest import const as C

    assert C.DEFAULTS[C.CONF_FROST_EXIT_DELAY_MIN] == 10
    assert C.DEFAULTS[C.CONF_OUTDOOR_FALLBACK_OFFSET_C] == 1.5
    assert CFG.frost_exit_delay_min == 10


# ---------------------------------------------------------------------------
# 1.0.12: startup grace period for frost entry from the fallback sensor alone
# ---------------------------------------------------------------------------
def test_startup_grace_holds_back_frost_entry_without_writes():
    d = _winter(1.1, L.FROST_NONE, T0, frost_entry_wait_s=180, outdoor_raw=2.6, outdoor_offset=1.5)
    assert d.frost_level == L.FROST_NONE and d.frost_entry_waiting is True
    assert d.status == L.STATUS_WAITING_UNAVAILABLE
    assert d.reason.startswith("startup: waiting for primary outdoor source, 180 s")
    assert (d.mode, d.switch, d.speed, d.schedule) == (None, None, None, None)


def test_startup_grace_does_not_raise_frost_to_extreme_and_keeps_frost():
    d = _winter(-12.0, L.FROST, T0, frost_entry_wait_s=60)
    assert d.frost_level == L.FROST and d.status == L.STATUS_FROST and d.frost_entry_waiting
    assert d.mode == "manual" and d.switch is True and d.speed == "slow"
    assert "startup: waiting for primary outdoor source, 60 s" in d.reason
    # frost from before the restart is kept (no raise, so no wait involved)
    d = _winter(1.1, L.FROST, T0, frost_entry_wait_s=60)
    assert d.frost_level == L.FROST and d.status == L.STATUS_FROST and not d.frost_entry_waiting


def test_without_grace_wait_frost_entry_stays_immediate():
    d = _winter(1.1, L.FROST_NONE, T0)
    assert d.frost_level == L.FROST and d.status == L.STATUS_FROST and not d.frost_entry_waiting
    # no valid source at all is still frost (safe side), wait or not
    d = _winter(None, L.FROST_NONE, T0, frost_entry_wait_s=120)
    assert d.frost_level == L.FROST and not d.frost_entry_waiting


def test_startup_grace_option_default():
    from conftest import const as C

    assert C.DEFAULTS[C.CONF_STARTUP_GRACE_MIN] == 3
