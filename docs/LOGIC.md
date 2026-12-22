# Smart Pool Pump 1.0 – control logic

The integration controls a **Vistapool** pool controller through its built-in HA entities.
The decision is a pure function, `logic.decide(inputs, config) → Decision`, in `custom_components/smart_pool_pump/logic.py`
(unit tests in `tests/`). `controller.py` collects the inputs, writes the result and verifies it.

Code layout since 1.0.11 (structure only, same behaviour): `SmartPoolController` in `controller.py` keeps the lifecycle
(setup/unload, triggers, store, settings) and runs the evaluation; its parts are mixins in their own modules:

| Module | Contents |
|---|---|
| `pool_state.py` | configured entities, reading states, outdoor source, active schedule, `LogicInputs` of one evaluation |
| `writer.py` | write batch (`_apply`), safe schedule write order (`_write_schedule`), single write with own-write marking (`_write`), retry backoff bookkeeping |
| `verification.py` | read-back verification (`_verify`), re-apply, revert handling, pump power check (`_check_pump`) |
| `manual.py` | manual-change detection (`_on_hw_change`), manual hold |
| `notifications.py` | decision log (`_log`), logbook, notifications (`_notify` / `_resolve`) |
| `pricing.py` | price plans (1.1.0): Tibber prices, PV forecast, plan in effect, `price_plan` attribute; the planner itself is the pure module `price_plan.py` |
| `savings.py` | measured savings of the price plan (1.2.0): `SavingsLedger` (sums, history) and the accounting per evaluation |
| `status.py` | status attributes, backwash reminder, entity update signal |
| `util.py` | shared helpers and the logger (logger name unchanged: `custom_components.smart_pool_pump.controller`) |

Controller tests: `tests/test_controller.py` on stubbed HA (`tests/ha_stubs.py`).

## Priorities

1. **Frost protection** (summer and winter)
2. **Manual hold** (a change made at the pool or in the Vistapool app)
3. **Season logic** (summer or winter, from `select.smart_pool_season_mode`)

Within summer, **max runtime** wins over everything except frost protection, including the refill windows and PV heating.

## States (`sensor.smart_pool_status`)

| State | When | What is written |
|---|---|---|
| `frost` | outdoor < frost temp (2 °C), or **no valid outdoor source** | mode `manual`, speed `slow`, switch on |
| `frost_extreme` | outdoor ≤ extreme frost temp (−10 °C) | mode `manual`, speed `medium`, switch on |
| `manual_hold` | a manual change was detected, hold not expired | nothing |
| `summer_filtration` | summer, now inside a schedule interval | mode `auto`, schedule (speed `medium`) |
| `summer_heating` | summer, PV heating active | mode `heat`, schedule, heating target |
| `summer_idle` | summer, outside the intervals, **or max runtime reached** | normally as summer_filtration; at max runtime: `manual` + switch off until midnight |
| `winter_normal` | winter, no frost | mode `auto`, schedule (speed `slow`) |
| `waiting_unavailable` | Vistapool entities unavailable (not in frost), or startup grace: frost entry from the fallback sensor alone held back (since 1.0.12) | nothing until they are back / the grace period ends |

Test mode does not change the state; it is the `test_mode` attribute of the status sensor.

**Hysteresis.** You leave frost only when outdoor ≥ frost temp + hysteresis (1 °C), and leave extreme frost only when outdoor ≥ extreme temp + hysteresis.
After frost, the season state returns: mode `auto`, and the schedule is checked (the schedule is not changed during frost).

**Delayed frost exit (since 1.0.10).** Frost entry (none → frost, frost → extreme) is immediate. A frost level is lowered
(extreme → frost, frost → none) only when its exit condition (outdoor ≥ threshold + hysteresis) has been met **without
interruption for `frost_exit_delay_minutes` (10 min)**. As soon as the value falls below the exit threshold, the wait
ends and starts again from zero the next time the condition is met. The start of the wait is stored (`frost_exit_since`
in the store), so an HA restart does not shorten it. Each step down needs its own wait (extreme → frost → none). While
waiting, the status stays `frost`/`frost_extreme`, the pump keeps running, and `reason` shows the rest
("frost exit in 7 min"). With `frost_exit_delay_minutes` = 0 the exit is immediate as before 1.0.10. With no valid
outdoor source the level is at least frost; `extreme` is kept.

**No frost exit during startup (since 1.0.10).** A (restored) frost level is never lowered before Home Assistant has
fully started (`EVENT_HOMEASSISTANT_STARTED`) or while the Vistapool control entities are not available (the condition
that gives `waiting_unavailable` outside frost). No exit wait is started in that time; a wait that was already stored is
kept (while its condition is met) and continues with the first normal evaluation. `reason` then says "no frost exit
during startup or while the pool is not available → frost level kept". Frost entry is possible at any time, except
from the fallback sensor alone during the startup grace period (below).

**No frost entry from the fallback sensor alone during startup (since 1.0.12).** After an HA start (the integration was
set up before HA was running) the main sensor and the weather entity can be unavailable for a few seconds while the
garage sensor already has a value; with the 1.5 °C offset that gave false frost entries (2026-12-13, 4.7 °C outside).
For `startup_grace_minutes` (3 min, counted from the integration setup) the frost level is therefore **not raised**
(none → frost, frost → extreme) while the outdoor value comes only from the fallback sensor:

- level none: status `waiting_unavailable`, no writes, `reason` "startup: waiting for primary outdoor source, N s
  (fallback only: outdoor 1.1 °C (…) → frost held back)".
- level frost (restored from before the restart): frost is kept as before (1.0.10 rule); a raise to extreme is held
  back and named in `reason`.
- As soon as the main sensor or the weather entity has a value, the decision uses it at once.
- If neither comes back within the grace period, the fallback sensor counts as before (frost entry at the next
  evaluation).
- No valid source at all is still frost (safe side), wait or not. An integration reload while HA is running has no
  grace period. `startup_grace_minutes` = 0 switches the wait off. Outside startup, frost entry stays immediate.

**Frost and manual hold.** If the hold is active during frost and the pump still runs (manual + switch on, or another mode with filtration running), the hold is respected.
If the manual change would stop the pump, frost protection sets `manual` + switch on. The user's speed is kept. This is logged as `frost_override`.

## Outdoor temperature source chain

`sensor.weather_station_netatmo_outdoor_temperatur` → `weather.forecast_home` (attribute `temperature`) → `sensor.thermometer_garage_temperatur`.
A source is invalid when it is unavailable/unknown or its last report is older than the max age (120 min).
The source in use and the skipped sources are the status attributes `outdoor_source` and `outdoor_skipped`.

**Offset on the fallback sensor (since 1.0.10).** The fallback sensor (garage) reads warmer than outside. When the chain
ends at `outdoor_temp_fallback_sensor_entity`, `outdoor_fallback_offset_c` (1.5 °C) is subtracted before all decisions
(3.01 °C read → 1.51 °C used). The offset is not applied to the main sensor and not to the weather entity. The status
attribute `outdoor_temp` shows the corrected value that was used; `outdoor_source` is unchanged; `reason` (and with it
the `state` log entries) names the raw value and the offset: "outdoor 1.5 °C (fallback sensor 3.01 °C − 1.5 °C offset)".
If no source is valid, the integration treats it as frost and sends a high-priority notification.

## Summer

- **Target runtime** = pool volume / flow at medium × 60 × (1 + 0.1 × (water − 20 °C)), with the factor limited to 0.5…3.
  The result is limited to min/max runtime. Without a trusted water temperature, the factor is 1.
- **Water temperature** is trusted only after the pump has been running for `pool_temp_settle_minutes`. The last trusted value is persisted, so there is no priming run after a restart.
- **Schedule (pool's own, mode `auto`)**: the run starts at refill window 1 and continues past it. If it reaches refill window 2, the two merge. Refill window 2 is always included.
  The total (union) is the target runtime. A block that would cross midnight is split at midnight (see "Pool interval rules").
  Unused intervals are written as 1-minute fillers. All interval speeds are `medium`.
- **PV heating**: when the solar excess entity is on (and `select.smart_pool_summer_heating` = on), the mode is `heat`; otherwise `auto`.
  A minimum on/off time (15 min) prevents flapping. Heating runtime counts as filtration runtime.
- **Heating target (1.0.7):** `number.pool_heizung_mindesttemperatur` is written **only in summer while PV heating is
  active** (mode `heat`), never in winter and never in `auto`, and only when it differs. Live 2026-12-10: every write of
  32 °C showed 32 in HA and the pool reported 34 again exactly 30 s later (5 times, 11:33–11:37). The entity range is
  5–40 °C with step 1, so 32 is a valid value for HA; the pool controller itself refuses it (most likely its own
  heating minimum or no heating module configured – not visible through the Vistapool entities). A refused value is
  retried like every other write (see "Retry after a failed write") and after the last attempt of the day not written
  again until tomorrow (one notification).
- **Max runtime** reached (runtime today ≥ max): `manual` + switch off for the rest of the day. At midnight the runtime resets and the mode returns to `auto`.

## Winter

- Since v1.0.6 (user request 2026-12-10): **two night blocks with a pause plus one short day block**. Mode `auto`,
  interval speeds `slow`. Default with 240 min: **01:00–02:30, 04:30–06:00, 13:00–14:00**.
  - day block = min(`winter_day_length_minutes`, winter runtime), starting at `winter_day_start` (13:00, 60 min);
  - night runtime = winter runtime − day block, split evenly between the two night blocks (block 1 gets the odd minute);
  - night block 1 starts at `winter_night_start` (01:00), night block 2 starts `winter_night_pause_minutes`
    (120, minimum 120) after the end of block 1.
  - **No block crosses midnight.** A night block that would cross midnight starts at 00:00 instead (moved later, so
    the pause only gets longer); a day block that would cross midnight is moved to end at 23:59. Each shift is named
    in the status `reason`.
  - A day block shorter than 2 min is added to the night; a night share shorter than 2 × 2 min is added to the day block
    (a 1-minute interval reads back as "unused"). Blocks that overlap (unusual options) are merged and noted.
  - Examples: 180 min → 01:00–02:00, 04:00–05:00, 13:00–14:00; 300 min → 01:00–03:00, 05:00–07:00, 13:00–14:00.
- Until v1.0.5 the winter schedule was one night block from 22:00 (22:00–23:59 + 00:00–02:00). The config entry
  migration to minor version 4 (1.0.6) changes a stored night start of 22:00 (the old default) to 01:00; any other
  value is kept.
- **No refill windows in winter** (since v1.0.4): the refill windows are only needed in summer.
- Frost protection is unchanged (see above).

## Price-optimised schedule (1.1.0)

With `switch.smart_pool_price_optimization` on (default, stored), the daily schedule of both seasons is planned by price
instead of the fixed block times. Runtime, interval speeds, frost protection, manual hold, PV heating and max runtime
are unchanged. With the switch off the fixed schedules above apply.

- **When:** the plan of day D is computed once, as soon as `tibber.get_prices` has D's 15-min prices (tried every 10 min
  from 12:00 of D−1, usually successful about 13:00). It takes effect at **00:05 of D** and is written then, as the day's
  one structure rewrite. Until 00:05 the plan of the day before stays. Plans are stored and survive a restart.
- **No prices:** tried again until 00:25 of D; then the fixed schedule is used for the whole day (log entry
  `price_plan_fallback`, named in `reason`). A day whose plan was not made in advance (day of installation, season change)
  also uses the fixed schedule. The plan of the next day is recomputed when the season or a related option changes.
- **PV:** energy platform of all Forecast.Solar entries. A value is the energy of the period that ends at its timestamp.
  Slots with ≥ `pv_free_power_w` forecast power count as 0 ct/kWh. Without a forecast, prices alone are used.
- **Shape:** 2–3 blocks (one only when two are impossible, for example when the whole day window is needed), each ≥
  `price_min_block_minutes`, gaps ≤ `price_max_gap_hours`, cheapest 15-min slots within these rules (exact optimum by
  dynamic programming). Minutes the 15-min grid adds are cut at the most expensive block edges.
- **Winter:** 00:30–23:59. The gap rule also holds around midnight: the first block starts at most the max. gap after the
  last block of the day before, and the last block ends late enough (14:30 with 10 h) that the next day can keep the rule with a
  block at 00:30. Coming from the fixed schedule (last block ends 14:00) the first plan starts at 00:30 (gap 10.5 h once).
  A block up to midnight ends at 23:59 (1 min less).
- **Summer:** all blocks lie inside `summer_window_start`–`summer_window_end`. The refill windows are always included; one that is not
  extended keeps its own length. If the target runtime does not fit the window, the window is filled and `reason` names the missing minutes.
- **Rewrite rule:** with a price plan, different end times also count as a structure change (still at most one successful
  structure rewrite per day).
- The computation runs in its own background task (20 s timeout per request), so a slow service never delays frost protection.
- Status attribute `price_plan`: `day`, `source` (`tibber`, `tibber+pv`, `fallback`), `avg_price_ct`, `fixed_avg_price_ct` (the fixed
  schedule at the same prices; PV slots count as 0 in both), `saving_ct_estimate` (ct for the day, with the last measured running pump power, or
  `pump_min_power_w` when none was measured since the start), `pv_slots` (15-min PV slots the plan uses), `blocks`. It shows the next day's
  plan once computed, otherwise today's; null with the switch off.
- Log actions: `price_plan` (computed), `price_plan_written`, `price_plan_fallback`, `price_optimization` (switch).

## Measured savings (1.2.0)

`sensor.smart_pool_price_savings_today` / `_month` / `_total` (EUR) compare what the pump really used with the fixed schedule.
Reporting only: nothing here influences a decision or a write. `saving_ct_estimate` above stays a forecast and is never added up.

- **Interval:** every evaluation counts the time since the last one, with the pump state and power
  (`pump_power_sensor`) read then, split at every full minute (block edges, 15-min slots, midnight). A pump stop is counted to the second.
- **Inside a block of the day's plan:** kWh × (`fixed_avg_price_ct` − effective price of the slot).
- **Unplanned run in `auto` outside the blocks:** kWh × effective slot price is subtracted. This includes the seconds the
  pool starts or stops off its schedule.
- **Not counted:** frost level active, manual hold, PV heating, a pump mode other than `auto` (or unknown), price optimization off, test mode
  (the pool does not follow the plan), no plan for the day (fallback), a plan stored before 1.2.0 (no slot prices), the running sensor not `on`,
  pump power unavailable. The gap of a restart, or of evaluations that were suspended for more than 2 intervals + 3 min, is not estimated.
- **Prices:** the effective slot prices are stored with the plan (`slot_prices_ct`). PV slots count as **0 ct**, so the
  feed-in payment lost by using that PV power is not included: with much PV in the plan the real saving is a little lower.
- **Totals:** stored under `price_savings`. No backfill; `since` is the first day whose plan has slot prices. Today resets at
  local midnight, the month on the 1st (`last_reset` is set, so long-term statistics do not see a loss). `history` keeps the counted days of the last 30 days.

## Pool interval rules (1.0.5)

Live result of the first v1.0.4 write (2026-12-10 00:00): the Vistapool controller

- does **not accept intervals that cross midnight**: after writing 22:00–02:00 the end time read `unknown`;
- does **not accept zero-length intervals** (start = end, the old "unused" 00:00–00:00): reverted after about 30–35 s.

The Vistapool integration (HA core, `aioaquarite`) has no enable/disable flag per interval: an interval is only
`filtration.intervalN.from/to` in seconds after midnight. So:

1. **No interval crosses midnight.** A planned block crossing midnight is split into …–23:59 and 00:00–… (the latest
   end the time entity can write is 23:59; 24:00 does not exist). If a season's plan then needs more than 3 intervals,
   the smallest gap between two blocks is closed (runtime is never lost); the split and every closed gap are named in
   the status `reason`.
2. **Unused interval = 1-minute filler** at slot speed (summer `medium`, winter `slow`), placed directly after the end of
   a used interval (else directly before a start), never crossing midnight and never overlapping. It adds no extra
   pump start, only 1 minute of runtime. Without any used interval the fillers are 00:00–00:01, 00:01–00:02, …
3. **Reading the pool:** an interval of exactly 1 minute or of zero length counts as **unused** (runtime, overlap check,
   status attributes `active_schedule`/`planned_schedule` show `unused`). An interval crossing midnight is reported
   as a schedule problem ("interval N crosses midnight").
   **Since 1.0.7** a 1-minute interval that lies **inside** (overlaps) a used interval is not unused: it is kept as it
   is, reported as an overlap in `schedule_problems`, `schedule_matches` is false and the schedule is rewritten (repair).
   Live 2026-12-10 11:40: 3 = 02:00–02:01 inside 2 = 01:00–02:30. A filler directly after a used interval only touches
   it and stays "unused".
4. **Slot order:** the intervals are assigned to the slots so that the fewest times change and a safe write order exists.
   The order is **not** always "earliest → interval 1": the pool rejects every intermediate state with an overlap, an
   interval crossing midnight or a zero-length interval, so with single-field writes the order of the intervals along
   the day can never change (e.g. pool 1 = 22:00–23:59, 2 = 00:00–02:00, 3 = 02:00–02:01 → the 1.0.6 winter plan is
   written as 1 = 13:00–14:00, 2 = 01:00–02:30, 3 = 04:30–06:00). User decision 2026-12-10 ("option A").
5. **Same numbering (1.0.6):** the status attribute `planned_schedule` is reported in the slot order that is (or would be)
   written, so `planned_schedule[i]` and `active_schedule[i]` both belong to pool interval i+1. `schedule_matches`
   (bool) is true when they are equal slot by slot: same times and, for used slots, the season's speed (summer
   `medium`, winter `slow`); an unused/filler slot matches an unused planned slot whatever its speed.

## When the schedule is rewritten

Only when one of these is true (otherwise the pool schedule is left alone):

1. The season was changed with the select (a state change: always, immediately).
2. The schedule on the pool is invalid: overlapping intervals, an unknown time or an interval crossing midnight. This also covers intervals set by hand.
   The problems are logged and shown as the status attribute `schedule_problems`. The schedule is rewritten only while the integration is in control, not during a manual hold.
   A repair write is logged as `schedule_repair`. An `unknown` interval time is overwritten (it is not treated as
   unavailable). Since 1.0.7 a failed repair is retried by the backoff (see below), no longer once per day.
3. A used interval has the wrong speed for the season (for example the winter schedule is still active in summer).
4. Summer only: a refill window is not covered by the schedule (for example after the windows were changed in the options).
5. **Structure change (1.0.6):** the plan's structure differs from the pool schedule – a different number of used
   intervals or different start times (`logic.plan_structure`; the slot order and the end times do not count). At most
   one **successful** structure rewrite per day (`last_structure_rewrite_day`, set when the rewrite is verified since
   1.0.7; a failed one is retried by the backoff).
   Example: the 1.0.5 winter schedule 22:00–23:59 + 00:00–02:00 has the same runtime as the 1.0.6 plan but another structure.
6. The total runtime differs by more than the threshold (60 min). At most one successful threshold rewrite per day
   (marker set on verification since 1.0.7).

A rewrite writes only the values that differ, as one batch, and then verifies it (see below).

**Write order (1.0.3).** The Vistapool controller checks every single time write against the schedule it has at
that moment and rejects a write that would make intervals overlap; a rejected write shows the new value in HA for
about 30 s and then the old value comes back. So the times are not written slot by slot: `logic.plan_schedule_writes`
finds the shortest order of single writes in which no intermediate schedule gets a problem it did not have before:
no new overlap, no interval crossing midnight and (since 1.0.5) no zero-length interval on the way.
The speeds are written after the times, with a 2 s pause between schedule writes.
If verification of a schedule fails (after one re-apply), the schedule is retried with the backoff (1.0.7; until 1.0.6
it was suspended for the rest of the day).

## Writes, unavailability and verification

- Only values that differ from the current state are written. Nothing is written before HA has fully started, and nothing in test mode.
- Each write batch is verified. While the written entities are `unavailable`, the integration waits and records no errors.
- **Late decision (1.0.7).** The state right after a write is optimistic (not yet confirmed by the cloud), and the cloud
  can report a **stale snapshot** (the old value) about 30–35 s after a write before the real value arrives about 70 s+
  after it (live 2026-12-10 11:36: `2_ende` showed 02:00 again at 11:37:11, the pool had 02:30). So a batch is decided
  only when `verify_settle_seconds` (**180 s**, was 90) have passed since the write **and** none of its values changed
  during the last `verify_settle_seconds`:
  - **verified:** all values match and are stable. After that the batch is watched for a late revert for 2 × settle.
  - **revert:** a value that showed the written value went back and **stayed** back for the settle time → `verify_failed`
    entry ("pool reverted the write"), the batch is written **once** more (schedule in safe order), then verified
    again. An early "back to the old value" followed by the written value is no revert, and nothing is re-applied
    while the first write may still be in flight. A second revert = failed attempt → retry (below).
  - A value that never showed the written value and is still different (and stable) after `reapply_after_seconds`
    (120 s) and the settle time is written **once** more. Still wrong after `verify_timeout_minutes` (15 min) = failed.
  - Every state report of a verified entity is in the detailed log (`report`, seconds since the write).
- **Lost schedule → complete repair (1.1.1).** Live 2026-12-22 00:05: after a safe-order write of intervals 1 and 2,
  the pool reset interval 3 (not written) to 00:00:01-00:00:01 and 1/2 to 00:00:00-00:00:00 / 00:00:00-18:12:16 – values
  the integration never wrote. The re-apply wrote only `1_ende`/`1_start` in plain order, 2 and 3 stayed wrong and the
  pump ran ~34 min outside the plan until the retry at 00:42. The cause on the pool/cloud side is unknown; since 1.1.1:
  - Every schedule batch remembers the times it did **not** write (`PendingVerify.others`). If one of them changes
    during the verification, the decision log gets **`schedule_lost`** once per batch, with the reported values of all
    6 times including seconds (`1: 00:00:00-00:00:00, 2: 00:00:00-18:12:16, 3: 00:00:01-00:00:01`).
  - When a **revert** is decided (after the settle time, as before – a stale snapshot that corrects itself within the
    settle time writes nothing) and an interval outside the batch changed, or the pool's schedule is invalid, the
    **complete planned schedule** is re-applied instead of the batch: the times that differ from the plan (slot
    assignment computed fresh from the current pool values, safe write order), then the speeds that differ. The batch
    then verifies **all 6 times**. Not in frost, manual hold or while a schedule entity is unavailable (then as before).
  - **No plain order for a part (1.1.1):** a partial schedule re-apply for which `plan_schedule_writes` finds no order,
    or which would leave an invalid schedule, is replaced by the complete planned schedule (`schedule_order` entry
    "complete schedule"); extra times written that way join the batch's verification. The plain order is only the last
    resort for the complete schedule.
- **Re-apply only what is still wanted (1.0.7):** a re-apply writes only values the current decision still wants (season
  plan, mode, switch, speed, heating target). A user season change drops the pending verifications of the old season
  (`verify_dropped`). Live 2026-12-10: the summer heating target was re-applied after the switch to winter.
- An entity in an unverified batch is not written again (no write storms).
- Every batch result is a `verified`, `reverted` or `failed` event. `sensor.smart_pool_unavailability` shows the last, average and max unavailable time and time to verification over 30 days.

## Retry after a failed write (1.0.7)

User request 2026-12-10: failed writes are retried after some time instead of waiting until the next day.

- Per **write kind**: `schedule` (interval times and speeds), `mode`, `switch`, `speed`, `heat_target`.
- A **failed attempt** = a verification that failed including its one re-apply (second revert, or still wrong after the
  timeout), or a write error.
- After a failed attempt the same kind is written again (if the decision still wants it) after `retry_delay_minutes`
  (**30 min**), then after **60 min**, then after **120 min** (doubling); at most `retry_max_attempts` (**4**) attempts
  per day. After the last one: `retry_exhausted` entry, **one notification**, no further write of that kind until the
  next day.
- **Faster first retry while the pool schedule is invalid (1.1.1):** if a failed `schedule` attempt leaves an
  invalid schedule on the pool (`schedule_problems` not empty, e.g. overlapping intervals), the first retry comes after
  `retry_delay_invalid_minutes` (**5 min**) instead of 30 min (the `retry_scheduled` reason names the problems). Later
  retries are unchanged (60, 120 min); `retry_max_attempts` is unchanged. A failed write that leaves a valid schedule
  keeps the 30 min.
- The counter is reset by a **success** (verified write of that kind), a **new day**, or a **state change** (season
  changed with the select, frost entry or frost exit) – `retry_reset` entry.
- Decision log: `retry_scheduled` (attempt n failed, next attempt at …), `retry_wait` (a write is held back, once per
  wait), `retry_exhausted`, `retry_reset`. Status attribute `retry`: per kind `failures`, `next_attempt`, `gave_up_today`.
- **Frost protection is never delayed:** in frost, `mode`, `switch` and `speed` are not subject to the backoff (written on
  every check when different, failures notified as before), and the pump running check stays as it is.
- **Leaving frost** (mode back to `auto`) is a normal `mode` write with this retry: if the first write fails, it is
  tried again after 30, 60 and 120 min, so the pump does not stay in `manual` + on for the rest of the day. If all
  attempts fail the pump stays in `manual` + on (safe side) and there is one notification.

## Reaction times (frost)

- **Evaluation:** every `update_interval_minutes` (1 min) and 2–5 s after a state change of the pump entities, the
  schedule, the PV and power sensors. The outdoor temperature sensors are read at every evaluation, so a new outdoor
  value takes effect within **1 minute** of the sensor's own update (Netatmo reports about every 10 min; a source older
  than 120 min is skipped, and with no valid source the integration treats it as frost).
- **Frost entry** (outdoor < 2 °C; extreme ≤ −10 °C; from the fallback sensor alone not within
  `startup_grace_minutes` = 3 min after an HA start, see above): at the same evaluation mode `manual`, speed `slow` (extreme:
  `medium`), switch on – no backoff. Pump running check: the pump must draw ≥ 150 W within 60 s; otherwise the state is
  re-applied once, then a high-priority notification and a re-apply on every check (every minute).
- **Frost exit** (outdoor ≥ frost temp + hysteresis = 3 °C; extreme exit at ≥ −9 °C, met without interruption for
  `frost_exit_delay_minutes` = 10 min, not during HA startup or while the pool is unavailable – see "Delayed frost
  exit"): mode `auto` (speed and switch are
  not touched, the pool runs its schedule); the schedule is checked and rewritten only if needed. The mode write is
  verified after the settle time (≥ 180 s) and retried after 30/60/120 min if it fails (see above).

## Manual changes → hold

A state change of the pump mode, the manual speed, or the switch counts as **manual** unless one of these applies:

- It comes from or goes to `unavailable`/`unknown`.
- Its context (or parent context) is one of our writes.
- The new value equals a value we wrote to that entity within the verify window (Vistapool is cloud-polled, so our own writes come back with a fresh context).
- It is the switch and the mode is not `manual` (in auto/heat the pool switches filtration itself), or a mode write of ours is still being verified or is part of the write batch running right now.
- The entity is written in the batch that is running right now (since 1.0.8: entities of a batch count as in flight from the start of the batch, not only once its verification starts).

Since 1.0.8 a write is registered as ours (context and entity/value) **before** the service call, because the Vistapool entity sets its optimistic state during the call. If the service call fails, that record is removed again, so a failed write does not hide a later real manual change to the same value.
- It goes back to the value the entity had before a write of ours that is being verified (a revert, see above).

A manual change starts a hold for `manual_hold_minutes` (120 min). Another manual change extends it.
`button.smart_pool_cancel_manual_hold` ends it. After the hold, automatic control resumes.

## Pump running check

In frost, and for 5 minutes after the integration switched the pump on, `sensor.pool_pumpe_leistung` must reach `pump_min_power_w` (150 W) within `pump_verify_seconds` (60 s).
If it does not, the pump state is re-applied once and checked again. If it still fails, a high-priority notification is sent and the state is re-applied on every check.
In test mode there is only a normal notification and no write. Shown as `binary_sensor.smart_pool_pump_verified_running`.

## Decision log

`sensor.smart_pool_decision_log`, attribute `entries` (the last 50, not recorded). Fields: `at`, `action`, `entity`, `value`, `current`, `reason`, `verified`.
The same entries go to the HA logbook on `sensor.smart_pool_status`.
Since 1.0.9 the last 50 entries are stored with the runtime data and restored at startup (same format, newest
first), so the log is still there after an HA restart.

- Always logged: state changes, season/test-mode changes, manual change/hold end, frost override, schedule problems, notifications, verification results, re-applies and write failures, `schedule_lost` (1.1.1).
- Test mode: `would_set` for every value that would be written, with the reason. An unchanged `would_set` is repeated at most once per hour.
- Detailed log on (test mode off): additionally every `set` (also intermediate schedule values), the planned
  `schedule_order`, and every state `report` of an entity being verified (with the seconds since the write), so the raw
  write/report sequence is visible.

## Runtime and backwash

- The runtime today is counted from `binary_sensor.pool_filtration` (on = running). It resets at local midnight and is persisted.

## Evaluation triggers and stored data (1.0.9)

- An evaluation runs every `update_interval_minutes` (1 min), at midnight, and 5 s after a state change of: the pump
  running sensor, the pump mode/switch/speed entities, the solar excess sensor, the heating target number and the
  schedule entities (times and speeds).
- The pump power sensor is **not** a trigger for every new value (about every 33 s while the pump runs). It triggers an
  evaluation only when the value crosses `pump_min_power_w` (pump starts or stops drawing power, or the sensor becomes
  unavailable while running), so `binary_sensor.smart_pool_pump_verified_running` and the pump running check react as
  fast as before. The value itself is read in every evaluation.
- The store is written only when something changed (delayed 5 s, coalesced): settings, hold, frost level, start of the frost-exit wait, retry state,
  unavailability statistics, a new day, a new decision log entry. The runtime today, the trusted water temperature and the savings
  alone are written at most every 5 minutes, and additionally at pump stop, at the midnight reset, on unload and when HA
  stops. A normal HA stop/restart loses no data; a crash loses at most 5 minutes of runtime.
- While the pool's schedule entities are missing/`unavailable`, or before HA has fully started, the pool schedule is not
  validated: no `schedule_problem` entry, `schedule_problems` stays empty and no rewrite/repair is planned (the status
  `waiting_unavailable` covers "pool not available"). An `unknown` or overlapping time read from available entities is
  reported and repaired as before.
- Backwash reminder: interval summer 10 d / winter 21 d. It is reset only by `button.smart_pool_backwash_done`. With no stored date, the state is `unknown` (no date is stored silently).

## Config options (options flow) and defaults

| Key | Default | Meaning |
|---|---|---|
| `pump_mode_select_entity` | `select.pool_pumpenmodus` | pump mode |
| `pump_switch_entity` | `switch.pool_filtration_2` | pump on/off (manual mode only) |
| `pump_speed_select_entity` | `select.pool_pumpendrehzahl` | manual speed |
| `interval{1,2,3}_start_entity` / `_end_entity` | `time.pool_filtrationsintervall_{n}_start` / `_ende` | schedule |
| `interval{1,2,3}_speed_entity` | `select.pool_filtrationstimergeschwindigkeit_{n}` | interval speeds |
| `heat_target_number_entity` | `number.pool_heizung_mindesttemperatur` | heating minimum temperature |
| `pump_running_sensor_entity` | `binary_sensor.pool_filtration` | runtime counting |
| `pool_temp_sensor_entity` | `sensor.pool_temperatur` | water temperature |
| `pump_power_sensor_entity` | `sensor.pool_pumpe_leistung` | pump running check |
| `outdoor_temp_sensor_entity` | `sensor.weather_station_netatmo_outdoor_temperatur` | source 1 |
| `outdoor_weather_entity` | `weather.forecast_home` | fallback 1 (attribute `temperature`) |
| `outdoor_temp_fallback_sensor_entity` | `sensor.thermometer_garage_temperatur` | fallback 2 |
| `outdoor_fallback_offset_c` | 1.5 | subtracted from fallback 2 before all frost decisions (since 1.0.10) |
| `outdoor_max_age_minutes` | 120 | source invalid when older |
| `solar_excess_sensor_entity` | `binary_sensor.pv_excess_control_pool_heating_active` | PV heating allowed |
| `notify_service` | empty | e.g. `notify.mobile_app_x`; persistent notifications always |
| `pool_volume_m3` | 45 | |
| `flow_medium_m3h` | 6.0 | flow at speed medium |
| `summer_min_runtime_minutes` / `summer_max_runtime_minutes` | 120 / 720 | |
| `refill_1_start`–`refill_2_end` | 09:00–09:30, 18:00–18:30 | refill windows (summer only since v1.0.4) |
| `schedule_change_threshold_minutes` | 60 | |
| `heat_target_temp_c` | 31 | written to the heating number (step 1 °C) |
| `heat_min_switch_minutes` | 15 | |
| `pool_temp_settle_minutes` | 5 | |
| `winter_runtime_minutes` | 240 | |
| `winter_night_start` | 01:00 | start of night block 1 (22:00 until 1.0.5, migrated) |
| `winter_night_pause_minutes` | 120 | pause between the night blocks, minimum 120 |
| `winter_day_start` | 13:00 | start of the day block |
| `winter_day_length_minutes` | 60 | day block length, 0 = no day block |
| `frost_temp_c` / `extreme_frost_temp_c` / `frost_hysteresis_c` | 2.0 / −10.0 / 1.0 | |
| `frost_exit_delay_minutes` | 10 | exit condition must hold this long before a frost level is lowered, 0 = at once (since 1.0.10) |
| `startup_grace_minutes` | 3 | after an HA start, no frost entry from the fallback sensor alone for this long while the main sensor and weather entity give no value, 0 = no wait (since 1.0.12) |
| `pump_min_power_w` / `pump_verify_seconds` | 150 / 60 | |
| `summer_window_start` / `summer_window_end` | 08:00 / 20:00 | day window of price plans in summer (since 1.1.0) |
| `price_min_block_minutes` | 45 | min. length of a price-planned block (since 1.1.0) |
| `price_max_gap_hours` | 10 | max. gap between price-planned blocks (since 1.1.0) |
| `pv_free_power_w` | 1000 | forecast PV power from which a 15-min slot counts as 0 ct/kWh (since 1.1.0) |
| `manual_hold_minutes` | 120 | |
| `verify_timeout_minutes` | 15 | unavailability grace and verify time |
| `reapply_after_seconds` | 120 | |
| `verify_settle_seconds` | 180 | a write is decided (verified/reverted) only after this time and when its values were stable for this time (90 until 1.0.6) |
| `retry_delay_minutes` | 30 | first retry after a failed write; then 2×, 4× (30, 60, 120 min) |
| `retry_delay_invalid_minutes` | 5 | first retry of a failed `schedule` write while the pool's schedule is invalid (1.1.1) |
| `retry_max_attempts` | 4 | attempts per write kind per day |
| `update_interval_minutes` | 1 | periodic evaluation (state changes also trigger one, see "Evaluation triggers") |
| `backwash_interval_summer_days` / `_winter_days` | 10 / 21 | |

Runtime settings (stored, not options): season, summer heating on/off, **test mode (default ON)**, detailed log (default off), price optimization (default on, since 1.1.0).

## Config entry migration (v1 → v2)

`async_migrate_entry` → `migration.migrate_v1_data` (unit test `tests/test_migration.py`, with the shape of the live 0.5.2 entry):

- **Kept:** pump switch, mode select, running sensor, outdoor sensor, outdoor fallback sensor (becomes fallback 2), pool temp sensor, solar excess sensor, notify service, pool volume, summer min/max runtime, winter runtime, frost/extreme frost temperature, backwash intervals, slot time/speed entities (→ interval entities).
- **Converted:** flow at medium = v1 `summer_pump_flow_m3h` × `pump_flow_factor_medium` (12 × 50 % = 6 m³/h); heating target = v1 `summer_heat_target_temp_c` rounded to whole °C (31.5 → 32).
- **Not migrated (new defaults):** `pump_speed_select_entity` (v1 pointed at `select.pool_filtrationstimergeschwindigkeit_1`; now the manual speed select), the refill windows (spec defaults 09:00 and 18:00 instead of the v1 "mandatory windows"), the update interval (1 min), the new options.
- **Dropped:** `backwash_sensor_entity`, `summer_day_start/end_hour`, `volume_hysteresis_m3`, cover/bather factors, flow factors, `winter_filtration_speed_level`, `summer_heat_hysteresis_c`, the mode/speed option strings, `test_mode` (now a switch, ON after the migration).
- **Stored data:** the old store `smart_pool_pump_<entry>_runtime` is read once: `last_backwash_date`, and the runtime if it is from today.
- **Entity registry:** at setup, every registry entry of this config entry that 1.0 does not create is removed (see the CHANGELOG Dashboard notes).

## Entity IDs and migration 2.1 → 2.2 (1.0.1)

- Every entity sets its documented entity ID (`const.ENTITY_IDS`, keyed by unique_id), so new installs do not depend on the device name. Existing registry entries keep their entity ID.
- Config entry minor version 2 (`async_migrate_entry` → `migration.entity_id_renames`, unit test `tests/test_entity_ids.py`): runs once and renames the 9 entities new in 1.0.0 from their device-name-prefixed IDs (e.g. `sensor.pool_smart_pool_status`) to the documented IDs. unique_ids stay; a rename is skipped (warning in the log) when the target ID is in use. Test mode and the other settings live in the integration's store (keyed by the config entry), so they are not affected.

## Interval mapping fix, migration 2.2 → 2.3 (1.0.2)

- The 0.5.x entry had interval 3 configured as start = `time.pool_filtrationsintervall_3_ende`, end = `time.pool_filtrationsintervall_3_start`. The v1 → v2 migration kept that, so the active schedule showed interval 3 as `11:00-06:00` instead of `06:00-11:00`, the validation reported false overlaps, and a schedule rewrite would have written start and end swapped.
- Config entry minor version 3 (`async_migrate_entry` → `migration.fix_swapped_intervals`, unit tests in `tests/test_migration.py`): runs once on entry data and options and swaps an interval's start/end entities only when the start entity ID ends in `_ende`/`_end` and the end entity ID ends in `_start`. Every swap is logged as a warning. `migrate_v1_data` applies the same fix.
- Intervals that only touch (one ends at 06:00, the next starts at 06:00) do not overlap (`[start, end)` segments; tests in `tests/test_logic.py`).

## Verify settle time, migration 2.4 → 2.5 (1.0.7)

Config entry minor version 5 (`async_migrate_entry` → `migration.migrate_verify_settle`, unit test in
`tests/test_migration.py`): a stored `verify_settle_seconds` of 90 (the old default) becomes 180; any other value is kept.
The old store fields `schedule_failed_day` / `schedule_repair_day` (day-long suspension) are no longer used; the retry
state is stored as `retry_backoff`.
