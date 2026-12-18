"""Pure decision logic for Smart Pool Pump.

No Home Assistant imports: everything here is a function of its inputs, so it can
be unit tested without HA. The controller (controller.py) collects the inputs,
calls `decide()`, and writes the result to the Vistapool entities.

Priorities: frost protection > manual hold > season logic (summer/winter).
Times are minutes after midnight (0..1439). An interval is (start, end).

Vistapool controller rules (live result 2026-12-10, v1.0.4):
- it does not accept intervals that cross midnight (22:00–02:00 → end `unknown`),
  so a block crossing midnight is split into two intervals (…–23:59 + 00:00–…);
- it does not accept zero-length intervals (start = end, reverted after ~30 s) and
  has no enable flag per interval, so an unused interval is written as a 1-minute
  "filler" directly after (or before) a used interval (no extra pump start).
Internally an unused interval is UNUSED = (0, 0); a 1-minute or zero-length
interval read from the pool counts as unused (`normalize_active`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from typing import List, Optional, Sequence, Tuple

DAY = 1440

STATUS_SUMMER_FILTRATION = "summer_filtration"
STATUS_SUMMER_HEATING = "summer_heating"
STATUS_SUMMER_IDLE = "summer_idle"
STATUS_WINTER_NORMAL = "winter_normal"
STATUS_FROST = "frost"
STATUS_FROST_EXTREME = "frost_extreme"
STATUS_MANUAL_HOLD = "manual_hold"
STATUS_WAITING_UNAVAILABLE = "waiting_unavailable"
STATUS_OPTIONS = [
    STATUS_SUMMER_FILTRATION,
    STATUS_SUMMER_HEATING,
    STATUS_SUMMER_IDLE,
    STATUS_WINTER_NORMAL,
    STATUS_FROST,
    STATUS_FROST_EXTREME,
    STATUS_MANUAL_HOLD,
    STATUS_WAITING_UNAVAILABLE,
]

FROST_NONE = "none"
FROST = "frost"
FROST_EXTREME = "extreme"

Interval = Tuple[int, int]
UNUSED: Interval = (0, 0)
LAST_MINUTE = DAY - 1  # 23:59, latest interval end the pool accepts (24:00 is not representable)
FILLER_LEN = 1  # minutes of the interval that stands for "unused" on the pool


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------
def parse_hhmm(value: object) -> Optional[int]:
    """'HH:MM' or 'HH:MM:SS' -> minutes after midnight; None if invalid."""
    if value is None:
        return None
    parts = str(value).strip().split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        hours, minutes = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        return None
    return hours * 60 + minutes


def fmt_time(minutes: int) -> str:
    """Minutes after midnight -> 'HH:MM:SS' (the format time entities report)."""
    minutes %= DAY
    return f"{minutes // 60:02d}:{minutes % 60:02d}:00"


def length(interval: Interval) -> int:
    return (interval[1] - interval[0]) % DAY


def _segments(interval: Interval) -> List[Tuple[int, int]]:
    """Interval -> list of non-wrapping [a, b) segments on 0..1440."""
    start, end = interval
    if length(interval) == 0:
        return []
    if start < end:
        return [(start, end)]
    segs = [(start, DAY)]
    if end > 0:
        segs.append((0, end))
    return segs


def contains(interval: Interval, minute: int) -> bool:
    return any(a <= minute < b for a, b in _segments(interval))


def covers(interval: Interval, window: Interval) -> bool:
    """True if `window` lies completely inside `interval`."""
    win = _segments(window)
    own = _segments(interval)
    return all(any(a <= wa and wb <= b for a, b in own) for wa, wb in win)


def total_minutes(intervals: Sequence[Optional[Interval]]) -> int:
    """Minutes of the union of the intervals (overlaps counted once)."""
    minutes = set()
    for iv in intervals:
        if iv is None:
            continue
        for a, b in _segments(iv):
            minutes.update(range(a, b))
    return len(minutes)


def merge_blocks_info(blocks: Sequence[Interval], slots: int = 3) -> Tuple[List[Interval], List[str]]:
    """Merge blocks into `slots` intervals that never cross midnight.

    A block crossing midnight is split at midnight (…–23:59 + 00:00–…). Overlapping
    or touching blocks are merged. If more than `slots` blocks remain, the smallest
    gap between two blocks of the same day is closed (never loses runtime) and
    noted. Unused slots are UNUSED. Returns (intervals, notes).
    """
    notes: List[str] = []
    segs = sorted(s for b in blocks for s in _segments(b))
    if any(len(_segments(b)) > 1 for b in blocks):
        notes.append("block crossing midnight split at 00:00")
    merged: List[List[int]] = []
    for a, b in segs:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    while len(merged) > slots:
        gaps = [(merged[i + 1][0] - merged[i][1], i) for i in range(len(merged) - 1)]
        gap, i = min(gaps)
        notes.append(f"gap {fmt_time(merged[i][1])[:5]}–{fmt_time(merged[i + 1][0])[:5]} ({gap} min) "
                     f"closed to fit {slots} intervals")
        merged[i][1] = merged[i + 1][1]
        merged.pop(i + 1)
    result: List[Interval] = []
    for a, b in merged:
        b = min(b, LAST_MINUTE)  # 24:00 is not representable → 23:59
        if b - a > 0:
            result.append((a, b))
    result.sort(key=lambda iv: iv[0])
    return result + [UNUSED] * (slots - len(result)), notes


def merge_blocks(blocks: Sequence[Interval], slots: int = 3) -> List[Interval]:
    """Intervals of `merge_blocks_info` without the notes."""
    return merge_blocks_info(blocks, slots)[0]


def is_filler(interval: Optional[Interval]) -> bool:
    """A 1-minute interval within one day = the pool's representation of "unused"."""
    return interval is not None and interval[1] - interval[0] == FILLER_LEN


def _overlaps(a: Interval, b: Interval) -> bool:
    return any(sa < eb and sb < ea for sa, ea in _segments(a) for sb, eb in _segments(b))


def normalize_active(intervals: Sequence[Optional[Interval]]) -> List[Optional[Interval]]:
    """Schedule read from the pool → zero-length and 1-minute filler intervals become UNUSED.

    Since 1.0.7 a 1-minute interval that lies inside (overlaps) a used interval is
    NOT unused: it is kept as it is, so the overlap check reports it and the
    schedule does not match the plan (live 2026-12-10: 3 = 02:00–02:01 inside
    2 = 01:00–02:30). A filler directly after/before a used interval only touches it.
    """
    used = [iv for iv in intervals if iv is not None and length(iv) and not is_filler(iv)]
    out: List[Optional[Interval]] = []
    for iv in intervals:
        if iv is not None and length(iv) == 0:
            out.append(UNUSED)
        elif is_filler(iv) and not any(_overlaps(iv, u) for u in used):  # type: ignore[arg-type]
            out.append(UNUSED)
        else:
            out.append(iv)
    return out


def fill_unused(schedule: Sequence[Interval]) -> List[Interval]:
    """Replace UNUSED slots by 1-minute fillers the pool accepts.

    A filler is placed directly after the end of a used interval (or filler), else
    directly before a start, never crossing midnight and never overlapping, so the
    pump does not get an extra start. Without any used interval the fillers form a
    chain from 00:00. If the used intervals leave no free minute (whole day), the
    longest interval gives up its last minute.
    """
    out: List[Interval] = list(schedule)
    for idx, iv in enumerate(out):
        if length(iv):
            continue
        others = [x for j, x in enumerate(out) if j != idx and length(x)]
        taken = set()
        for x in others:
            for a, b in _segments(x):
                taken.update(range(a, b))
        anchors = sorted(others, key=lambda x: x[0])
        cand: Optional[Interval] = None
        for _s, e in anchors:  # after an end
            if e + FILLER_LEN <= LAST_MINUTE and e not in taken:
                cand = (e, e + FILLER_LEN)
                break
        if cand is None:
            for s0, _e in anchors:  # before a start
                if s0 - FILLER_LEN >= 0 and (s0 - FILLER_LEN) not in taken:
                    cand = (s0 - FILLER_LEN, s0)
                    break
        if cand is None and not anchors:
            cand = (0, FILLER_LEN)
        if cand is None:
            j = max((j for j, x in enumerate(out) if j != idx and length(x) > FILLER_LEN),
                    key=lambda j: length(out[j]))
            a, b = out[j]
            out[j] = (a, b - FILLER_LEN)
            cand = (b - FILLER_LEN, b)
        out[idx] = cand
    return out


def assign_slots(
    desired: Sequence[Interval],
    current_raw: Sequence[Tuple[Optional[int], Optional[int]]],
) -> List[Interval]:
    """Order the desired intervals over the pool slots with the fewest writes.

    Tries every slot order (3! = 6), fewest changed fields first, and returns the
    first one for which a safe write order exists (`plan_schedule_writes`).
    Falls back to the order with the fewest changed fields. Cached: since 1.0.6 the
    planned schedule is shown in this slot order on every evaluation.
    """
    return list(_assign_slots_cached(tuple(tuple(iv) for iv in desired),
                                     tuple(tuple(r) for r in current_raw)))


@lru_cache(maxsize=32)
def _assign_slots_cached(
    desired: Tuple[Interval, ...],
    current_raw: Tuple[Tuple[Optional[int], Optional[int]], ...],
) -> Tuple[Interval, ...]:
    from itertools import permutations

    current = [(a, b) if a is not None and b is not None else None for a, b in current_raw]

    def changes(order: Sequence[Interval]) -> int:
        n = 0
        for i, iv in enumerate(order):
            cur = current_raw[i] if i < len(current_raw) else (None, None)
            n += (cur[0] != iv[0]) + (cur[1] != iv[1])
        return n

    orders = sorted(dict.fromkeys(permutations(desired)), key=changes)  # stable: keeps first-best
    for order in orders:
        if plan_schedule_writes(current, list(order), list(current_raw)) is not None:
            return tuple(order)
    return tuple(orders[0]) if orders else tuple(desired)


def schedule_for_pool(
    planned: Sequence[Interval],
    current_raw: Sequence[Tuple[Optional[int], Optional[int]]],
) -> List[Interval]:
    """Planned schedule → values to write: fillers for unused slots, best slot order.

    The slot order is the one with the fewest writes that has a safe write order
    (1.0.5, kept in 1.0.6 – the user's decision "option A" of 2026-12-10). It is not
    always "earliest → interval 1"; the planned schedule is reported in this order,
    so planned[i] and active[i] both belong to pool interval i+1.
    """
    return assign_slots(fill_unused(planned), current_raw)


def plan_structure(intervals: Sequence[Optional[Interval]]) -> Tuple[int, ...]:
    """Shape of a schedule: start minutes of the used intervals, sorted (since 1.0.6).

    1-minute fillers and zero-length intervals count as unused. Two schedules with
    the same structure differ only in their end times (= runtime, handled by the
    runtime threshold). A different number of used intervals or different start
    times is a structure change. The slot order does not matter (option A).
    """
    return tuple(sorted(iv[0] for iv in normalize_active(intervals) if iv is not None and length(iv)))


def schedule_matches(
    active: Sequence[Optional[Interval]],
    speeds: Sequence[Optional[str]],
    planned: Sequence[Interval],
    speed: Optional[str],
) -> bool:
    """Planned == active slot by slot (times and, for used slots, speed).

    `planned` is in pool slot order (`schedule_for_pool`). Unused slots (zero-length
    or 1-minute filler on the pool) match an unused planned slot whatever their speed.
    """
    act = normalize_active(active)
    plan = normalize_active(planned)
    if len(act) != len(plan):
        return False
    for idx, (a, p) in enumerate(zip(act, plan)):
        if a is None or p is None:
            return False
        if length(p) == 0:
            if length(a) != 0:
                return False
            continue
        if tuple(a) != tuple(p):
            return False
        if speed is not None and (idx >= len(speeds) or speeds[idx] != speed):
            return False
    return True


def validate_schedule(intervals: Sequence[Optional[Interval]]) -> List[str]:
    """Return problems of a schedule read from the pool (empty list = valid)."""
    problems: List[str] = []
    used: List[Tuple[int, Interval]] = []
    for idx, iv in enumerate(intervals, start=1):
        if iv is None:
            problems.append(f"interval {idx} has an unknown/invalid time")
            continue
        if length(iv):
            if iv[1] < iv[0]:
                problems.append(f"interval {idx} crosses midnight")
            used.append((idx, iv))
    for i in range(len(used)):
        for j in range(i + 1, len(used)):
            (ia, a), (ib, b) = used[i], used[j]
            if any(sa < eb and sb < ea for sa, ea in _segments(a) for sb, eb in _segments(b)):
                problems.append(f"intervals {ia} and {ib} overlap")
    return problems


def plan_schedule_writes(
    current: Sequence[Optional[Interval]],
    desired: Sequence[Interval],
    current_raw: Optional[Sequence[Tuple[Optional[int], Optional[int]]]] = None,
) -> Optional[List[Tuple[int, str, int]]]:
    """Order single-field writes so the pool never sees an overlapping schedule.

    The Vistapool controller checks every single time write against the schedule
    it has at that moment and rejects (reverts) a write that would make intervals
    overlap. Writing start/end one by one in slot order can pass through such a
    state (e.g. `1_start=09:00` while `1_end` is still 19:00 overlaps 06:00–11:00),
    and then every later write is rejected too.

    Returns the shortest list of (slot index, "start"|"end", minutes) writes from
    `current` to `desired` where no intermediate schedule has a problem the one
    before it did not have (overlap, unknown time, interval crossing midnight,
    zero-length interval – the controller rejects all of them; since v1.0.5).
    Returns None if no such order exists (the caller then writes in plain order).
    `current_raw` gives the single fields when one of them is unknown (None).
    """
    n = len(desired)
    raw: List[Tuple[Optional[int], Optional[int]]] = []
    for i in range(n):
        if current_raw is not None and i < len(current_raw):
            raw.append(tuple(current_raw[i]))  # type: ignore[arg-type]
        elif i < len(current) and current[i] is not None:
            raw.append(tuple(current[i]))  # type: ignore[arg-type]
        else:
            raw.append((None, None))
    start_state = tuple(v for pair in raw for v in pair)
    goal = tuple(v for iv in desired for v in iv)
    if start_state == goal:
        return []

    # Candidate values per field: its target, every other target value (an interval
    # may pass through another one's free position on the way), and the current
    # values of the field and its partner.
    cands: List[List[int]] = []
    for f in range(2 * n):
        partner = f + 1 if f % 2 == 0 else f - 1
        vals = [goal[f], goal[partner]] + [g for g in goal]
        for v in (start_state[f], start_state[partner]):
            if v is not None:
                vals.append(v)
        cands.append(list(dict.fromkeys(vals)))

    def problems(state: Tuple[Optional[int], ...]) -> frozenset:
        ivs: List[Optional[Interval]] = []
        found: List[str] = []
        for i in range(n):
            a, b = state[2 * i], state[2 * i + 1]
            ivs.append(None if a is None or b is None else (a, b))
            if a is not None and a == b:
                found.append(f"interval {i + 1} has zero length")
        return frozenset(validate_schedule(ivs) + found)

    from collections import deque

    prev: dict = {start_state: None}
    queue = deque([start_state])
    while queue:
        state = queue.popleft()
        p_now = problems(state)
        for f in range(2 * n):
            for v in cands[f]:
                if state[f] == v:
                    continue
                nxt = state[:f] + (v,) + state[f + 1:]
                if nxt in prev or not problems(nxt) <= p_now:
                    continue
                prev[nxt] = (state, f, v)
                if nxt == goal:
                    steps: List[Tuple[int, str, int]] = []
                    cur = nxt
                    while prev[cur] is not None:
                        before, field_idx, value = prev[cur]
                        steps.append((field_idx // 2, "start" if field_idx % 2 == 0 else "end", value))
                        cur = before
                    steps.reverse()
                    return steps
                queue.append(nxt)
    return None


def pick_outdoor_source(
    candidates: Sequence[Tuple[str, Optional[float], Optional[datetime]]],
    now: datetime,
    max_age_min: float,
) -> Tuple[Optional[float], Optional[str], List[str]]:
    """First valid source of the chain.

    candidates: (entity_id, value or None if unavailable/invalid, last report time).
    A source is invalid when it has no value or its last report is older than
    max_age_min. Returns (value, entity_id, list of why earlier sources were skipped).
    """
    skipped: List[str] = []
    for entity_id, value, updated in candidates:
        if not entity_id:
            continue
        if value is None:
            skipped.append(f"{entity_id}: unavailable")
            continue
        if updated is not None and (now - updated).total_seconds() > max_age_min * 60:
            age = (now - updated).total_seconds() / 60
            skipped.append(f"{entity_id}: stale ({age:.0f} min)")
            continue
        return value, entity_id, skipped
    return None, None, skipped


# ---------------------------------------------------------------------------
# Config / inputs / result
# ---------------------------------------------------------------------------
@dataclass
class LogicConfig:
    pool_volume_m3: float = 45.0
    flow_medium_m3h: float = 6.0
    summer_min_runtime: int = 120
    summer_max_runtime: int = 720
    refill_windows: Tuple[Interval, Interval] = ((540, 570), (1080, 1110))
    schedule_threshold: int = 60
    heat_target_c: float = 31.0
    heat_min_switch_min: int = 15
    winter_runtime: int = 240
    winter_night_start: int = 1 * 60
    winter_night_pause: int = 120
    winter_day_start: int = 13 * 60
    winter_day_length: int = 60
    frost_temp_c: float = 2.0
    extreme_frost_temp_c: float = -10.0
    frost_hysteresis_c: float = 1.0
    # 1.0.10: a frost level is lowered only after the exit condition held this long (0 = at once)
    frost_exit_delay_min: float = 10.0
    # 1.1.0: price plan rules (price_plan.py); the window applies to price plans in summer only
    summer_window: Interval = (8 * 60, 20 * 60)
    price_min_block: int = 45
    price_max_gap: int = 600


@dataclass
class LogicInputs:
    now: datetime
    season: str  # "summer" | "winter"
    outdoor_temp: Optional[float]  # None = no valid source
    water_temp: Optional[float]  # last trusted pool temperature
    runtime_today: float  # minutes
    pv_active: bool
    heating_enabled: bool
    hold_active: bool
    prev_frost_level: str = FROST_NONE
    heat_active: bool = False
    heat_changed_at: Optional[datetime] = None
    active_schedule: Sequence[Optional[Interval]] = (UNUSED, UNUSED, UNUSED)
    active_speeds: Sequence[Optional[str]] = (None, None, None)
    current_mode: Optional[str] = None
    current_switch: Optional[bool] = None
    pump_running: Optional[bool] = None
    pool_available: bool = True
    last_threshold_rewrite_day: Optional[str] = None
    last_structure_rewrite_day: Optional[str] = None
    force_schedule: bool = False
    # interval times as the pool reports them (None = unknown); default: from active_schedule
    active_raw: Optional[Sequence[Tuple[Optional[int], Optional[int]]]] = None
    # 1.0.9: False while the pool's schedule entities are unavailable/missing or HA has not
    # fully started: the schedule is then neither validated nor rewritten/repaired
    schedule_readable: bool = True
    # 1.0.10: start of the running frost-exit wait (stored by the controller, None = no wait)
    frost_exit_since: Optional[datetime] = None
    # 1.0.10: False before HA has fully started or while the pool is not available:
    # a (restored) frost level is then never lowered. Frost entry is always possible.
    frost_exit_allowed: bool = True
    # 1.0.10: set when outdoor_temp comes from the fallback sensor (raw reading and the
    # offset already subtracted from outdoor_temp); only used for the reason text
    outdoor_raw: Optional[float] = None
    outdoor_offset: float = 0.0
    # 1.0.12: seconds left of the startup grace period while outdoor_temp comes only from
    # the fallback sensor (main sensor and weather entity not available yet after an HA
    # start). While set, the frost level is not raised; None = no wait.
    frost_entry_wait_s: Optional[int] = None
    # 1.1.0: price plan in effect (3 intervals) instead of the fixed schedule, None = fixed
    price_plan: Optional[Sequence[Interval]] = None
    price_note: str = ""  # names the price plan or the fallback in the reason


@dataclass
class Decision:
    status: str
    reason: str
    mode: Optional[str] = None  # desired pump mode, None = don't touch
    switch: Optional[bool] = None  # desired pump switch, None = don't touch
    speed: Optional[str] = None  # desired manual speed, None = don't touch
    schedule: Optional[List[Interval]] = None  # 3 intervals to write in pool slot order (fillers), None = don't touch
    schedule_speed: Optional[str] = None
    schedule_reason: str = ""
    schedule_by_threshold: bool = False
    schedule_by_structure: bool = False  # rewrite because the plan's structure changed (once per day, 1.0.6)
    schedule_repair: bool = False  # rewrite because the pool's schedule is invalid
    heat_target: Optional[float] = None
    frost_level: str = FROST_NONE
    heat_active: bool = False
    heat_changed_at: Optional[datetime] = None
    target_runtime: int = 0
    planned_schedule: List[Interval] = field(default_factory=list)
    max_runtime_reached: bool = False
    frost_overrides_hold: bool = False
    schedule_problems: List[str] = field(default_factory=list)
    planned_speed: Optional[str] = None  # speed of the season's planned schedule
    schedule_matches: bool = False  # planned == active, slot by slot (1.0.6)
    pool_slots: List[Interval] = field(default_factory=list)  # season plan in pool slot order with fillers (1.0.7)
    frost_exit_since: Optional[datetime] = None  # running frost-exit wait, to be stored (1.0.10)
    frost_exit_wait_min: Optional[int] = None  # minutes until the frost level is lowered (1.0.10)
    frost_exit_blocked: bool = False  # exit condition met but startup / pool not available (1.0.10)
    frost_entry_waiting: bool = False  # startup: frost entry from the fallback sensor alone held back (1.0.12)


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------
def frost_level(outdoor: Optional[float], prev: str, cfg: LogicConfig) -> str:
    """Frost level with hysteresis. No valid outdoor source = frost (safe side)."""
    if outdoor is None:
        return FROST
    hyst = cfg.frost_hysteresis_c
    extreme = outdoor <= cfg.extreme_frost_temp_c or (
        prev == FROST_EXTREME and outdoor < cfg.extreme_frost_temp_c + hyst
    )
    if extreme:
        return FROST_EXTREME
    frost = outdoor < cfg.frost_temp_c or (
        prev in (FROST, FROST_EXTREME) and outdoor < cfg.frost_temp_c + hyst
    )
    return FROST if frost else FROST_NONE


_FROST_RANK = {FROST_NONE: 0, FROST: 1, FROST_EXTREME: 2}
_FROST_BY_RANK = (FROST_NONE, FROST, FROST_EXTREME)


def apply_fallback_offset(
    value: Optional[float],
    source: Optional[str],
    main_entity: Optional[str],
    fallback_entity: Optional[str],
    offset_c: float,
) -> Tuple[Optional[float], Optional[float]]:
    """Correct the reading of the fallback outdoor sensor (it reads warmer than outside).

    Returns (value used for all decisions, raw reading or None when no offset was applied).
    The offset is subtracted only when the chosen source is the fallback sensor; never
    for the main sensor or the weather entity.
    """
    if value is None or not source or not fallback_entity:
        return value, None
    if source != fallback_entity or source == main_entity:
        return value, None
    return round(value - float(offset_c), 2), value


def frost_level_delayed(
    outdoor: Optional[float],
    prev: str,
    cfg: LogicConfig,
    now: datetime,
    exit_since: Optional[datetime] = None,
    exit_allowed: bool = True,
) -> Tuple[str, Optional[datetime], Optional[int], bool]:
    """Frost level with immediate entry and delayed exit (1.0.10).

    Returns (level, start of the running exit wait or None, minutes left of the wait or
    None, exit blocked).

    - Entry (none → frost, frost → extreme) is immediate, as before.
    - A level is lowered one step (extreme → frost, frost → none) only when its exit
      condition (outdoor ≥ threshold + hysteresis) has been met without interruption
      for `frost_exit_delay_min`. The wait restarts as soon as the condition is not met.
    - While `exit_allowed` is False (HA not fully started, pool not available) a level
      is never lowered and no wait is started; a stored wait is kept while the exit
      condition is met.
    - No valid outdoor source: at least frost, a higher previous level is kept.
    """
    if prev not in _FROST_RANK:
        prev = FROST_NONE
    raw = frost_level(outdoor, prev, cfg)
    if outdoor is None and _FROST_RANK[prev] > _FROST_RANK[raw]:
        raw = prev
    if _FROST_RANK[raw] >= _FROST_RANK[prev]:
        return raw, None, None, False  # entry or unchanged: exit condition not met → no wait
    # exit condition of the previous level is met
    if not exit_allowed:
        return prev, exit_since, None, True
    delay = max(0.0, float(cfg.frost_exit_delay_min))
    since = exit_since if exit_since is not None and exit_since <= now else now
    elapsed = (now - since).total_seconds() / 60.0
    if elapsed < delay:
        return prev, since, max(1, int(math.ceil(delay - elapsed))), False
    level = _FROST_BY_RANK[_FROST_RANK[prev] - 1]
    if _FROST_RANK[raw] < _FROST_RANK[level]:
        # next step down (extreme → frost → none) needs its own full wait
        if delay <= 0:
            return raw, None, None, False
        return level, now, max(1, int(math.ceil(delay))), False
    return level, None, None, False


def summer_target_runtime(cfg: LogicConfig, water_temp: Optional[float]) -> int:
    """Rule of thumb: one pool volume turned over per day, more when warmer.

    factor = 1 + 0.1 * (water − 20 °C), limited to 0.5…3 (1 turnover at 20 °C,
    2 at 30 °C). Without a trusted water temperature the factor is 1.
    Result limited to [min runtime, max runtime].
    """
    lo, hi = sorted((int(cfg.summer_min_runtime), int(cfg.summer_max_runtime)))
    factor = 1.0
    if water_temp is not None:
        factor = max(0.5, min(3.0, 1.0 + 0.1 * (float(water_temp) - 20.0)))
    flow = max(0.1, float(cfg.flow_medium_m3h))
    minutes = int(round(float(cfg.pool_volume_m3) / flow * 60.0 * factor))
    return max(lo, min(hi, minutes))


def _refill_windows(cfg: LogicConfig) -> List[Interval]:
    return sorted((w for w in cfg.refill_windows if length(w) > 0), key=lambda w: w[0])


def build_summer_schedule(cfg: LogicConfig, target: int, notes: Optional[List[str]] = None) -> List[Interval]:
    """Refill windows + remaining runtime directly after them in the daytime.

    The run starts at the first refill window and continues past it; if it
    reaches the second window they merge. Total (union) = max(target, windows).
    """
    windows = _refill_windows(cfg)
    if not windows:
        start = 9 * 60
        return _merge_noted([(start, (start + min(target, DAY - 1)) % DAY)], notes)
    first = windows[0]
    others = windows[1:]
    others_len = sum(length(w) for w in others)
    run = max(length(first), target - others_len)
    blocks = [(first[0], (first[0] + min(run, DAY - 1)) % DAY)] + others
    # If the first block swallowed other windows, extend so the union still equals target.
    for _ in range(3):
        missing = target - total_minutes(blocks)
        if missing <= 0:
            break
        run = min(DAY - 1, run + missing)
        blocks[0] = (first[0], (first[0] + run) % DAY)
    return _merge_noted(blocks, notes)


MIN_NIGHT_PAUSE = 120  # minutes between the two winter night blocks (user request 2026-12-10)
MIN_BLOCK = FILLER_LEN + 1  # a used block must be longer than a filler, or it reads back as "unused"


def build_winter_schedule(cfg: LogicConfig, notes: Optional[List[str]] = None) -> List[Interval]:
    """Normal winter (not frost): two night blocks with a pause + one day block (since 1.0.6).

    day = min(day block length, winter runtime); night = winter runtime − day, split
    evenly between two night blocks (the first gets the odd minute). Block 1 starts at
    the night start, block 2 after the pause (min. 120 min). Default 240 min:
    01:00–02:30, 04:30–06:00, 13:00–14:00. Refill windows are summer-only.

    No block crosses midnight. Rule: a night block that would cross midnight starts at
    00:00 instead (moved later, so the pause only gets longer); the day block is moved
    to end at 23:59. Every shift is noted. A day block shorter than 2 min is added to
    the night, and a night share shorter than 2 × 2 min is added to the day block (a
    1-minute interval would read back as "unused"). Blocks that overlap are merged
    (`merge_blocks_info`, noted).
    """
    total = max(0, min(DAY - 1, int(cfg.winter_runtime)))
    day_len = max(0, min(int(cfg.winter_day_length), total))
    if day_len < MIN_BLOCK:
        day_len = 0
    night = total - day_len
    pause = max(MIN_NIGHT_PAUSE, int(cfg.winter_night_pause))
    found: List[str] = []

    def no_crossing(start: int, size: int, what: str, to_end: bool = False) -> int:
        start %= DAY
        if size == 0 or start + size <= LAST_MINUTE:
            return start
        new = max(0, LAST_MINUTE - size) if to_end else 0
        found.append(f"{what} {fmt_time(start)[:5]} would cross midnight → starts {fmt_time(new)[:5]}")
        return new

    blocks: List[Interval] = []
    if 0 < night < 2 * MIN_BLOCK:
        # too short for two night blocks: add it to the day block, or run one short night block
        found.append("night runtime too short for two blocks")
        if day_len:
            day_len, night = day_len + night, 0
        else:
            night = max(night, MIN_BLOCK)
            s1 = no_crossing(cfg.winter_night_start, night, "night block")
            blocks.append((s1, min(LAST_MINUTE, s1 + night)))
            night = 0
    if night:
        b1, b2 = night - night // 2, night // 2
        s1 = no_crossing(cfg.winter_night_start, b1, "night block 1")
        s2 = no_crossing(s1 + b1 + pause, b2, "night block 2")
        blocks += [(s1, min(LAST_MINUTE, s1 + b1)), (s2, min(LAST_MINUTE, s2 + b2))]
    if day_len:
        sd = no_crossing(cfg.winter_day_start, day_len, "day block", to_end=True)
        blocks.append((sd, min(LAST_MINUTE, sd + day_len)))
    used = [b for b in blocks if length(b)]
    if any(any(a < d and c < b for a, b in _segments(used[i]) for c, d in _segments(used[j]))
           for i in range(len(used)) for j in range(i + 1, len(used))):
        found.append("winter blocks overlap → merged")
    if notes is not None:
        notes.extend(found)
    return _merge_noted(used, notes)


def _merge_noted(blocks: Sequence[Interval], notes: Optional[List[str]]) -> List[Interval]:
    merged, found = merge_blocks_info(blocks)
    if notes is not None:
        notes.extend(found)
    return merged


def schedule_rewrite_reason(
    inputs: LogicInputs, cfg: LogicConfig, desired: List[Interval], speed: str
) -> Tuple[str, bool, List[str], bool]:
    """Return (reason, by_threshold, problems, by_structure). Empty reason = keep the active schedule.

    Order: season/state change, invalid pool schedule, wrong speed, missing refill
    window (summer only), plan structure change (once per day, since 1.0.6: number
    of used intervals or start times differ, `plan_structure`), runtime threshold
    (once per day).
    """
    if not inputs.schedule_readable:
        return "", False, [], False  # pool not loaded/available: no problems, no rewrite (1.0.9)
    active = list(inputs.active_schedule)
    problems = validate_schedule(active)
    if inputs.force_schedule:
        return "season/state change", False, problems, False
    if problems:
        return "invalid schedule on the pool: " + "; ".join(problems), False, problems, False
    for idx, iv in enumerate(active):
        if iv is not None and length(iv) and inputs.active_speeds[idx] not in (None, speed):
            return f"interval {idx + 1} speed {inputs.active_speeds[idx]} ≠ {speed}", False, problems, False
    for win in (_refill_windows(cfg) if inputs.season == "summer" else []):
        if not any(iv is not None and covers(iv, win) for iv in active):
            return (f"refill window {fmt_time(win[0])[:5]}–{fmt_time(win[1])[:5]} not in the schedule",
                    False, problems, False)
    today = inputs.now.date().isoformat()
    if inputs.price_plan is not None:
        # 1.1.0: a price plan is a new schedule every day; end times count as well
        def used(ivs: Sequence[Optional[Interval]]) -> List[Interval]:
            return sorted(tuple(iv) for iv in normalize_active(ivs) if iv is not None and length(iv))

        if used(active) != used(desired) and inputs.last_structure_rewrite_day != today:
            return "price plan differs from the pool schedule", False, problems, True
    elif plan_structure(active) != plan_structure(desired) and inputs.last_structure_rewrite_day != today:
        return "plan structure differs from the pool schedule (used intervals or start times)", False, problems, True
    diff = total_minutes(desired) - total_minutes(active)
    if abs(diff) > cfg.schedule_threshold and inputs.last_threshold_rewrite_day != today:
        return f"runtime differs by {diff:+d} min (> {cfg.schedule_threshold})", True, problems, False
    return "", False, problems, False


def next_heat_state(inputs: LogicInputs, cfg: LogicConfig, allowed: bool) -> Tuple[bool, Optional[datetime]]:
    """PV heating with a minimum on/off time against flapping."""
    want = bool(allowed and inputs.pv_active and inputs.heating_enabled)
    if want == inputs.heat_active:
        return inputs.heat_active, inputs.heat_changed_at
    if inputs.heat_changed_at is not None:
        elapsed = (inputs.now - inputs.heat_changed_at).total_seconds() / 60.0
        if elapsed < cfg.heat_min_switch_min:
            return inputs.heat_active, inputs.heat_changed_at
    return want, inputs.now


# ---------------------------------------------------------------------------
# Main decision
# ---------------------------------------------------------------------------
def decide(inputs: LogicInputs, cfg: LogicConfig) -> Decision:  # noqa: C901
    summer = inputs.season == "summer"
    level, exit_since, exit_wait, exit_blocked = frost_level_delayed(
        inputs.outdoor_temp, inputs.prev_frost_level, cfg, inputs.now,
        inputs.frost_exit_since, inputs.frost_exit_allowed,
    )
    # 1.0.12: during the startup grace period the fallback sensor alone never raises the
    # frost level (entry or extreme); an existing level stays as it is
    prev_level = inputs.prev_frost_level if inputs.prev_frost_level in _FROST_RANK else FROST_NONE
    entry_waiting = (
        inputs.frost_entry_wait_s is not None
        and inputs.outdoor_temp is not None
        and _FROST_RANK[level] > _FROST_RANK[prev_level]
    )
    held_level = level
    if entry_waiting:
        level, exit_since, exit_wait, exit_blocked = prev_level, None, None, False
    minute = inputs.now.hour * 60 + inputs.now.minute
    target = summer_target_runtime(cfg, inputs.water_temp) if summer else int(cfg.winter_runtime)
    plan_notes: List[str] = []
    if inputs.price_plan is not None:
        planned = list(inputs.price_plan)
    elif summer:
        planned = build_summer_schedule(cfg, target, plan_notes)
    else:
        planned = build_winter_schedule(cfg, plan_notes)
    if inputs.price_note:
        plan_notes.append(inputs.price_note)
    plan_txt = f" ({'; '.join(plan_notes)})" if plan_notes else ""
    schedule_problems = validate_schedule(list(inputs.active_schedule)) if inputs.schedule_readable else []
    planned_speed = "medium" if summer else "slow"
    # planned schedule in pool slot order (fillers for unused slots, fewest writes; 1.0.6 option A)
    raw = inputs.active_raw
    if raw is None:
        raw = [tuple(iv) if iv is not None else (None, None) for iv in inputs.active_schedule]
    slots = schedule_for_pool(planned, raw)
    planned_slots = [iv if iv is not None else UNUSED for iv in normalize_active(slots)]
    matches = schedule_matches(list(inputs.active_schedule), list(inputs.active_speeds), slots, planned_speed)
    temp_txt = "no valid source" if inputs.outdoor_temp is None else f"{inputs.outdoor_temp:.1f} °C"
    if inputs.outdoor_temp is not None and inputs.outdoor_raw is not None:
        temp_txt += f" (fallback sensor {inputs.outdoor_raw:.2f} °C − {inputs.outdoor_offset:g} °C offset)"

    def base(**kwargs) -> Decision:
        kwargs.setdefault("heat_changed_at", inputs.heat_changed_at if summer else None)
        return Decision(
            frost_level=level,
            frost_exit_since=exit_since,
            frost_exit_wait_min=exit_wait,
            frost_exit_blocked=exit_blocked,
            frost_entry_waiting=entry_waiting,
            target_runtime=target,
            planned_schedule=planned_slots,
            schedule_problems=schedule_problems,
            planned_speed=planned_speed,
            schedule_matches=matches,
            pool_slots=list(slots),
            **kwargs,
        )

    wait_txt = (f"startup: waiting for primary outdoor source, {inputs.frost_entry_wait_s} s "
                f"(fallback only: outdoor {temp_txt} → {held_level} held back)") if entry_waiting else ""

    # 0. Startup grace (1.0.12): no frost entry from the fallback sensor alone, no writes
    if entry_waiting and level == FROST_NONE:
        return base(status=STATUS_WAITING_UNAVAILABLE, reason=wait_txt)

    # 1. Frost protection (both seasons)
    if level != FROST_NONE:
        speed = "medium" if level == FROST_EXTREME else "slow"
        status = STATUS_FROST_EXTREME if level == FROST_EXTREME else STATUS_FROST
        exit_at = (cfg.extreme_frost_temp_c if level == FROST_EXTREME else cfg.frost_temp_c) + cfg.frost_hysteresis_c
        if inputs.outdoor_temp is None:
            why = "no valid outdoor temperature source → treated as frost"
        elif exit_blocked:
            why = (f"outdoor {temp_txt} ≥ {exit_at:g} °C, but no frost exit during startup or while the pool "
                   f"is not available → frost level kept")
        elif exit_wait is not None:
            why = f"outdoor {temp_txt} ≥ {exit_at:g} °C, frost exit in {exit_wait} min"
        elif level == FROST_EXTREME:
            why = f"outdoor {temp_txt} ≤ {cfg.extreme_frost_temp_c} °C (+{cfg.frost_hysteresis_c} hysteresis)"
        else:
            why = f"outdoor {temp_txt} < {cfg.frost_temp_c} °C (+{cfg.frost_hysteresis_c} hysteresis)"
        if entry_waiting:
            why = f"level {level} kept; {wait_txt}"
        if inputs.hold_active:
            running_by_user = (
                inputs.current_mode == "manual" and inputs.current_switch is True
            ) or (inputs.current_mode not in (None, "manual") and inputs.pump_running is True)
            if running_by_user:
                return base(status=status, reason=f"frost: {why}; manual hold respected, pump runs")
            return base(
                status=status,
                reason=f"frost: {why}; manual change would stop the pump → frost protection overrides the hold",
                mode="manual",
                switch=True,
                frost_overrides_hold=True,
            )
        return base(status=status, reason=f"frost: {why}", mode="manual", speed=speed, switch=True)

    # 2. Manual hold
    if inputs.hold_active:
        return base(status=STATUS_MANUAL_HOLD, reason="manual change at the pool → hold, no writes",
                    heat_active=inputs.heat_active if summer else False)

    unavailable_status = STATUS_WAITING_UNAVAILABLE if not inputs.pool_available else None

    # 3a. Summer
    if summer:
        max_reached = inputs.runtime_today >= cfg.summer_max_runtime
        if max_reached:
            return base(
                status=unavailable_status or STATUS_SUMMER_IDLE,
                reason=f"max runtime reached ({inputs.runtime_today:.0f} ≥ {cfg.summer_max_runtime} min) → off until midnight",
                mode="manual",
                switch=False,
                max_runtime_reached=True,
                heat_active=False,
                heat_changed_at=inputs.now if inputs.heat_active else inputs.heat_changed_at,
            )
        heat, heat_at = next_heat_state(inputs, cfg, allowed=True)
        reason, by_threshold, _, by_structure = schedule_rewrite_reason(inputs, cfg, planned, "medium")
        in_interval = any(contains(iv, minute) for iv in planned)
        if heat:
            status = STATUS_SUMMER_HEATING
        elif in_interval:
            status = STATUS_SUMMER_FILTRATION
        else:
            status = STATUS_SUMMER_IDLE
        why = (
            f"summer: target {target} min (water {inputs.water_temp if inputs.water_temp is not None else 'unknown'} °C), "
            f"runtime today {inputs.runtime_today:.0f} min, PV {'on' if inputs.pv_active else 'off'}, "
            f"heating {'on' if heat else 'off'}{plan_txt}"
        )
        d = base(
            status=unavailable_status or status,
            reason=why,
            mode="heat" if heat else "auto",
            # 1.0.7: the heating target is only written in summer while PV heating is active
            heat_target=float(cfg.heat_target_c) if heat else None,
            heat_active=heat,
        )
        d.heat_changed_at = heat_at
        if reason:
            d.schedule, d.schedule_speed = slots, "medium"
            d.schedule_reason, d.schedule_by_threshold = reason, by_threshold
            d.schedule_by_structure = by_structure
            d.schedule_repair = bool(schedule_problems)
        return d

    # 3b. Winter normal
    reason, by_threshold, _, by_structure = schedule_rewrite_reason(inputs, cfg, planned, "slow")
    d = base(
        status=unavailable_status or STATUS_WINTER_NORMAL,
        reason=f"winter: outdoor {temp_txt}, {target} min "
               + ("by price" if inputs.price_plan is not None else "in 2 night blocks + day block")
               + f" (no refill windows in winter){plan_txt}",
        mode="auto",
    )
    if reason:
        d.schedule, d.schedule_speed = slots, "slow"
        d.schedule_reason, d.schedule_by_threshold = reason, by_threshold
        d.schedule_by_structure = by_structure
        d.schedule_repair = bool(schedule_problems)
    return d
