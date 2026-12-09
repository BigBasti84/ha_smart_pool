"""Pure decision logic for Smart Pool Pump.

No Home Assistant imports: everything here is a function of its inputs, so it can
be unit tested without HA. The controller (controller.py) collects the inputs,
calls `decide()`, and writes the result to the Vistapool entities.

Priorities: frost protection > manual hold > season logic (summer/winter).
Times are minutes after midnight (0..1439). An interval is (start, end); it may
cross midnight (end < start). start == end means "unused" (0 minutes).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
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


def merge_blocks(blocks: Sequence[Interval], slots: int = 3) -> List[Interval]:
    """Merge overlapping/adjacent blocks (midnight-aware) into `slots` intervals.

    Unused slots are filled with (0, 0). If more than `slots` blocks remain after
    merging, the shortest gaps are closed until they fit (never loses runtime).
    """
    segs = sorted(s for b in blocks for s in _segments(b))
    merged: List[List[int]] = []
    for a, b in segs:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    if merged and merged[0][0] == 0 and merged[-1][1] == DAY and len(merged) > 1:
        # Join the block that ends at midnight with the one that starts at midnight.
        first = merged.pop(0)
        merged[-1][1] = first[1]  # wraps: end < start
    if len(merged) == 1 and merged[0] == [0, DAY]:
        return [(0, DAY - 1)] + [UNUSED] * (slots - 1)  # 23:59 h; full day is not representable
    while len(merged) > slots:
        # close the smallest gap between consecutive blocks
        gaps = [((merged[i + 1][0] - merged[i][1]) % DAY, i) for i in range(len(merged) - 1)]
        _, i = min(gaps)
        merged[i][1] = merged[i + 1][1]
        merged.pop(i + 1)
    result = [(a % DAY, b % DAY) for a, b in merged]
    result.sort(key=lambda iv: iv[0])
    return result + [UNUSED] * (slots - len(result))


def validate_schedule(intervals: Sequence[Optional[Interval]]) -> List[str]:
    """Return problems of a schedule read from the pool (empty list = valid)."""
    problems: List[str] = []
    used: List[Tuple[int, Interval]] = []
    for idx, iv in enumerate(intervals, start=1):
        if iv is None:
            problems.append(f"interval {idx} has an unknown/invalid time")
            continue
        if length(iv):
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
    `current` to `desired` where every intermediate schedule has no more problems
    (overlaps / unknown times) than the one before it. Intermediate values may
    collapse an interval to zero length (start = end, "unused"). Returns None if
    no such order exists (the caller then writes in plain order).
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

    # Candidate values per field: current, target, and the values of the partner
    # field (current and target) so an interval can be collapsed to zero length.
    cands: List[List[int]] = []
    for f in range(2 * n):
        partner = f + 1 if f % 2 == 0 else f - 1
        vals = [goal[f], goal[partner]]
        for v in (start_state[f], start_state[partner]):
            if v is not None:
                vals.append(v)
        cands.append(list(dict.fromkeys(vals)))

    def problems(state: Tuple[Optional[int], ...]) -> int:
        ivs: List[Optional[Interval]] = []
        for i in range(n):
            a, b = state[2 * i], state[2 * i + 1]
            ivs.append(None if a is None or b is None else (a, b))
        return len(validate_schedule(ivs))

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
                if nxt in prev or problems(nxt) > p_now:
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
    winter_night_start: int = 22 * 60
    frost_temp_c: float = 2.0
    extreme_frost_temp_c: float = -10.0
    frost_hysteresis_c: float = 1.0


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
    force_schedule: bool = False


@dataclass
class Decision:
    status: str
    reason: str
    mode: Optional[str] = None  # desired pump mode, None = don't touch
    switch: Optional[bool] = None  # desired pump switch, None = don't touch
    speed: Optional[str] = None  # desired manual speed, None = don't touch
    schedule: Optional[List[Interval]] = None  # desired 3 intervals, None = don't touch
    schedule_speed: Optional[str] = None
    schedule_reason: str = ""
    schedule_by_threshold: bool = False
    heat_target: Optional[float] = None
    frost_level: str = FROST_NONE
    heat_active: bool = False
    heat_changed_at: Optional[datetime] = None
    target_runtime: int = 0
    planned_schedule: List[Interval] = field(default_factory=list)
    max_runtime_reached: bool = False
    frost_overrides_hold: bool = False
    schedule_problems: List[str] = field(default_factory=list)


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


def build_summer_schedule(cfg: LogicConfig, target: int) -> List[Interval]:
    """Refill windows + remaining runtime directly after them in the daytime.

    The run starts at the first refill window and continues past it; if it
    reaches the second window they merge. Total (union) = max(target, windows).
    """
    windows = _refill_windows(cfg)
    if not windows:
        start = 9 * 60
        return merge_blocks([(start, (start + min(target, DAY - 1)) % DAY)])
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
    return merge_blocks(blocks)


def build_winter_schedule(cfg: LogicConfig) -> List[Interval]:
    """Night block of the winter runtime only (refill windows are summer-only)."""
    night = max(0, min(DAY - 1, int(cfg.winter_runtime)))
    blocks = [(cfg.winter_night_start, (cfg.winter_night_start + night) % DAY)] if night else []
    return merge_blocks(blocks)


def schedule_rewrite_reason(
    inputs: LogicInputs, cfg: LogicConfig, desired: List[Interval], speed: str
) -> Tuple[str, bool, List[str]]:
    """Return (reason, by_threshold, problems). Empty reason = keep the active schedule.

    The refill-window coverage check applies in summer only; in winter the
    schedule is just the night block.
    """
    active = list(inputs.active_schedule)
    problems = validate_schedule(active)
    if inputs.force_schedule:
        return "season/state change", False, problems
    if problems:
        return "invalid schedule on the pool: " + "; ".join(problems), False, problems
    for idx, iv in enumerate(active):
        if iv is not None and length(iv) and inputs.active_speeds[idx] not in (None, speed):
            return f"interval {idx + 1} speed {inputs.active_speeds[idx]} ≠ {speed}", False, problems
    for win in (_refill_windows(cfg) if inputs.season == "summer" else []):
        if not any(iv is not None and covers(iv, win) for iv in active):
            return f"refill window {fmt_time(win[0])[:5]}–{fmt_time(win[1])[:5]} not in the schedule", False, problems
    diff = total_minutes(desired) - total_minutes(active)
    if abs(diff) > cfg.schedule_threshold:
        today = inputs.now.date().isoformat()
        if inputs.last_threshold_rewrite_day != today:
            return f"runtime differs by {diff:+d} min (> {cfg.schedule_threshold})", True, problems
    return "", False, problems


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
    level = frost_level(inputs.outdoor_temp, inputs.prev_frost_level, cfg)
    minute = inputs.now.hour * 60 + inputs.now.minute
    target = summer_target_runtime(cfg, inputs.water_temp) if summer else int(cfg.winter_runtime)
    planned = build_summer_schedule(cfg, target) if summer else build_winter_schedule(cfg)
    schedule_problems = validate_schedule(list(inputs.active_schedule))
    temp_txt = "no valid source" if inputs.outdoor_temp is None else f"{inputs.outdoor_temp:.1f} °C"

    def base(**kwargs) -> Decision:
        kwargs.setdefault("heat_changed_at", inputs.heat_changed_at if summer else None)
        return Decision(
            frost_level=level,
            target_runtime=target,
            planned_schedule=planned,
            schedule_problems=schedule_problems,
            **kwargs,
        )

    # 1. Frost protection (both seasons)
    if level != FROST_NONE:
        speed = "medium" if level == FROST_EXTREME else "slow"
        status = STATUS_FROST_EXTREME if level == FROST_EXTREME else STATUS_FROST
        if inputs.outdoor_temp is None:
            why = "no valid outdoor temperature source → treated as frost"
        elif level == FROST_EXTREME:
            why = f"outdoor {temp_txt} ≤ {cfg.extreme_frost_temp_c} °C (+{cfg.frost_hysteresis_c} hysteresis)"
        else:
            why = f"outdoor {temp_txt} < {cfg.frost_temp_c} °C (+{cfg.frost_hysteresis_c} hysteresis)"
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
        reason, by_threshold, _ = schedule_rewrite_reason(inputs, cfg, planned, "medium")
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
            f"heating {'on' if heat else 'off'}"
        )
        d = base(
            status=unavailable_status or status,
            reason=why,
            mode="heat" if heat else "auto",
            heat_target=float(cfg.heat_target_c),
            heat_active=heat,
        )
        d.heat_changed_at = heat_at
        if reason:
            d.schedule, d.schedule_speed = planned, "medium"
            d.schedule_reason, d.schedule_by_threshold = reason, by_threshold
        return d

    # 3b. Winter normal
    reason, by_threshold, _ = schedule_rewrite_reason(inputs, cfg, planned, "slow")
    d = base(
        status=unavailable_status or STATUS_WINTER_NORMAL,
        reason=f"winter: outdoor {temp_txt}, {target} min at night (no refill windows in winter)",
        mode="auto",
    )
    if reason:
        d.schedule, d.schedule_speed = planned, "slow"
        d.schedule_reason, d.schedule_by_threshold = reason, by_threshold
    return d
