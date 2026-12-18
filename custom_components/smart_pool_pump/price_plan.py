"""Price-optimised daily schedule (1.1.0). Pure functions, no Home Assistant imports.

One day is split into 96 quarter-hour slots with a price each (ct/kWh, None = no price).
Slots with enough forecast PV power count as 0 ct. `plan_day` picks the cheapest blocks
under the shape rules: 2–3 blocks, each at least `min_block` minutes, gaps of at most
`max_gap` minutes, refill windows always included, nothing across midnight.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional, Sequence, Tuple

from .logic import DAY, LAST_MINUTE, UNUSED, Interval, length, merge_blocks

SLOT = 15
SLOTS = DAY // SLOT
MAX_BLOCKS = 3
FIRST_START = 30  # 00:30: the plan is written at 00:05, no block may start before this
MAX_MISSING = 4  # slots without a price that are tolerated (the hour skipped in spring)
_INF = float("inf")


class PlanError(Exception):
    """No price plan possible; the text is shown in the status reason."""


@dataclass
class DayPlan:
    blocks: List[Interval] = field(default_factory=list)  # 3 intervals, unused = UNUSED
    shortfall: int = 0  # minutes of the target runtime that do not fit the allowed window


# ---------------------------------------------------------------------------
# Slots
# ---------------------------------------------------------------------------
def price_slots(rows: Sequence[Tuple[datetime, float]], day: date) -> List[Optional[float]]:
    """(local start time, ct/kWh) rows -> 96 slot prices of `day`.

    Hourly prices are spread over the hour. The repeated hour in autumn is averaged.
    Raises PlanError while the day is not completely priced yet.
    """
    found: Dict[int, List[float]] = {}
    for start, price in rows:
        if start.date() == day:
            found.setdefault((start.hour * 60 + start.minute) // SLOT, []).append(price)
    slots: List[Optional[float]] = [None] * SLOTS
    for i in range(SLOTS):
        if i in found:
            slots[i] = sum(found[i]) / len(found[i])
        elif i % 4:
            slots[i] = slots[i - 1]
    if slots.count(None) > MAX_MISSING:
        raise PlanError(f"no Tibber prices for {day.isoformat()}")
    return slots


def pv_slots(wh_periods: Sequence[Tuple[datetime, float]], day: date, free_power_w: float) -> List[bool]:
    """Forecast.Solar energy per period -> slots whose forecast power is >= `free_power_w`.

    A value is the energy of the period that ENDS at its timestamp (the first one of a
    day is sunrise with 0 Wh), so power = Wh / length of the period.
    """
    out = [False] * SLOTS
    points = sorted((t, wh) for t, wh in wh_periods if t.date() == day)
    for (t0, _), (t1, wh) in zip(points, points[1:]):
        hours = (t1 - t0).total_seconds() / 3600.0
        if hours <= 0 or wh / hours < free_power_w:
            continue
        a, b = t0.hour * 60 + t0.minute, t1.hour * 60 + t1.minute
        for i in range(int(math.ceil(a / SLOT)), b // SLOT):
            out[i] = True
    return out


def effective_prices(prices: Sequence[Optional[float]], free: Sequence[bool]) -> List[Optional[float]]:
    return [None if p is None else (0.0 if f else p) for p, f in zip(prices, free)]


def average_price(blocks: Sequence[Interval], prices: Sequence[Optional[float]]) -> Optional[float]:
    """Mean price over the minutes of the blocks (slots without a price are left out)."""
    values = [prices[m // SLOT] for b in blocks if length(b) for m in range(b[0], b[1])]
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def planned_pv_slots(blocks: Sequence[Interval], free: Sequence[bool]) -> int:
    """Number of PV slots the blocks use."""
    return len({m // SLOT for b in blocks if length(b) for m in range(b[0], b[1]) if free[m // SLOT]})


# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------
def plan_day(
    prices: Sequence[Optional[float]],
    target: int,
    window: Interval,
    *,
    refills: Sequence[Interval] = (),
    min_block: int = 45,
    max_gap: int = 600,
    first_start_max: Optional[int] = None,
    last_end_min: Optional[int] = None,
) -> DayPlan:
    """Cheapest blocks for `target` minutes inside `window` (minutes, end up to 1440).

    `refills` are always covered; a refill window that is not extended keeps its own
    length, every other block has at least `min_block` minutes. `first_start_max` and
    `last_end_min` limit the gap around midnight. Raises PlanError if nothing fits.
    """
    if target <= 0:
        raise PlanError("no runtime to plan")
    refills = [r for r in refills if length(r) and r[0] < r[1]]
    lo, hi = window
    if not 0 <= lo < hi <= DAY:
        raise PlanError("invalid day window")
    if target >= min(hi, LAST_MINUTE) - lo:
        full = min(hi, LAST_MINUTE) - lo
        return DayPlan(merge_blocks([(lo, min(hi, LAST_MINUTE)), *refills]), target - full)

    must = [any(r[0] < (i + 1) * SLOT and i * SLOT < r[1] for r in refills) for i in range(SLOTS)]
    allowed = [must[i] or (lo <= i * SLOT and (i + 1) * SLOT <= hi and prices[i] is not None)
               for i in range(SLOTS)]
    need = max(int(math.ceil(target / SLOT)), sum(must))
    if need > sum(allowed):
        need = sum(allowed)
    slots = _cheapest(prices, allowed, must, need, max(1, int(math.ceil(min_block / SLOT))),
                      max(1, max_gap // SLOT), first_start_max, last_end_min)
    if slots is None:
        raise PlanError(f"{target} min do not fit the block rules (min. {min_block} min per block, "
                        f"max. {max_gap / 60:g} h between blocks)")
    blocks = [[a * SLOT, min(b * SLOT, LAST_MINUTE)] for a, b in slots]
    _trim(blocks, prices, target, refills, min_block, max_gap, first_start_max, last_end_min)
    return DayPlan([(a, b) for a, b in blocks] + [UNUSED] * (MAX_BLOCKS - len(blocks)))


def _cheapest(prices, allowed, must, need, min_len, gap, first_start_max, last_end_min):
    """Dynamic program over (blocks, end slot, slots used). Returns [(start, end)] or None."""
    cost = [0.0] * (SLOTS + 1)
    musts = [0] * (SLOTS + 1)
    for i in range(SLOTS):
        cost[i + 1] = cost[i] + (prices[i] or 0.0)
        musts[i + 1] = musts[i] + must[i]

    layers: List[Dict[Tuple[int, int], Tuple[float, int, Optional[Tuple[int, int]]]]] = []
    for b in range(MAX_BLOCKS):
        cur: Dict[Tuple[int, int], Tuple[float, int, Optional[Tuple[int, int]]]] = {}
        for s in range(SLOTS):
            if not allowed[s]:
                continue
            # cheapest way to reach a block start at s, per number of slots used before it
            base: Dict[int, Tuple[float, Optional[Tuple[int, int]]]] = {}
            if b == 0:
                if musts[s] == 0 and (first_start_max is None or s * SLOT <= first_start_max):
                    base[0] = (0.0, None)
            else:
                for e in range(max(1, s - gap), s):
                    if musts[s] != musts[e]:
                        continue  # a refill window must not lie in a gap
                    for used in range(1, need):
                        hit = layers[b - 1].get((e, used))
                        if hit is not None and hit[0] < base.get(used, (_INF, None))[0] - 1e-9:
                            base[used] = (hit[0], (e, used))
            if not base:
                continue
            for t in range(s + 1, min(SLOTS, s + need) + 1):
                if not allowed[t - 1]:
                    break
                size = t - s
                if size < min_len and musts[t] - musts[s] != size:
                    continue  # too short, and not just a refill window
                for used, (before, parent) in base.items():
                    total = used + size
                    if total > need:
                        continue
                    value = before + cost[t] - cost[s]
                    if value < cur.get((t, total), (_INF, 0, None))[0] - 1e-9:
                        cur[(t, total)] = (value, s, parent)
        layers.append(cur)

    def best(b: int):
        ends = [(v[0], t) for (t, used), v in layers[b].items()
                if used == need and musts[SLOTS] == musts[t]
                and (last_end_min is None or t * SLOT >= last_end_min)]
        return min(ends) + (b,) if ends else None

    options = [x for x in (best(1), best(2)) if x is not None]
    if not options:  # one block only when two are not possible
        options = [x for x in (best(0),) if x is not None]
    if not options:
        return None
    choice = options[0]
    for other in options[1:]:
        if other[0] < choice[0] - 1e-6:  # same price → fewer pump starts
            choice = other
    _value, end, b = choice
    out: List[Tuple[int, int]] = []
    key: Optional[Tuple[int, int]] = (end, need)
    while key is not None:
        _v, start, parent = layers[b][key]
        out.append((start, key[0]))
        key, b = parent, b - 1
    return out[::-1]


def _trim(blocks, prices, target, refills, min_block, max_gap, first_start_max, last_end_min) -> None:
    """Cut the minutes the 15-min grid added, at the most expensive block edges first."""

    def valid() -> bool:
        for a, b in blocks:
            inside = [r for r in refills if a <= r[0] and r[1] <= b]
            only_refill = bool(inside) and a == min(r[0] for r in inside) and b == max(r[1] for r in inside)
            if b - a < min_block and not only_refill:
                return False
        if any(not any(a <= r[0] and r[1] <= b for a, b in blocks) for r in refills):
            return False
        if any(blocks[i + 1][0] - blocks[i][1] > max_gap for i in range(len(blocks) - 1)):
            return False
        if first_start_max is not None and blocks[0][0] > first_start_max:
            return False
        return last_end_min is None or blocks[-1][1] >= last_end_min

    excess = sum(b - a for a, b in blocks) - target
    edges = []
    for i, (a, b) in enumerate(blocks):
        edges.append((-(prices[(b - 1) // SLOT] or 0.0), 0, i, 1))
        edges.append((-(prices[a // SLOT] or 0.0), 1, i, 0))
    for _price, _order, i, side in sorted(edges):
        for cut in range(min(excess, SLOT - 1), 0, -1):
            old = blocks[i][side]
            blocks[i][side] = old - cut if side else old + cut
            if valid():
                excess -= cut
                break
            blocks[i][side] = old
