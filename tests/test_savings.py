"""Measured savings of the price plan (savings.py) in the controller on stubbed Home Assistant."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from conftest import logic as L
from ha_stubs import UTC, clock
from test_controller import MODE, OUTDOOR, POWER, RUNNING, SWITCH, _env, hw_event, make, run, set_outdoor  # noqa: F401

KW = 0.6
FIXED = 30.0
BLOCKS = [[60, 180], [600, 720], [0, 0]]  # 01:00-03:00, 10:00-12:00


def plan(day, prices=None, **extra):
    return {"day": day, "season": "winter", "key": "k", "source": "tibber", "blocks": BLOCKS,
            "avg_price_ct": 20.0, "fixed_avg_price_ct": FIXED, "saving_ct_estimate": 1.0, "pv_slots": 0,
            "shortfall": 0, "slot_prices_ct": prices or [20.0] * 96, **extra}


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


async def start(when, plans, store=None, **kwargs):
    clock.set(when)
    hass, ctrl = await make(price=True, store={"price_plans": {p["day"]: p for p in plans}, **(store or {})}, **kwargs)
    pump(hass, False)
    await step(hass, ctrl, 0)
    return hass, ctrl


def pump(hass, on, power=KW * 1000):
    hass.states.set(RUNNING, "on" if on else "off")
    hass.states.set(POWER, str(power if on else 0))


async def step(hass, ctrl, minutes, outdoor=None):
    """`minutes` evaluations, one per minute (0 = one evaluation now)."""
    for i in range(max(1, minutes)):
        if minutes:
            clock.tick(minutes=1)
        set_outdoor(hass, outdoor or hass.states.get(OUTDOOR).state)
        if hass.states.get(MODE).state != "auto" and ctrl.frost_level == L.FROST_NONE and outdoor is None:
            hass.states.set(MODE, "auto")
        await ctrl._async_evaluate()


def test_planned_day_counts_the_measured_energy():
    async def scenario():
        prices = [20.0] * 96
        prices[4] = 10.0  # 01:00-01:15
        prices[5] = 0.0  # 01:15-01:30, PV slot
        hass, ctrl = await start(at(19, 1), [plan("2026-12-19", prices)])
        pump(hass, True)
        await step(hass, ctrl, 0)
        await step(hass, ctrl, 120)
        pump(hass, False)
        await step(hass, ctrl, 0)
        await step(hass, ctrl, 30)
        s = ctrl.savings
        q = KW / 4  # kWh per slot
        saving = q * 20 + q * 30 + 6 * q * 10
        assert s.today["saving_ct"] == pytest.approx(saving)
        assert s.month_ct == s.total_ct == pytest.approx(saving)
        attrs = s.today_attrs()
        assert attrs["energy_kwh"] == pytest.approx(1.2) and attrs["fixed_avg_ct"] == FIXED
        assert attrs["paid_avg_ct"] == pytest.approx((10 + 6 * 20) / 8) and attrs["unplanned_cost_ct"] == 0
        assert s.total_attrs() == {"since": "2026-12-19", "days_counted": 1,
                                   "history": [{"day": "2026-12-19", "saving_ct": round(saving, 2), "kwh": 1.2}]}

    run(scenario)


def test_frost_in_part_of_a_block_is_not_counted():
    async def scenario():
        hass, ctrl = await start(at(19, 1), [plan("2026-12-19")])
        pump(hass, True)
        await step(hass, ctrl, 0)
        await step(hass, ctrl, 30)
        set_outdoor(hass, "-3")
        await step(hass, ctrl, 0, outdoor="-3")
        assert ctrl.status == L.STATUS_FROST
        await step(hass, ctrl, 60, outdoor="-3")
        assert ctrl.savings.today["kwh"] == pytest.approx(KW / 2)
        assert ctrl.savings.today["saving_ct"] == pytest.approx(KW / 2 * 10)

    run(scenario)


def test_unplanned_run_is_subtracted():
    async def scenario():
        hass, ctrl = await start(at(19, 4), [plan("2026-12-19")])
        pump(hass, True)
        await step(hass, ctrl, 0)
        await step(hass, ctrl, 34)
        cost = KW * 34 / 60 * 20
        assert ctrl.savings.today["saving_ct"] == pytest.approx(-cost)
        assert ctrl.savings.total_ct == pytest.approx(-cost)
        assert ctrl.savings.today_attrs() == {"energy_kwh": 0.0, "paid_avg_ct": None, "fixed_avg_ct": None,
                                              "unplanned_cost_ct": round(cost, 2)}

    run(scenario)


def test_block_edge_between_two_evaluations_is_split():
    async def scenario():
        hass, ctrl = await start(at(19, 2, 59) - timedelta(seconds=30), [plan("2026-12-19")])
        pump(hass, True)
        await step(hass, ctrl, 0)
        await step(hass, ctrl, 2)  # 02:58:30 -> 03:00:30
        assert ctrl.savings.today["kwh"] == pytest.approx(KW * 1.5 / 60)
        assert ctrl.savings.today["unplanned_ct"] == pytest.approx(KW * 0.5 / 60 * 20)

    run(scenario)


@pytest.mark.parametrize("plans", [[], [plan("2026-12-19", slot_prices_ct=None)]])
def test_fallback_day_and_plan_without_slot_prices_count_nothing(plans):
    async def scenario():
        hass, ctrl = await start(at(19, 1), plans)
        pump(hass, True)
        await step(hass, ctrl, 0)
        await step(hass, ctrl, 60)
        s = ctrl.savings
        assert s.total_ct == 0 and s.days_counted == 0 and s.since is None and s.history == []

    run(scenario)


@pytest.mark.parametrize("case", ["heat", "manual", "hold", "switch_off", "test_mode", "no_power", "stopped"])
def test_not_counted(case):
    async def scenario():
        hass, ctrl = await start(at(19, 1), [plan("2026-12-19")], test_mode=case == "test_mode")
        pump(hass, case != "stopped")
        for _ in range(20):
            if case in ("heat", "manual"):
                hass.states.set(MODE, case)
            elif case == "hold":
                ctrl.hold_until = clock.now + timedelta(hours=1)
            elif case == "switch_off":
                ctrl.price_optimization = False
            elif case == "no_power":
                hass.states.set(POWER, "unavailable")
            elif case == "stopped":
                hass.states.set(POWER, "600")
            set_outdoor(hass, "5.0")
            await ctrl._async_evaluate()
            clock.tick(minutes=1)
        assert ctrl.savings.total_ct == 0 and ctrl.savings.days_counted == 0

    run(scenario)


def test_restart_in_a_block_keeps_the_totals_and_leaves_a_gap():
    async def scenario():
        hass, ctrl = await start(at(19, 1), [plan("2026-12-19")])
        pump(hass, True)
        await step(hass, ctrl, 0)
        await step(hass, ctrl, 30)
        clock.tick(seconds=30)
        await ctrl.async_unload()  # the last half minute is still counted
        payload = ctrl._payload()
        clock.tick(minutes=3)
        hass2, ctrl2 = await make(price=True, store=payload)
        pump(hass2, True)
        await step(hass2, ctrl2, 0)
        assert ctrl2.savings.today["kwh"] == pytest.approx(KW * 30.5 / 60, abs=1e-5)
        await step(hass2, ctrl2, 10)
        assert ctrl2.savings.today["kwh"] == pytest.approx(KW * 40.5 / 60, abs=1e-5)
        assert ctrl2.savings.days_counted == 1 and ctrl2.savings.since == "2026-12-19"

    run(scenario)


def test_pump_stop_is_counted_to_the_second():
    async def scenario():
        hass, ctrl = await start(at(19, 1), [plan("2026-12-19")])
        ctrl._on_running_change(hw_event(hass, RUNNING, "off", "on"))
        pump(hass, True)
        await step(hass, ctrl, 0)
        clock.tick(seconds=20)
        ctrl._on_running_change(hw_event(hass, RUNNING, "on", "off"))
        clock.tick(seconds=5)
        await ctrl._async_evaluate()
        assert ctrl.savings.today["kwh"] == pytest.approx(KW * 20 / 3600)

    run(scenario)


def test_midnight_and_month_change():
    async def scenario():
        jan = plan("2027-01-01", [40.0] * 96)
        hass, ctrl = await start(at(31, 23, 50), [plan("2026-12-31"), jan])
        pump(hass, True)
        await step(hass, ctrl, 0)
        await step(hass, ctrl, 9)
        clock.tick(seconds=30)  # 23:59:30, the next evaluation spans midnight
        await step(hass, ctrl, 0)
        await step(hass, ctrl, 1)
        s = ctrl.savings
        dec, first = -KW * 10 / 60 * 20, -KW * 0.5 / 60 * 40
        assert s.day == "2027-01-01"
        assert s.today["saving_ct"] == pytest.approx(first) and s.month_ct == pytest.approx(first)
        assert s.total_ct == pytest.approx(dec + first) and s.days_counted == 2
        assert [r["day"] for r in s.history] == ["2026-12-31", "2027-01-01"]
        assert s.history[0]["saving_ct"] == pytest.approx(dec, abs=0.01)

    run(scenario)


def test_month_is_kept_at_midnight_within_a_month_and_history_is_limited():
    async def scenario():
        old = [{"day": f"2026-11-{d:02d}", "saving_ct": 1.0, "kwh": 1.0} for d in range(1, 31)]
        store = {"price_savings": {"since": "2026-11-01", "day": "2026-12-18", "total_ct": 50, "month_ct": 20,
                                   "days_counted": 31, "counted_today": True, "history": old,
                                   "today": {"saving_ct": 5, "kwh": 2}}}
        _hass, ctrl = await start(at(19, 0, 1), [], store=store)
        s = ctrl.savings
        assert (s.month_ct, s.total_ct, s.today["saving_ct"]) == (20, 50, 0)
        assert s.history[0]["day"] == "2026-11-20" and s.history[-1] == {"day": "2026-12-18", "saving_ct": 5.0,
                                                                         "kwh": 2.0}

    run(scenario)


def test_running_pump_does_not_write_the_store_every_minute():
    async def scenario():
        hass, ctrl = await start(at(19, 1), [plan("2026-12-19")])
        pump(hass, True)
        await step(hass, ctrl, 5)
        ctrl._gate.mark(ctrl._payload(), clock.now)
        clock.tick(minutes=1)
        ctrl._account_savings(clock.now)
        assert not ctrl._gate.due(ctrl._payload(), clock.now)
        assert ctrl._gate.due(ctrl._payload(), clock.now + timedelta(minutes=5))

    run(scenario)


def test_computed_plan_stores_the_effective_slot_prices():
    async def scenario():
        from test_pricing import NOON, evaluate, set_prices, set_pv
        clock.set(NOON)
        hass, ctrl = await make(price=True)
        set_prices(hass, "2026-12-19")
        set_pv(hass, "2026-12-19")
        await evaluate(hass, ctrl)
        prices = ctrl.price_plans["2026-12-19"]["slot_prices_ct"]
        assert len(prices) == 96 and 0.0 in prices and max(prices) > 0
        assert "slot_prices_ct" not in (ctrl.status_attrs["price_plan"] or {})

    run(scenario)
