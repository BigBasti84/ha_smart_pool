"""Price planner (price_plan.py): shape rules, refill windows, PV slots, cost."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone

import pytest

from conftest import logic as L, price_plan as P

CET = timezone(timedelta(hours=1))
DAY = date(2026, 12, 19)
REFILLS = ((540, 570), (1080, 1110))
SUMMER = (480, 1200)
WINTER = (30, 1440)
# Tibber 2026-12-19 (hourly means, ct/kWh)
REAL = [31.8, 32.3, 31.7, 30.8, 30.9, 30.6, 30.5, 31.0, 31.7, 33.4, 33.4, 33.2,
        35.1, 36.0, 36.3, 36.7, 38.0, 38.7, 38.3, 37.5, 37.1, 37.0, 36.9, 35.6]


def hourly(values):
    return [v for v in values for _ in range(4)]


def used(plan):
    return sorted(b for b in plan.blocks if L.length(b))


def check(plan, target, window, refills=(), min_block=45, max_gap=600):
    blocks = used(plan)
    assert len(plan.blocks) == 3 and 1 <= len(blocks) <= 3
    assert L.validate_schedule(plan.blocks) == []
    assert all(window[0] <= a < b <= min(window[1], L.LAST_MINUTE) for a, b in blocks)
    assert all(any(L.covers(b, r) for b in blocks) for r in refills)
    assert all(b - a >= min_block or (a, b) in refills for a, b in blocks)
    assert all(y[0] - x[1] <= max_gap for x, y in zip(blocks, blocks[1:]))
    assert L.total_minutes(blocks) in (target, target - 1 if blocks[-1][1] == L.LAST_MINUTE else target)


def test_winter_takes_the_cheapest_slots_within_the_gap_rules():
    plan = P.plan_day(hourly(REAL), 240, WINTER, first_start_max=600, last_end_min=870)
    check(plan, 240, WINTER)
    assert 2 <= len(used(plan)) <= 3
    assert used(plan)[0][0] <= 600 and used(plan)[-1][1] >= 870
    fixed = L.build_winter_schedule(L.LogicConfig())
    assert P.average_price(plan.blocks, hourly(REAL)) < P.average_price(fixed, hourly(REAL))


def test_winter_gap_around_midnight_limits_first_start_and_last_end():
    prices = [50.0] * 40 + [1.0] * 16 + [50.0] * 40  # cheap only 10:00-14:00
    free = P.plan_day(prices, 240, WINTER)
    tight = P.plan_day(prices, 240, WINTER, first_start_max=120, last_end_min=870)
    assert used(free)[0][0] >= 540
    assert used(tight)[0][0] <= 120 and used(tight)[-1][1] >= 870
    check(tight, 240, WINTER)


@pytest.mark.parametrize("target", [60, 105, 120, 173, 301, 450, 563, 600, 700, 715, 720])
def test_summer_stays_in_the_window_and_covers_the_refills(target):
    for seed in range(4):
        rnd = random.Random(seed)
        prices = [rnd.uniform(10, 40) for _ in range(96)]
        if target in (60,):
            plan = P.plan_day(prices, target, SUMMER, refills=REFILLS)
            assert used(plan) == sorted(REFILLS)
        else:
            plan = P.plan_day(prices, target, SUMMER, refills=REFILLS)
        assert plan.shortfall == 0
        check(plan, target, SUMMER, REFILLS)


def test_summer_target_longer_than_the_window_fills_it_and_names_the_shortfall():
    plan = P.plan_day(hourly(REAL), 760, SUMMER, refills=REFILLS)
    assert used(plan) == [SUMMER] and plan.shortfall == 40


def test_no_block_crosses_midnight_and_the_day_ends_at_23_59():
    prices = [1.0] * 8 + [50.0] * 76 + [1.0] * 12  # cheapest 00:00-02:00 and 21:00-24:00
    plan = P.plan_day(prices, 270, WINTER, max_gap=1200)
    assert used(plan)[0][0] >= 30 and used(plan)[-1][1] == L.LAST_MINUTE
    check(plan, 270, WINTER, max_gap=1200)


def test_pv_slots_count_as_free_and_the_period_ends_at_its_timestamp():
    rows = [(8, 0), (9, 295), (10, 783), (11, 1092), (12, 1266), (13, 1240), (14, 1040), (15, 729)]
    free = P.pv_slots([(datetime(2026, 12, 19, h, tzinfo=CET), wh) for h, wh in rows], DAY, 1000)
    assert [i for i, f in enumerate(free) if f] == list(range(40, 56))  # 10:00-14:00
    prices = P.effective_prices(hourly(REAL), free)
    plan = P.plan_day(prices, 240, WINTER, first_start_max=600, last_end_min=870)
    check(plan, 240, WINTER)
    assert P.planned_pv_slots(plan.blocks, free) >= 8
    # half an hour with 600 Wh is 1200 W
    half = [(datetime(2026, 12, 19, 12, 0, tzinfo=CET), 0), (datetime(2026, 12, 19, 12, 30, tzinfo=CET), 600)]
    assert sum(P.pv_slots(half, DAY, 1000)) == 2


def test_price_slots_hourly_missing_and_dst():
    start = datetime(2026, 12, 19, tzinfo=CET)
    rows = [(start + timedelta(hours=h), float(h)) for h in range(24)]
    assert P.price_slots(rows, DAY) == hourly([float(h) for h in range(24)])
    with pytest.raises(P.PlanError):
        P.price_slots(rows[:20], DAY)
    with pytest.raises(P.PlanError):
        P.price_slots([], DAY)
    spring = P.price_slots([r for r in rows if r[0].hour != 2], DAY)
    assert spring.count(None) == 4
    plan = P.plan_day(spring, 240, WINTER)
    assert not any(L.contains(b, m) for b in used(plan) for m in range(120, 180))
    autumn = P.price_slots(rows + [(rows[2][0], 4.0)], DAY)
    assert autumn[8] == 3.0


def test_impossible_rules_raise():
    with pytest.raises(P.PlanError):
        P.plan_day(hourly(REAL), 60, WINTER, first_start_max=60, last_end_min=870)
    with pytest.raises(P.PlanError):
        P.plan_day(hourly(REAL), 0, WINTER)


def test_optimal_against_brute_force():
    """Small day window, every combination of 2 or 3 blocks."""
    for seed in range(5):
        rnd = random.Random(seed)
        prices = [round(rnd.uniform(5, 40), 1) for _ in range(96)]
        lo, hi, need, gap = 32, 56, 10, 8
        runs = [(s, e) for s in range(lo, hi) for e in range(s + 3, min(hi, s + need) + 1)]

        def cost(*blocks):
            return sum(sum(prices[a:b]) for a, b in blocks)

        best = min(cost(x, y) for x in runs for y in runs
                   if x[1] < y[0] <= x[1] + gap and x[1] - x[0] + y[1] - y[0] == need)
        for x in runs:
            for y in runs:
                if not x[1] < y[0] <= x[1] + gap:
                    continue
                left = need - (x[1] - x[0]) - (y[1] - y[0])
                if left < 3:
                    continue
                for s in range(y[1] + 1, min(hi - left, y[1] + gap) + 1):
                    best = min(best, cost(x, y, (s, s + left)))
        plan = P.plan_day(prices, need * 15, (lo * 15, hi * 15), max_gap=gap * 15)
        assert abs(cost(*[(a // 15, b // 15) for a, b in used(plan)]) - best) < 1e-6


# ---------------------------------------------------------------------------
# decide() with a price plan
# ---------------------------------------------------------------------------
def _inputs(**kw):
    base = dict(now=datetime(2026, 12, 19, 0, 5, tzinfo=CET), season="winter", outdoor_temp=5.0, water_temp=None,
                runtime_today=0, pv_active=False, heating_enabled=True, hold_active=False,
                active_schedule=[(60, 150), (270, 360), (780, 840)], active_speeds=["slow"] * 3, current_mode="auto")
    base.update(kw)
    return L.LogicInputs(**base)


def test_decide_writes_the_price_plan_once_per_day():
    cfg = L.LogicConfig()
    plan = [(180, 300), (780, 900), L.UNUSED]
    d = L.decide(_inputs(price_plan=plan, price_note="price plan x"), cfg)
    assert sorted(i for i in d.planned_schedule if L.length(i)) == plan[:2]
    assert d.schedule_by_structure and "price plan" in d.reason and d.mode == "auto"
    assert L.decide(_inputs(price_plan=plan, last_structure_rewrite_day="2026-12-19"), cfg).schedule is None


def test_decide_rewrites_when_only_the_end_times_changed():
    plan = [(60, 120), (270, 360), (780, 870)]  # same starts and total as the active schedule
    assert L.decide(_inputs(price_plan=plan), L.LogicConfig()).schedule is not None


def test_frost_hold_and_max_runtime_win_over_the_price_plan():
    plan = [(180, 300), (780, 900), L.UNUSED]
    frost = L.decide(_inputs(price_plan=plan, outdoor_temp=-2.0), L.LogicConfig())
    assert (frost.status, frost.mode, frost.switch, frost.schedule) == (L.STATUS_FROST, "manual", True, None)
    hold = L.decide(_inputs(price_plan=plan, hold_active=True), L.LogicConfig())
    assert hold.status == L.STATUS_MANUAL_HOLD and hold.schedule is None and hold.mode is None
    top = L.decide(_inputs(price_plan=plan, season="summer", runtime_today=720), L.LogicConfig())
    assert top.max_runtime_reached and top.switch is False and top.schedule is None
