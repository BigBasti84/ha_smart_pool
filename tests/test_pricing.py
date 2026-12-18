"""Price plans in the controller (pricing.py) on stubbed Home Assistant."""

from __future__ import annotations

from datetime import datetime, timedelta

from conftest import logic as L
from ha_stubs import UTC, FakeEntry, clock
from test_controller import OUTDOOR, _env, actions, entries, evaluate as _evaluate, make, run, set_outdoor  # noqa: F401
from test_price_plan import REAL, hourly

NOON = datetime(2026, 12, 18, 13, 5, tzinfo=UTC)


def set_prices(hass, *days, values=None):
    values = values or hourly(REAL)
    hass.services.registered.add(("tibber", "get_prices"))
    rows = []
    for day in days:
        start = datetime.fromisoformat(f"{day}T00:00:00+00:00")
        rows += [{"start_time": (start + timedelta(minutes=15 * i)).isoformat(), "price": v / 100}
                 for i, v in enumerate(values)]
    hass.services.responses[("tibber", "get_prices")] = {"prices": {"Home": rows}}


def set_pv(hass, day):
    hass.config_entries.entries["forecast_solar"] = [FakeEntry(entry_id="fs")]
    hass.solar_forecast = {f"{day}T{h:02d}:00:00+00:00": wh
                           for h, wh in ((9, 0), (10, 700), (11, 1100), (12, 1300), (13, 1250), (14, 900))}


async def evaluate(hass, ctrl, **tick):
    """Evaluation with a fresh outdoor reading (a stale one would mean frost)."""
    clock.tick(**tick)
    set_outdoor(hass, hass.states.get(OUTDOOR).state)
    await _evaluate(hass, ctrl)


def fetches(hass):
    return len(hass.services.by_domain("tibber"))


def times(ctrl, attr="active_schedule"):
    return sorted(t.split()[0] for t in ctrl.status_attrs[attr] if t != "unused")


def test_plan_is_computed_at_noon_and_written_once_after_midnight():
    async def scenario():
        clock.set(NOON)
        hass, ctrl = await make(price=True)
        set_prices(hass, "2026-12-19")
        set_pv(hass, "2026-12-19")
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, minutes=1)
        attr = ctrl.status_attrs["price_plan"]
        assert list(attr) == ["day", "source", "avg_price_ct", "fixed_avg_price_ct", "saving_ct_estimate",
                              "pv_slots", "blocks"]
        assert attr["day"] == "2026-12-19" and attr["source"] == "tibber+pv" and attr["pv_slots"] > 0
        assert attr["avg_price_ct"] < attr["fixed_avg_price_ct"] and attr["saving_ct_estimate"] > 0
        assert fetches(hass) == 1 and actions(ctrl).count("price_plan") == 1
        assert hass.services.writes() == []  # today keeps the fixed schedule
        assert times(ctrl) == ["01:00-02:30", "04:30-06:00", "13:00-14:00"]

        clock.set(datetime(2026, 12, 19, 0, 0, 5, tzinfo=UTC))
        await evaluate(hass, ctrl)
        assert hass.services.writes() == []
        clock.set(datetime(2026, 12, 19, 0, 5, 5, tzinfo=UTC))
        await evaluate(hass, ctrl)
        written = len(hass.services.writes())
        assert written > 0 and actions(ctrl).count("price_plan_written") == 1
        await evaluate(hass, ctrl, minutes=4)
        assert times(ctrl) == attr["blocks"] and "price plan 2026-12-19" in ctrl.status_attrs["reason"]
        assert ctrl.last_structure_rewrite_day == "2026-12-19"
        for _ in range(20):
            await evaluate(hass, ctrl, minutes=30)
        assert len(hass.services.writes()) == written

    run(scenario)


def test_plan_survives_a_restart():
    async def scenario():
        clock.set(NOON)
        hass, ctrl = await make(price=True)
        set_prices(hass, "2026-12-19")
        await evaluate(hass, ctrl)
        payload = ctrl._payload()
        clock.set(datetime(2026, 12, 19, 8, 0, tzinfo=UTC))
        hass2, ctrl2 = await make(price=True, store=payload)
        await evaluate(hass2, ctrl2)
        assert ctrl2.status_attrs["price_plan"]["day"] == "2026-12-19"
        assert ctrl2.status_attrs["price_plan"]["source"] == "tibber"
        assert times(ctrl2, "planned_schedule") == ctrl2.status_attrs["price_plan"]["blocks"]

    run(scenario)


def test_missing_prices_fall_back_to_the_fixed_schedule():
    async def scenario():
        clock.set(NOON)
        hass, ctrl = await make(price=True)
        set_prices(hass)  # action exists, no prices yet
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, minutes=1)
        assert fetches(hass) == 1  # not every minute
        await evaluate(hass, ctrl, minutes=10)
        assert fetches(hass) == 2
        clock.set(datetime(2026, 12, 19, 0, 5, 5, tzinfo=UTC))
        await evaluate(hass, ctrl)  # last tries until 00:25
        clock.set(datetime(2026, 12, 19, 0, 25, 5, tzinfo=UTC))
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, minutes=1)
        attrs = ctrl.status_attrs
        assert attrs["price_plan"]["source"] == "fallback"
        assert attrs["price_plan"]["blocks"] == ["01:00-02:30", "04:30-06:00", "13:00-14:00"]
        assert "no price plan for 2026-12-19 (no Tibber prices for 2026-12-19)" in attrs["reason"]
        assert [e["value"] for e in entries(ctrl, "price_plan_fallback")] == ["2026-12-18", "2026-12-19"]
        assert hass.services.writes() == []

    run(scenario)


def test_late_prices_shortly_after_midnight_and_yesterdays_plan_stays_until_then():
    async def scenario():
        clock.set(NOON)
        hass, ctrl = await make(price=True)
        set_prices(hass, "2026-12-19")
        await evaluate(hass, ctrl)
        clock.set(datetime(2026, 12, 19, 0, 5, 5, tzinfo=UTC))
        await evaluate(hass, ctrl)
        await evaluate(hass, ctrl, minutes=4)
        plan = times(ctrl)
        before = len(hass.services.writes())
        set_prices(hass)  # no prices for the 20th
        clock.set(datetime(2026, 12, 20, 0, 6, tzinfo=UTC))
        await evaluate(hass, ctrl)
        assert len(hass.services.writes()) == before and times(ctrl) == plan
        set_prices(hass, "2026-12-20", values=hourly(REAL[::-1]))
        await evaluate(hass, ctrl, minutes=6)
        await evaluate(hass, ctrl, minutes=1)
        assert len(hass.services.writes()) > before
        assert times(ctrl) == ctrl.status_attrs["price_plan"]["blocks"] != plan

    run(scenario)


def test_gap_around_midnight_uses_the_plan_of_the_day_before():
    async def scenario():
        clock.set(NOON)
        hass, ctrl = await make(price=True)
        previous = None
        for offset in range(1, 5):
            day = datetime(2026, 12, 18 + offset, tzinfo=UTC).date()
            set_prices(hass, day.isoformat(), values=hourly(REAL[offset * 5:] + REAL[:offset * 5]))
            clock.set(datetime(2026, 12, 17 + offset, 13, 5, tzinfo=UTC))
            await evaluate(hass, ctrl)
            blocks = sorted(tuple(b) for b in ctrl.price_plans[day.isoformat()]["blocks"] if b[0] != b[1])
            if previous:
                assert blocks[0][0] + 1440 - previous <= 600
            previous = blocks[-1][1]

    run(scenario)


def test_summer_plan_stays_in_the_window_with_the_refills():
    async def scenario():
        clock.set(NOON)
        hass, ctrl = await make(price=True, season="summer", store={"water_temp": 25.0})
        set_prices(hass, "2026-12-19")
        await evaluate(hass, ctrl)
        blocks = [tuple(b) for b in ctrl.price_plans["2026-12-19"]["blocks"] if b[0] != b[1]]
        assert all(480 <= a < b <= 1200 for a, b in blocks)
        assert all(any(L.covers(b, r) for b in blocks) for r in ((540, 570), (1080, 1110)))
        assert L.total_minutes(blocks) == ctrl.decision.target_runtime == 675

    run(scenario)


def test_switch_off_frost_and_season_change():
    async def scenario():
        clock.set(NOON)
        hass, ctrl = await make(price=True)
        set_prices(hass, "2026-12-19")
        await evaluate(hass, ctrl)
        clock.set(datetime(2026, 12, 19, 0, 5, 5, tzinfo=UTC))
        set_outdoor(hass, "-3")
        await evaluate(hass, ctrl)
        assert ctrl.status == L.STATUS_FROST
        assert all(not e.startswith("time.") for e, _v in hass.services.writes())
        # plan of another season is not used
        ctrl.season = "summer"
        assert ctrl._effective_plan(clock.now) is None
        ctrl.season = "winter"
        assert ctrl._effective_plan(clock.now) is not None
        ctrl.set_price_optimization(False)
        await hass.drain()
        assert ctrl.status_attrs["price_plan"] is None
        assert times(ctrl, "planned_schedule") == ["01:00-02:30", "04:30-06:00", "13:00-14:00"]
        assert entries(ctrl, "price_optimization")[-1]["value"] == "off"

    run(scenario)


def test_price_service_error_never_disturbs_the_evaluation():
    async def scenario():
        clock.set(NOON)
        hass, ctrl = await make(price=True)
        set_prices(hass)
        hass.services.fail_services.add(("tibber", "get_prices"))
        await evaluate(hass, ctrl)
        assert ctrl.status == L.STATUS_WINTER_NORMAL and ctrl._price_busy is False
        assert "RuntimeError" in ctrl._price_error["2026-12-19"]

    run(scenario)
