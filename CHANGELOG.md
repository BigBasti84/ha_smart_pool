# Changelog

All notable changes to this project will be documented in this file.

## [1.2.0] - 2026-12-22 – Measured savings of the price-optimised plan

### Added
- Three sensors with the measured savings of the price plan against the fixed schedule (EUR, device class `monetary`, state class `total`, can be negative): today, this month and in total. They are calculated from the measured pump power, minute by minute:
  - Run inside a block of the day's price plan: energy × (average price of the fixed schedule − effective price of the current 15-min slot).
  - Run in `auto` outside the blocks (unplanned): energy × effective slot price is subtracted.
  - Not counted: frost, manual hold, PV heating, any pump mode other than `auto`, price optimization off, test mode, a day on the fixed schedule (fallback), pump running state or power unavailable. The gap of a restart is not estimated.
- The effective slot prices of a day are stored with its plan. Plans stored by 1.1.x have none and are not counted, so counting starts with the first plan computed by this version.
- The totals are stored and survive restarts and updates. While the pump runs they are saved at most every 5 minutes, plus at pump stop, reload and HA stop.
- 19 new tests (245 in total); `docs/LOGIC.md` updated.

### Changed
- Nothing in the pump decisions, schedules and writes. `saving_ct_estimate` in `price_plan` stays a forecast for one plan day.

### Dashboard notes
- New entity `sensor.smart_pool_price_savings_today` (EUR, resets at local midnight). Attributes: `energy_kwh`, `paid_avg_ct`, `fixed_avg_ct` (runs inside the plan's blocks; the averages are null without such a run), `unplanned_cost_ct`.
- New entity `sensor.smart_pool_price_savings_month` (EUR, resets on the 1st).
- New entity `sensor.smart_pool_price_savings_total` (EUR, never resets). Attributes: `since` (first day counted, null until the first plan with slot prices is in effect), `days_counted`, `history` (last 30 days, counted days only: `day`, `saving_ct`, `kwh`; not recorded).
- All three are 0 until counting starts (the day after the update if the next plan is computed after it).
- No renamed or removed entities.

## [1.1.1] - 2026-12-22 – Complete schedule repair when the pool loses its schedule after a write

Seen live 2026-12-22 00:05: after the price plan write (safe order, intervals 1 and 2 only) the pool reset interval 3, which was not written, to 00:00:01-00:00:01 and intervals 1/2 to 00:00:00-00:00:00 / 00:00:00-18:12:16. The re-apply wrote only `1_ende`/`1_start` in plain order, intervals 2 and 3 stayed wrong, and the pump ran about 34 min outside the plan until the retry at 00:42. The cause on the pool/cloud side is not known; this release limits the effect.

### Added
- Decision log action `schedule_lost`: interval times that a write batch did not touch changed during its verification. Logged once per batch with the reported values of all 6 times including seconds.
- New option `retry_delay_invalid_minutes` (default 5, step "Timing"): first retry of a failed `schedule` attempt while the schedule on the pool is invalid. Later retries are unchanged (60, 120 min); a failed write that leaves a valid schedule keeps `retry_delay_minutes` (30).

### Changed
- When a revert is found and an interval outside the batch changed too, or the pool schedule is invalid, the complete planned schedule is re-applied (all times that differ, slot assignment and safe order computed fresh from the current pool values, then the speeds that differ) and all 6 times are verified. Not in frost, manual hold, or while a schedule entity is unavailable.
- A partial schedule re-apply for which no safe write order exists, or which would leave an invalid schedule, writes the complete planned schedule instead (`schedule_order` "complete schedule"). The plain order is only the last resort for the complete schedule.
- Unchanged: frost protection, manual hold, the settle time (a stale snapshot that corrects itself within 180 s still writes nothing), price plan rules, pump switching.
- 7 new tests (226 in total); `docs/LOGIC.md` updated.

### Dashboard notes
- No entity changes.
- New decision log action `schedule_lost` in `sensor.smart_pool_decision_log` attribute `entries`.
- New option `retry_delay_invalid_minutes` (no entity).

## [1.1.0] - 2026-12-18 – Price-optimised schedule (Tibber + PV forecast)

### Added
- **Price optimization.** With the new switch `switch.smart_pool_price_optimization` on (default, stored), the daily schedule in summer and winter is planned in the cheapest 15-minute Tibber slots instead of the fixed block times. Slots with at least `pv_free_power_w` forecast PV power (Forecast.Solar) count as 0 ct/kWh. The runtime is unchanged.
  - The plan of a day is computed as soon as its prices exist (usually about 13:00 the day before) and written once at 00:05. No block starts before 00:30.
  - 2–3 blocks, each at least 45 min, gaps of at most 10 h (winter: also around midnight; summer: inside the day window).
  - Summer: all blocks lie between 08:00 and 20:00 and the refill windows are always included. If the target runtime does not fit, the window is filled and `reason` names the missing minutes.
  - No prices by 00:25: the fixed schedule is used for that day (logged, named in `reason`).
- New options (new step "Price optimization"): `summer_window_start` (08:00), `summer_window_end` (20:00), `price_min_block_minutes` (45), `price_max_gap_hours` (10), `pv_free_power_w` (1000).
- Decision log actions `price_plan` (computed), `price_plan_written`, `price_plan_fallback`, `price_optimization`.
- Tests for the planner and the controller part (219 tests in total). `docs/LOGIC.md` updated.

### Changed
- With a price plan, different end times also count as a structure change of the schedule (still at most one successful structure rewrite per day).
- Unchanged: frost protection, manual hold, PV heating, max runtime, interval speeds, and all behaviour with the switch off.

### Dashboard notes
- New entity: `switch.smart_pool_price_optimization` (on/off, default on).
- New attribute `price_plan` of `sensor.smart_pool_status`: `day`, `source` (`tibber`, `tibber+pv`, `fallback`), `avg_price_ct`, `fixed_avg_price_ct`, `saving_ct_estimate`, `pv_slots`, `blocks` (list of "HH:MM-HH:MM"). It shows the next day's plan once computed, otherwise today's. Prices are null with source `fallback`; the attribute is null while the switch is off.
- `active_schedule` and `planned_schedule` keep their format; the times now change daily.
- No renamed or removed entities.

## [1.0.12] - 2026-12-13 – No frost entry from the fallback outdoor sensor alone during startup

Seen live 2026-12-13: two HA restarts gave false frost entries. At 13:42:53 the Netatmo sensor and `weather.forecast_home` were unavailable for about 2 s while `sensor.thermometer_garage_temperatur` already read 2.60 °C; with the 1.5 °C offset that is 1.1 °C < 2.0 °C → `frost` and `select.pool_pumpenmodus` → manual, although Netatmo reported 4.7 °C two seconds later (then the 10-min exit wait). 1.0.10 only blocked the frost *exit* during startup, not the entry.

### Fixed
- **Startup grace period for frost entry.** After an HA start (integration set up before HA was running), the frost level is not raised (none → frost, frost → extreme) while the outdoor value comes only from the fallback sensor, for up to `startup_grace_minutes` (new option, step "Winter and frost protection", default 3 min, counted from the integration setup; 0 = no wait). Status meanwhile `waiting_unavailable`, no writes, `reason` "startup: waiting for primary outdoor source, N s (…)". As soon as the main sensor or the weather entity has a value, the decision uses it. If neither comes back within the grace period, the fallback sensor counts as before.
- Unchanged: frost entry outside startup stays immediate (fallback included); a frost level from before the restart stays (1.0.10 rule); no valid outdoor source at all is still frost; an integration reload while HA is running has no grace period.

### Added
- Tests for the 13:42 sequence (no frost entry, no write, back to `winter_normal`), fallback-only for the whole grace period (frost after 3 min), restored frost kept, grace 0 and reload (189 tests). `docs/LOGIC.md` updated.

### Dashboard notes
- No new, renamed or removed entities.
- New option `startup_grace_minutes` (default 3).
- `sensor.smart_pool_status` can now be `waiting_unavailable` for up to 3 min after an HA start when only the fallback outdoor sensor has a value and it would mean frost (reason starts with "startup: waiting for primary outdoor source"). A "Frostschutz" card no longer shows during that wait.

## [1.0.11] - 2026-12-11 – Controller tests, controller.py split into modules (structure only)

Structure change only (P6). Decisions, writes, timings, log entries and texts, notifications, entity IDs, states, attributes, services, options and the store format are unchanged (no store migration).

### Added
- Controller tests on stubbed Home Assistant (`tests/test_controller.py`, `tests/ha_stubs.py`), written and green against the 1.0.10 controller before the split: one evaluation run (decision → writes → status attributes), `_apply` (batch order, schedule write order, own-write marking), `_verify` (verified / reverted / re-apply / backoff), manual-change detection (own vs. foreign context, revert during verification, mode in flight), notifications (once per key), frost override and the 1.0.10 startup/exit rules (181 tests in total, unchanged after the split).

### Changed
- `controller.py` (1,277 → 453 lines) keeps the lifecycle (setup/unload, triggers, store, settings) and the evaluation run. Its parts moved unchanged into mixin modules: `pool_state.py` (reading the pool, inputs of one evaluation), `writer.py` (write batch, schedule write order, retry backoff bookkeeping), `verification.py` (read-back verification, re-apply, pump power check), `manual.py` (manual-change detection, manual hold), `notifications.py` (decision log, logbook, notifications), `status.py` (status attributes, backwash reminder), `util.py` (helpers, logger).
- Long methods are broken into named steps: `_async_evaluate` (→ `_read_pool`, `_logic_inputs`, `_adopt_decision`, `_notify_conditions`), `_apply` (→ `_writes_needed`, `_without_waiting`, `_write_batch`, `_track_batch`), `_verify` (→ `_verify_one`, `_reapply_mismatch`, `_handle_revert`, `_conclude`, `_on_verified`). No controller method is longer than 60 lines.
- The logger name stays `custom_components.smart_pool_pump.controller` for all controller modules.
- `docs/LOGIC.md` and `README.md` name the new modules.

### Dashboard notes
- No new, renamed or removed entities.
- No changed states, attributes, units, services or options.

## [1.0.10] - 2026-12-11 – Delayed frost exit, offset on the fallback outdoor sensor, no frost exit during startup

Frost protection hardening (P8). Frost entry is unchanged and stays immediate.

Seen live 2026-12-11 at the 19:00 HA restart: the status was `frost` (Netatmo 1.9 °C). During startup the Netatmo sensor was not loaded yet and the fallback `sensor.thermometer_garage_temperatur` (3.01 °C, the garage is warmer than outside) reached the exit threshold (3.0 °C), so the frost level dropped to none. When Netatmo came back with 2.0 °C, the hysteresis no longer applied, the status became `winter_normal` and `select.pool_pumpenmodus → auto` was written at 19:02:10 – about 1 °C too early.

### Changed
- **Delayed frost exit.** A frost level is lowered (frost → none, extreme → frost) only when the exit condition (outdoor ≥ threshold + hysteresis) has been met without interruption for `frost_exit_delay_minutes` (new option, step "Winter and frost protection", default 10; 0 = immediate as before). The wait restarts as soon as the value falls below the exit threshold. The start of the wait is stored, so a restart does not shorten it. Each step down needs its own wait. While waiting the status stays `frost`/`frost_extreme`, the pump keeps running and `reason` shows e.g. "frost exit in 7 min".
- **Offset on the fallback sensor.** When the outdoor source chain ends at the fallback sensor (`outdoor_temp_fallback_sensor_entity`), `outdoor_fallback_offset_c` (new option, step "Sources and notifications", default 1.5 °C) is subtracted before all decisions. Not applied to the main sensor and not to the weather entity. `reason` and the `state` log entries name the raw value and the offset ("outdoor 1.5 °C (fallback sensor 3.01 °C − 1.5 °C offset)").
- **No frost exit during startup.** A (restored) frost level is never lowered before Home Assistant has fully started or while the Vistapool control entities are not available (the `waiting_unavailable` condition). No exit wait starts in that time; afterwards the normal evaluation decides with the delayed exit. Frost entry is possible at any time.
- With no valid outdoor source the level is at least frost as before; a previous `extreme` level is now kept (before: lowered to frost at once).
- Existing config entries get the defaults (10 min, 1.5 °C); both values can be changed in the options.

### Added
- Unit tests: delayed exit (countdown, restart of the wait, stored start, one step per wait, delay 0), immediate entry, no exit during startup / pool unavailable, fallback offset only for the fallback sensor, and the live sequence from 2026-12-11 (restored `frost`, fallback 3.01 °C during startup, then main sensor 2.0 °C → stays `frost`) (121 tests).
- `docs/LOGIC.md`: "Delayed frost exit", "No frost exit during startup", "Offset on the fallback sensor", new options.

### Dashboard notes
- No new, renamed or removed entities.
- Two new options (integration options, no entities): `frost_exit_delay_minutes` (default 10) and `outdoor_fallback_offset_c` (default 1.5).
- `sensor.smart_pool_status`: attribute `outdoor_temp` shows the value actually used (fallback sensor reading minus the offset when the fallback sensor is the source); `outdoor_source` unchanged. Attribute `reason` can now contain "frost exit in N min", "no frost exit during startup or while the pool is not available → frost level kept" and "(fallback sensor X °C − 1.5 °C offset)". The state stays `frost`/`frost_extreme` during the exit wait (at least 10 minutes longer than before).

## [1.0.9] - 2026-12-11 – Fewer evaluations and store writes, persistent decision log, no startup "schedule problem"

The pump control (decisions and writes) is unchanged.

### Changed
- **Pump power sensor is no evaluation trigger any more (P2).** `sensor.pool_pumpe_leistung` changes about every 33 s while the pump runs and each change queued an evaluation (measured 2026-12-11 17:26–17:46: 56 updates of `sensor.smart_pool_actual_runtime` in 20 min instead of 20). The value is read in every evaluation anyway. Kept reaction: the sensor still triggers an evaluation when its value **crosses the running threshold** `pump_min_power_w` (150 W; pump starts or stops drawing power, or the sensor becomes unavailable while running), so `binary_sensor.smart_pool_pump_verified_running` and the pump running check in frost react as fast as before. All other triggers are unchanged (solar excess, heating target, schedule entities, running sensor, mode/switch/speed, 1-minute tick).
- **The store is written only when something changed (P3).** Until now every evaluation rewrote the store file. Now it is written when the data differs from the last saved data; the runtime today and the trusted water temperature (`water_temp`, `water_temp_at`, which also change on every evaluation while the pump runs) alone are written at most every 5 minutes, and additionally at pump stop, at the midnight reset, on unload and when HA stops. A normal HA stop/restart loses nothing; a crash loses at most 5 minutes of runtime.
- **The decision log survives a restart (P5).** The last 50 entries are stored with the runtime data and restored at startup (same entry format, newest first). A new log entry counts as a change and is written with the delayed save (5 s, coalesced).

### Fixed
- **No "schedule problem" while the pool is not loaded (P7).** During an HA start the integration evaluated before the Vistapool entities existed and logged `schedule_problem: interval 1 has an unknown/invalid time; …` (2026-12-11 at 07:03, 08:52, 09:02, 16:57, 16:59, 18:22). While the schedule entities are missing/`unavailable`, or before HA has fully started, the schedule is not validated any more: no log entry, `schedule_problems` stays empty, no rewrite/repair is planned. An invalid schedule read from available entities (`unknown` time, overlap) is reported and repaired exactly as before, and it is not logged again after a short unavailability.

### Added
- Unit tests: save rule (unchanged data, runtime only every 5 minutes, real change at once, midnight, new log entry), log restore (format, order, limit, invalid entries), power threshold crossing, schedule not validated while unreadable / still reported when readable (110 tests).
- `docs/LOGIC.md`: section "Evaluation triggers and stored data".

### Dashboard notes
- No new, renamed or removed entities.
- `sensor.smart_pool_decision_log` attribute `entries` keeps its entries across an HA restart (same fields).
- `sensor.smart_pool_actual_runtime` and the other entities update about once per minute while the pump runs (before: about every 20 s).

## [1.0.8] - 2026-12-11 – Own writes no longer start a false manual hold

### Fixed
- **Own writes detected as manual change (false manual hold):** the own-write marker was recorded only after the service call returned, but the Vistapool entity sets its optimistic state during the call. Live 2026-12-11 16:33:15 at frost entry, `select.pool_pumpenmodus → manual` and `switch.pool_filtration_2 → on` were logged as `manual_change` 4 ms before the integration's own `set` entries and started a 2 h manual hold nobody set. Now a write is registered as ours (context and entity/value) **before** the service call; if the call fails, the record is removed again, so a failed write does not hide a later real manual change to the same value.
- Entities written in the running write batch (including re-applies and the pump re-apply in frost) count as in flight from the start of the batch, not only after the batch's verification starts. No entity of the running batch can start a manual hold; a switch change while the mode write of the batch is running is not a manual change.
- Unchanged: real changes at the pool or in the Vistapool app still start the hold; verification, revert handling, retry backoff and frost override work as before.

### Changed
- Manual-change classification moved to the HA-free `tracking.classify_hw_change` (unit tested); `docs/LOGIC.md` updated.
- Unit tests: state change during the service call (our context, written value) → no hold; batch mode + switch → no hold; failed write → record removed; real manual change afterwards (foreign context, different value) → hold (102 tests).

### Dashboard notes
- No new, renamed or removed entities.

## [1.0.7] - 2026-12-10 – Retry instead of day-long suspension, later revert decision, no heating writes in winter

### Changed
- **Retry with backoff instead of a day-long suspension** (user request 2026-12-10): after a failed write (verification failed including its one re-apply, or a write error) the same write kind (`schedule`, `mode`, `switch`, `speed`, `heat_target`) is retried after 30 min, then 60 min, then 120 min, at most 4 attempts per day; then one notification and no further attempt until the next day. A success, a new day or a state change (season select, frost entry/exit) resets the counter. Frost protection is never delayed (mode/switch/speed in frost and the pump running check work as before). Leaving frost (mode back to `auto`) uses the same retry. Replaces the 1.0.3/1.0.5 rule "no schedule rewrite after a failed verify for the rest of the day" and "one repair per day".
- **Revert decided later:** a value that goes back shortly after a write (stale cloud snapshot ~30–35 s after the write, real value ~70 s+) is no revert any more. A batch is verified or counted as reverted only when the settle time has passed since the write **and** its values have not changed for the settle time; nothing is re-applied while the first write may still be in flight. Default `verify_settle_seconds` raised from 90 to 180 s (config entry migration, minor version 5: a stored 90 becomes 180, other values are kept).
- **Heating target only in summer while PV heating is active** (mode `heat`); never in winter or in `auto`. A re-apply only writes values the current decision still wants, and a season change drops the pending verifications of the old season (live 2026-12-10: the summer heating target was re-applied after the switch to winter).
- The once-per-day markers for structure and runtime-threshold rewrites are set when the rewrite is verified, so a failed rewrite is retried by the backoff.
- `docs/LOGIC.md`: retry rules, later revert decision, reaction times for frost entry/exit, heating target.

### Fixed
- A 1-minute filler that lies inside a used interval (live 11:40: 3 = 02:00–02:01 inside 2 = 01:00–02:30) no longer counts as "unused": it is reported as an overlap in `schedule_problems`, `schedule_matches` is false and the schedule is rewritten.

### Added
- Options (Timing step, en + de): `retry_delay_minutes` (30), `retry_max_attempts` (4).
- `sensor.smart_pool_status` attribute `retry`: per write kind `failures`, `next_attempt`, `gave_up_today` (empty when nothing failed).
- Decision log actions `retry_scheduled`, `retry_wait`, `retry_exhausted`, `retry_reset`, `reapply_skipped`, `verify_dropped`. `schedule_suspended` is gone.
- Unit tests: backoff sequence 30/60/120 and give-up, reset by success/new day/state change, persistence, frost not blocked by the backoff, frost exit writes mode `auto`, stale snapshot is no revert (live timings), refused heating target is a revert after settle, flapping value fails at the timeout, no heating target in winter or without PV heating, filler inside a used interval = mismatch and repair, settle migration (96 tests).

### Investigated
- `number.pool_heizung_mindesttemperatur` (range 5–40 °C, step 1): every write of 32 °C was shown for exactly 30 s, then the pool reported 34 again (5 writes 11:33–11:37). 32 is valid for the HA entity, so the pool controller refuses it (likely its own heating minimum or heating not configured; not visible through the Vistapool entities). With 1.0.7 it is only written in summer during PV heating and gives up for the day after the retries.

### Dashboard notes
- New attribute `retry` on `sensor.smart_pool_status` (dict per write kind: `failures`, `next_attempt`, `gave_up_today`; `{}` when nothing failed).
- Changed meaning: `sensor.smart_pool_status` attribute `schedule_problems` can now contain an overlap caused by a 1-minute filler inside a used interval, and `active_schedule` then shows that filler with its times instead of `unused`.
- Decision log (`sensor.smart_pool_decision_log` attribute `entries`): new actions `retry_scheduled`, `retry_wait`, `retry_exhausted`, `retry_reset`, `reapply_skipped`, `verify_dropped`; `schedule_suspended` no longer appears.
- New options `retry_delay_minutes`, `retry_max_attempts`; default `verify_settle_seconds` 180 (no entities).
- No new, renamed or removed entities.

## [1.0.6] - 2026-12-10 – Winter schedule with two night blocks and a day block, same slot numbering for planned and active

### Changed
- **New winter schedule** (normal winter, not frost; user request 2026-12-10): two night blocks with at least 2 h pause plus one short day block. Default with 240 min: 01:00–02:30, 04:30–06:00, 13:00–14:00 (all `slow`). Night runtime = winter runtime − day block, split evenly between the two night blocks. No block crosses midnight: a night block that would starts at 00:00 instead, a day block that would ends at 23:59 (named in the status `reason`). Frost and extreme frost unchanged; summer unchanged.
- **New options** (Winter step, en + de help text): `winter_night_pause_minutes` (120, minimum 120), `winter_day_start` (13:00), `winter_day_length_minutes` (60, 0 = no day block). `winter_night_start` is now the start of night block 1, default 01:00. Config entry migration (minor version 4): a stored night start of 22:00 (the old default) becomes 01:00; any other value is kept.
- **Same numbering for planned and active** (user decision "option A", 2026-12-10): the safe write order and the fewest-writes slot assignment from 1.0.5 are kept, and `planned_schedule` is now reported in the slot order that is actually written, so `planned_schedule[i]` and `active_schedule[i]` both belong to pool interval i+1. The order is not always "earliest → interval 1": the pool rejects every invalid intermediate state, so the order of the intervals along the day cannot change with single writes.
- **Structure change is a rewrite reason** (once per day, no loop): a different number of used intervals or different start times than on the pool, even if the total runtime is within the threshold. The 1.0.5 winter schedule (22:00–23:59 + 00:00–02:00) is therefore rewritten once to the new plan.
- Slot assignment is cached (it ran only on writes before and now runs on every evaluation for `planned_schedule`).
- `docs/LOGIC.md`: winter schedule, slot numbering, structure-change rewrite, options.

### Added
- `sensor.smart_pool_status` attribute `schedule_matches` (bool).
- Unit tests: planned/active slot order in the live case and after the write, stable order, `schedule_matches`, new winter defaults, runtime split for 180/300/301 min, minimum pause, no block crossing midnight (option sweep), short runtimes, one structure rewrite per day, slot order is not a structure change, night-start migration (86 tests).

### Dashboard notes
- New attribute `schedule_matches` (bool) on `sensor.smart_pool_status`: true when `planned_schedule` and `active_schedule` are equal slot by slot (unused/filler slots ignore speed).
- Changed meaning: `sensor.smart_pool_status` attribute `planned_schedule[i]` is now the plan for pool interval i+1 (same order as `active_schedule`), not sorted by time. In winter it shows three blocks, e.g. `13:00-14:00`, `01:00-02:30`, `04:30-06:00` (order = pool slot order).
- Winter `reason` text now reads "... min in 2 night blocks + day block (no refill windows in winter)".
- New options `winter_night_pause_minutes`, `winter_day_start`, `winter_day_length_minutes` (no entities).
- No new, renamed or removed entities.

## [1.0.5] - 2026-12-10 – Split the night block at midnight, 1-minute fillers for unused intervals

### Fixed
- Live result of the first v1.0.4 write (2026-12-10 00:00): the Vistapool controller does not accept intervals that cross midnight (22:00–02:00 left the end time `unknown`) nor zero-length intervals (00:00–00:00 was reverted after ~30 s). The pump then ran on an invalid schedule (1 = 22:00–unknown, 2 = 00:00–00:00, 3 = 00:00–11:00).
- **No interval crosses midnight any more.** A planned block crossing midnight is split into …–23:59 and 00:00–… (winter default: 22:00–23:59 + 00:00–02:00; the same in summer). If a plan then needs more than 3 intervals, the smallest gap is closed (no runtime lost); split and closed gaps are named in the status `reason`.
- **Unused intervals are written as a 1-minute filler** directly after the end of a used interval (e.g. 02:00–02:01 in winter), at slot speed. The Vistapool API has no enable flag per interval and rejects start = end. When reading the pool, a 1-minute or zero-length interval counts as unused (runtime, overlap check, `active_schedule`).
- **Repair of an invalid pool schedule** (unknown time, overlap, interval crossing midnight): rewritten even if today's schedule verification already failed, max. one repair attempt per day; a failed repair is not retried that day (no loop). An `unknown` interval time is now overwritten instead of being treated as unavailable.
- Safe write order: no intermediate state may get a new problem (overlap, crossing midnight, zero length). The intervals are assigned to the slots with the fewest changed times (live case: `1_end=23:59`, `3_start=02:00`, `2_end=02:00`, `3_end=02:01`).

### Changed
- Options help text (en + de) for the winter runtime; `docs/LOGIC.md` section "Pool interval rules".

### Added
- Unit tests: midnight split (winter default, summer block crossing midnight), filler placement and read-back, repair of the live 2026-12-10 schedule and of overlapping schedules, one repair per day / no loop, strict write order (73 tests).

### Dashboard notes
- No new, renamed or removed entities.
- `sensor.smart_pool_status` attributes `planned_schedule` / `active_schedule` in winter now show two night intervals (`00:00-02:00`, `22:00-23:59`) and `unused`; a 1-minute filler interval on the pool (e.g. `02:00-02:01`) is shown as `unused`. `schedule_problems` may contain the new text "interval N crosses midnight". `reason` may end with "(block crossing midnight split at 00:00)".
- `sensor.smart_pool_decision_log`: new action `schedule_repair`.

## [1.0.4] - 2026-12-09 – Refill windows only in summer

### Changed
- Winter schedule is only the night block (default 240 min from 22:00, speed `slow`). The refill windows (default 09:00–09:30 and 18:00–18:30) are now used in **summer only** (user correction 2026-12-09, replaces "both seasons" from 1.0.0). The unused intervals are 00:00–00:00.
- The "refill window not in the schedule" rewrite reason applies in summer only. A pool still holding the old winter schedule (night block + refill windows) is rewritten through the runtime threshold (max. once per day) or a season change.
- Frost protection and the summer schedule are unchanged. The night block is still written as one interval that may cross midnight (no automatic split).
- Options help text (en + de): winter runtime "at night only", refill windows "summer only". `docs/LOGIC.md` updated.

### Added
- Unit tests: winter schedule/planned schedule without refill windows, no refill rewrite reason in winter, old winter schedule replaced by threshold, summer schedule still covers the refill windows.

### Dashboard notes
- No new, renamed or removed entities.
- `sensor.smart_pool_status` attributes `planned_schedule` (and the written schedule) in winter: only the night block (e.g. `22:00-02:00`), no 09:00/18:00 refill windows; the status `reason` text in winter now reads "... min at night (no refill windows in winter)".

## [1.0.3] - 2026-12-09 – Safe schedule writes and real verification

### Fixed
- Schedule writes were rejected by the pool but logged as verified. History of 2026-12-09 20:42: every interval time showed the new value and went back to the old one exactly 30 s later. Cause: the times were written slot by slot, so the first write (`1_start=09:00` while `1_end` was 19:00) made interval 1 overlap interval 3 (06:00–11:00); the controller rejected it, and every following write was checked against the unchanged schedule and rejected too.
- Schedule times are now written in an order in which the pool never sees overlapping intervals (`logic.plan_schedule_writes`: shortest sequence of single writes, intervals may be collapsed to zero length on the way; with the live values: `1_end=18:00`, `2_start=18:00`, `2_end=18:30`, `3_start=22:00`, `3_end=02:00`, `1_start=09:00`, `1_end=09:30`). Speeds follow the times; 2 s pause between schedule writes. Intervals crossing midnight are kept (user decision).
- Verification no longer trusts the optimistic state right after a write: a batch counts as verified only after the new option `verify_settle_seconds` (default 90 s) if the values still match, and is watched for one more settle time afterwards.
- A revert (value showed the written value, then the old one again) → `verify_failed` entry with the reason, one re-apply (schedule in safe order), then verified again; a second revert → `verify_failed` + notification. Reverts count as `reverted` in the unavailability statistics, never as `verified`.
- A revert of mode/speed/switch to the value before our write is not treated as a manual change (no manual hold).
- No write loop: after a failed schedule verification the schedule is not rewritten again that day (except on a season/state change); max one re-apply per verify window.

### Added
- Option `verify_settle_seconds` (Timing step, default 90 s).
- Detailed log (test mode off): planned `schedule_order`, every `set` including intermediate schedule values, and every state `report` of an entity being verified (seconds since the write, matches yes/no).
- Unit tests: optimistic-then-revert sequence, safe write order without intermediate overlap (live values), midnight intervals, unknown times, invalid start schedules.

### Dashboard notes
- No new, renamed or removed entities.
- `sensor.smart_pool_decision_log` `entries`: new `action` values `report`, `schedule_order`, `schedule_suspended`; `verify_failed` now also means "pool reverted the write".
- `sensor.smart_pool_unavailability`: events can have `result` `reverted` (counted in `failed_30d`); `verified_s` is now at least the settle time.
- `sensor.smart_pool_status` attribute `pending_verifications` lists batches until they are verified (now ≥ 90 s after a write instead of 0 s).

## [1.0.2] - 2026-12-09 – Fix interval 3 start/end mapping

### Fixed
- Interval 3 of the pool schedule was read with start and end swapped (`active_schedule` showed `11:00-06:00` instead of `06:00-11:00`). Cause: the config entry from 0.5.x mapped interval 3 start to `time.pool_filtrationsintervall_3_ende` and end to `..._3_start`, and the 1.0.0 migration kept that. One-time migration (config entry 2.2 → 2.3) swaps start/end entities of any interval whose start entity ends in `_ende`/`_end` and whose end entity ends in `_start` (logged as a warning). This also removes the false "intervals 1 and 3 overlap; intervals 2 and 3 overlap" problems and the schedule rewrite planned because of them.
- Intervals that only touch (e.g. 04:00–06:00 and 06:00–11:00) are confirmed not to count as overlapping.

### Added
- Unit tests for the interval mapping fix (live entry values) and for touching intervals with the live schedule (18:00–19:00, 04:00–06:00, 06:00–11:00).

### Dashboard notes
- No new, renamed or removed entities.
- `sensor.smart_pool_status` attribute `active_schedule` now shows interval 3 correctly (`06:00-11:00`); `schedule_problems` is empty for a valid pool schedule.

## [1.0.1] - 2026-12-09 – Documented entity IDs

### Fixed
- The entities new in 1.0.0 got a device-name prefix (`sensor.pool_smart_pool_status` …) instead of the documented IDs. Every entity now sets its documented entity ID, independent of the device name.
- One-time migration (config entry 2.1 → 2.2): the existing registry entries of the 9 new entities are renamed to the documented IDs (unique_ids unchanged; skipped with a warning if the target ID is in use; each rename is logged). Test mode and the other stored settings are not affected.

### Added
- Unit tests for the entity ID mapping and the rename (`tests/test_entity_ids.py`).

### Dashboard notes
- Renamed (1.0.0 ID → documented ID, now as listed in the 1.0.0 notes):
  - `switch.pool_smart_pool_test_mode` → `switch.smart_pool_test_mode`
  - `switch.pool_smart_pool_detailed_log` → `switch.smart_pool_detailed_log`
  - `sensor.pool_smart_pool_status` → `sensor.smart_pool_status` (logbook entries attach to it)
  - `sensor.pool_smart_pool_decision_log` → `sensor.smart_pool_decision_log`
  - `sensor.pool_smart_pool_unavailability` → `sensor.smart_pool_unavailability`
  - `binary_sensor.pool_smart_pool_manual_hold` → `binary_sensor.smart_pool_manual_hold`
  - `sensor.pool_smart_pool_manual_hold_until` → `sensor.smart_pool_manual_hold_until`
  - `button.pool_smart_pool_cancel_manual_hold` → `button.smart_pool_cancel_manual_hold`
  - `binary_sensor.pool_smart_pool_pump_verified_running` → `binary_sensor.smart_pool_pump_verified_running`
- Dashboards that already use the `pool_smart_pool_*` IDs must switch to the documented IDs.
- Kept entities (`select.smart_pool_season_mode`, `select.smart_pool_summer_heating`, `sensor.smart_pool_actual_runtime`, `sensor.smart_pool_backwash_reminder`, `button.smart_pool_backwash_done`) are unchanged. No state or attribute changes.

## [1.0.0] - 2026-12-09 – Rewrite for Vistapool

Breaking: entities removed, config entry migrated to version 2.

### Changed
- Complete rewrite of `custom_components/smart_pool_pump/` for the Vistapool controller (built-in Vistapool integration). The logic is described in `docs/LOGIC.md`.
- Priorities: frost protection > manual hold > season logic. Frost protection and the "no valid outdoor source" fallback are active in **both** seasons.
- Summer: runtime from pool volume and water temperature (min/max), run through the pool's own schedule (mode `auto`, 3 intervals, speed `medium`) with two refill windows (09:00–09:30, 18:00–18:30). The schedule is rewritten only on bigger changes (threshold 60 min, at most once per day) or a state change. Max runtime: `manual` + off until midnight.
- PV heating: mode `heat` while the solar excess entity is on (min on/off time 15 min). The heating target is written to `number.pool_heizung_mindesttemperatur` only when it differs.
- Winter: 4 h at night (22:00, may cross midnight) plus the refill windows, mode `auto`, speed `slow`. Frost < 2 °C: `manual`/`slow`/on; ≤ −10 °C: `manual`/`medium`/on; hysteresis 1 °C.
- Outdoor temperature chain: Netatmo → `weather.forecast_home` → garage thermometer; sources older than 120 min are invalid.
- Unavailability of the Vistapool cloud is normal: no errors while it lasts, read-back verification afterwards, one re-apply, notification only after 15 min. Only differing values are written.
- Manual changes at the pool or in the app start a manual hold (2 h, cancel button). Frost protection still keeps the pump running if the change would stop it.
- Test mode (default **ON** after setup and after the migration) writes nothing and logs every decision. The detailed log adds every write and its verification.
- The season select is now the single source of truth. A season change sets the new season's state immediately.
- Backwash reminder: state `unknown` until the first "Backwash Done" (no date is stored silently).
- Runtime is counted from `binary_sensor.pool_filtration`; all times use the HA time zone.
- Config entry migrated to version 2 (mapping in `docs/LOGIC.md`). The options flow has 5 steps; all Vistapool entities are selectable with defaults. German translation added.
- Unit tests (`tests/`, pytest) for the decision logic, write tracking and migration; they run in the Validate workflow.

### Removed
- Services `smart_pool_pump.set_season_mode`, `recalculate_now`, `run_now`.
- The bundled dashboard `custom_components/smart_pool_pump/dashboard/dashboard.yaml`.
- Volume-based summer control, cover/bather factors, the backwash sensor option, and the summer day start/end hours.

### Dashboard notes
- **Kept (same entity IDs/unique_ids):**
  - `select.smart_pool_season_mode` – state `summer`/`winter`, now the single source of truth. The dashboard should switch from `input_boolean.wintermodus` to this select.
  - `sensor.smart_pool_actual_runtime` – minutes today (now counted from `binary_sensor.pool_filtration`).
  - `sensor.smart_pool_backwash_reminder` – attributes `days_remaining`, `interval_days`, `last_backwash_date` unchanged. **State** is now `due`/`ok`/`unknown`: `unknown` and `days_remaining: null` until the first press of the button.
  - `button.smart_pool_backwash_done`.
  - `select.smart_pool_summer_heating` – now in the config category (PV heating allowed on/off).
- **New:**
  - `sensor.smart_pool_status` – enum `summer_filtration`, `summer_heating`, `summer_idle`, `winter_normal`, `frost`, `frost_extreme`, `manual_hold`, `waiting_unavailable`. Attributes: `season`, `reason`, `test_mode`, `target_runtime`, `actual_runtime`, `active_schedule`, `planned_schedule`, `schedule_problems`, `next_schedule_change`, `outdoor_temp`, `outdoor_source`, `outdoor_skipped`, `water_temp`, `water_temp_at`, `frost_level`, `heating`, `max_runtime_reached`, `manual_hold_until`, `pool_available`, `pending_verifications`. Replaces `sensor.smart_pool_winter_state`, `sensor.smart_pool_summer_pump_state` and `sensor.smart_pool_target_runtime`. Logbook entries of the decision log are attached to this entity.
  - `sensor.smart_pool_decision_log` – state = time of the newest entry; attribute `entries` (last 50, unrecorded; fields `at`, `action`, `entity`, `value`, `current`, `reason`, `verified`). Replaces `sensor.smart_pool_action_log`.
  - `sensor.smart_pool_unavailability` (diagnostic, s) – attributes `events_30d`, `failed_30d`, `unavailable_last_s/avg_s/max_s`, `verified_last_s/avg_s/max_s`, `last_event`.
  - `binary_sensor.smart_pool_manual_hold`, `sensor.smart_pool_manual_hold_until` (timestamp), `button.smart_pool_cancel_manual_hold`.
  - `binary_sensor.smart_pool_pump_verified_running` (device class running; attributes `power_w`, `expected_running`).
  - `switch.smart_pool_test_mode` (config, default on) – replaces `binary_sensor.smart_pool_test_mode`. `switch.smart_pool_detailed_log` (config, default off).
- **Removed** (registry entries are deleted at setup): `sensor.smart_pool_winter_state`, `sensor.smart_pool_summer_pump_state`, `sensor.smart_pool_target_runtime` (→ `sensor.smart_pool_status` and its attributes), `sensor.smart_pool_actual_volume`, `sensor.smart_pool_target_volume`, `sensor.smart_pool_daily_summary`, `sensor.smart_pool_outdoor_temperature` (→ status attribute `outdoor_temp`), `sensor.smart_pool_pool_temperature` (→ status attribute `water_temp`), `sensor.smart_pool_planned_slots` (→ `planned_schedule`), `sensor.smart_pool_controller_update`, `sensor.smart_pool_action_log` (→ `sensor.smart_pool_decision_log`), `binary_sensor.smart_pool_test_mode` (→ `switch.smart_pool_test_mode`), `button.smart_pool_force_check`. Attribute `days_since_backwash` of the backwash reminder is removed.
- **Check before installing:** on `wohnzimmer-display`, `HM.pool` reads `sensor.smart_pool_winter_state`, `sensor.smart_pool_summer_pump_state` and `sensor.smart_pool_target_runtime` (values never shown), and `homio_pool_body` lists `sensor.smart_pool_winter_state` in `triggers_update`. Remove these reads/triggers (or make sure the JS handles missing entities) and consider showing `sensor.smart_pool_status` instead.
- Services removed: `smart_pool_pump.set_season_mode`, `recalculate_now`, `run_now` (not used on `wohnzimmer-display`).
- Bundled dashboard YAML removed.

## [0.5.2] - 2026-12-09 – Process test release

### Changed
- Process test release, no functional changes.

### Dashboard notes
- No new, renamed or removed entities.

## [0.5.1] - 2026-12-09 – Process test release

### Changed
- Process test release, no functional changes.

### Dashboard notes
- No new, renamed or removed entities.

## [0.5.0] - 2026-12-09 – Marker release: maintenance via Claude Code

### Changed
- Maintenance of ha_smart_pool is now done through Claude Code; this release marks that switch. No functional changes to the integration.
- CI: HACS validation and hassfest run on every push to `main`; GitHub releases are created by a tag-based release workflow that is gated on both validations.
- Added MIT license.
- Added `HANDOFF.md` for the hand-off between code releases and Home Assistant installs/dashboards.
- Every release now requires a `### Dashboard notes` section in the CHANGELOG.

### Dashboard notes
- No new, renamed or removed entities.

## [0.4.21] - 2026-05-22 – Summer heat debug info in action log ticks

### Changed
- Every summer `tick` entry in the action log now ends with a `heat(...)` block: pool temperature, heat target, hysteresis, heat demand, solar excess and whether summer heating is enabled. This shows why heating did or did not start.
- Summer heat decision moved into one helper, so the tick reason and the actual decision use the same check.

### Dashboard notes
- No new, renamed or removed entities.
- `sensor.smart_pool_action_log`: `tick` entries are longer (new `heat(temp=…,target=…,hyst=…,demand=…,solar=…,enabled=…)` suffix). Cards that show the raw reason text may need more width.
- `dashboard/dashboard.yaml` reworked (layout only).

## [0.4.20] - 2026-05-22 – Pool temp only from running pump, manual backwash-done button

### Added
- **Backwash Done button**: records today as the last backwash date and clears the "due" flag.

### Changed
- Pool temperature is cached only while the pump is running again; readings from stagnant water no longer skew the daily volume target.

### Removed
- Automatic backwash detection from the backwash binary sensor (start/stop listener, pump freeze during backwash, runtime/volume pause). Backwash is now recorded with the button only. The "backwash sensor" option still exists in the config flow but is no longer used.

### Dashboard notes
- New: `button.smart_pool_backwash_done`.
- Removed attribute `backwash_active` from `sensor.smart_pool_summer_pump_state`, `sensor.smart_pool_daily_summary` and `sensor.smart_pool_backwash_reminder`. Cards or conditions using it must be changed.
- `dashboard/dashboard.yaml`: backwash card gained the Backwash Done button.

## [0.4.19] - 2026-05-21 – Configurable medium/low pump speed flow factors

### Changed
- `summer_pump_flow_m3h` is now the **High-speed (max)** flow rate. Medium and Low/Heat flow are derived from it with two new options: **Medium speed factor** (default 50 %) and **Low / Heat speed factor** (default 25 %). Check the configured flow value after updating.

### Dashboard notes
- No entity changes. Volume and flow values can change after updating because of the new flow calculation.

## [0.4.18] - 2026-05-21 – Dashboard refinements

### Added
- `max_runtime_minutes` attribute on the Summer Pump State sensor (summer max runtime in summer mode, winter minimum runtime in winter mode).

### Changed
- Dashboard: flow rate shown in the volume bar, runtime display fixed in summer mode, Smart Pool section reordered.

### Dashboard notes
- New attribute `max_runtime_minutes` on `sensor.smart_pool_summer_pump_state`.
- `dashboard/dashboard.yaml` updated (flow rate in volume bar, runtime display, section order).

## [0.4.17] - 2026-05-21 – Backwash reminder, heating boolean sync, overview dashboard

### Added
- **Backwash Reminder sensor**: `ok` / `due`, based on a backwash interval of 10 days in summer and 21 days in winter (defaults, not yet configurable in the UI).
- Optional sync of an `input_boolean` with the summer "heat" state (`heating_tracking_boolean`), to track solar-heating power use. Not yet configurable in the UI.
- Overview dashboard and admin view; progress bar cards for volume and backwash.
- `main_dashboard_input.yaml` with cards for the main dashboard.

### Dashboard notes
- New: `sensor.smart_pool_backwash_reminder` with attributes `last_backwash_date`, `days_since_backwash`, `days_remaining`, `interval_days` (and `backwash_active`, removed again in 0.4.20).
- `dashboard/dashboard.yaml` heavily extended (overview, admin view, progress bars).

## [0.4.16] - 2026-05-21 – Anchored volume hysteresis

### Fixed
- The daily volume target reopens only when the target grows beyond the value it had when the pump last stopped, plus the volume hysteresis. This replaces the day-long lock from 0.4.15 and fixes under-filtration when a stale pool temperature at startup produced a too-low target.

### Dashboard notes
- No entity changes.

## [0.4.15] - 2026-05-21 – Priming race fix, volume target lock

### Fixed
- Temperature priming only starts if the pump was actually switched on; if entities are unavailable at startup, the next tick retries instead of holding for 3 minutes.
- Once the daily volume target is met it stays met until midnight, stopping the start/stop staircase as the pool warms up (replaced by anchored hysteresis in 0.4.16).

### Dashboard notes
- No entity changes.

## [0.4.14] - 2026-05-21 – Actual device state vs wanted state

### Added
- Summer Pump State sensor exposes the real pump mode and switch state next to the wanted state.

### Dashboard notes
- New attributes `device_mode` and `device_switch` on `sensor.smart_pool_summer_pump_state`.
- `dashboard/dashboard.yaml`: Summer Filtration Progress card shows wanted vs device state with ✅/❌.

## [0.4.13] - 2026-05-21 – Timezone fix for day-start comparison

### Fixed
- The scheduler compared the UTC hour against the local day-start hour, so the pump could start and stop on alternate ticks. All time comparisons now use Home Assistant's local timezone.

### Dashboard notes
- No entity changes.

## [0.4.12] - 2026-05-21 – Pool temperature priming fallback

### Added
- If the pool temperature is unknown at a summer evaluation (e.g. after a restart), the pump runs in filtration for 3 minutes to get a fresh reading, then re-evaluates. At most once per day.

### Dashboard notes
- No entity changes. The action log can show `temp_priming` while this runs.

## [0.4.11] - 2026-05-21 – Force-check button, 1-minute sensor polling

### Added
- **Force Check button**: runs a scheduler evaluation immediately.
- `smart_pool_pump.run_now` service for automations.

### Changed
- Sensors refresh every minute; the scheduler still evaluates every 5 minutes (configurable).

### Fixed
- Pool temperature is cached whenever the sensor has a valid reading, so it no longer shows Unknown after a restart while the pump is off (changed again in 0.4.20).

### Dashboard notes
- New: `button.smart_pool_force_check`.
- New service: `smart_pool_pump.run_now`.
- `dashboard/dashboard.yaml`: Force Check button added to the status card.

## [0.4.10] – Per-tick evaluation logged to action log

### Added
- **`tick` action log entry on every summer evaluation**: each scheduler tick now appends one entry showing the actual hardware state (`mode=X,sw=Y`), the computed target (`stopped` / `filtration` / `heat`), the reason the decision was made (`before_day_start(8:00)`, `vol_met`, `max_runtime`, `mandatory_window`, `in_window`, `solar+heat` — each with volume/runtime numbers), and whether a hardware write was triggered. This makes it possible to see from the dashboard exactly what the scheduler evaluated and why, even when nothing changed.
- **Action log size increased from 20 to 50 entries** to accommodate the higher write frequency without crowding out real change events.

## [0.4.9] – Day window is a soft focus gate, not a hard block

### Changed
- **`summer_day_start_hour` is now a start gate only**: filtration will not pre-run before this hour, but is free to continue past `summer_day_end_hour` if the volume target has not yet been met. Previously the end hour was a hard cut-off; now it is informational only. This prevents the pump from burning through the daily quota overnight while still allowing evening catch-up runs.

## [0.4.8] – Restrict summer filtration to configurable daytime window

### Added
- **`summer_day_start_hour` / `summer_day_end_hour`** config fields (default **8** and **20**): volume-based summer filtration now only runs within this window. The pump stops outside the window and resumes when the window opens again, as long as the daily volume target has not yet been met. Mandatory circulation windows always override this restriction. Both hours are configurable through the Summer options screen.

## [0.4.7] – Add 5-second delay between Manual mode and switch-off

### Fixed
- **`stopped` state: 5-second pause between mode→Manual and switch→off**: the Bestway hardware only accepts the filtration switch-off command after it has fully transitioned to Manual mode. Sending both commands back-to-back caused the switch-off to be silently ignored, leaving the pump running in Manual+On. The delay is only inserted when the mode command was actually sent (i.e. the pump was not already in Manual mode).

## [0.4.6] – Fix summer verify callbacks never running

### Fixed
- **Summer state verify callbacks decorated with `@callback`**: the `async_call_later` callbacks in `_schedule_summer_state_verify` and the connectivity-retry loop in `_async_summer_state_verify` were plain `def` functions calling `hass.async_create_task`. HA treats these as thread-unsafe calls and silently drops the task, causing a “coroutine was never awaited” warning and the verify never firing. Adding the `@callback` decorator tells HA the function runs in the event loop context, fixing both the warning and the broken verify.

## [0.4.5] – Summer state verification with retry

### Added
- **Summer state verification**: after every summer pump state change (filtration start/stop, heat on/off), a deferred check fires 30 seconds later to confirm the entity states match what was requested. If the pool controller is not yet reconnected, the check retries every 15 s for up to 90 s total. If the state is still wrong after connectivity is restored, the write is retried once and a `summer_verify_retry` action log entry is written. A `summer_verify_timeout` entry is logged if connectivity never comes back within the window.
- `_set_select` and `_set_switch` now return `bool` (True = command actually sent) so callers can tell whether a hardware write happened.

## [0.4.4] – Fix concurrent evaluations and summer stop reliability

### Fixed
- **Concurrent evaluation guard**: the scheduler now drops overlapping evaluation calls instead of running them in parallel. Previously, the post-startup pass and the first periodic tick (and sometimes the coordinator refresh) all fired at the same second, causing duplicate action log entries (e.g. 3× “Manual → Auto”) and duplicate hardware writes.
- **Summer stop command is now re-sent every tick** while max_runtime is exceeded (or volume target is met). Previously `_set_select` / `_set_switch` skipped writes when the HA entity state already matched the target. Bestway’s optimistic state updates meant the entity could briefly show “Manual” while the physical device was still in Auto, silently skipping the retry. The stop command now uses `force=True` so it is unconditionally re-applied each tick until the hardware confirms the change.

## [0.4.3] – Max runtime hard cap + config flow reorganisation

### Fixed
- **Summer max runtime is now a truly hard daily cap.** Previously the mandatory circulation windows (09:00–09:30, 19:00–19:30) could override `max_runtime`, keeping the pump on even after the limit was exceeded. The logic is now `(not max_runtime_exceeded) AND (mandatory_window OR target_not_met)` so `max_runtime` always wins.
- **Max runtime check now uses `actual_runtime_minutes`** (the same value shown in the sensor) instead of `sum(summer_mode_runtimes.values())`, which could be slightly lower due to a single startup tick where `summer_pump_state` is still `"unknown"`.
- **`max_runtime_reached` action log entry fires unconditionally** when the cap is first crossed, not only outside mandatory windows.

### Changed
- **Pump mode and speed option strings are hardcoded** (`Heat`, `Auto`, `Manual`, `Slow`, `Medium`, `High`). The “Hardware option values” setup step has been removed. The scheduler always uses the hardcoded Bestway values regardless of what is stored in config.
- **Setup/options flow reorganised into three clearly labelled steps:**
  1. **Hardware Entities & General** — pump entities, sensors, update interval, test mode, notify service.
  2. **Winter Mode** — time slots, slot speed entities, min runtime, filtration speed, freeze thresholds.
  3. **Summer Mode** — pool volume, flow rate, cover reduction, bather load, min/max runtime, heat settings, mandatory windows.

## [0.4.2] – Summer filtration state corrected to Auto mode

### Fixed
- **Summer filtration now sets pump mode to Auto (not Manual).** The three defined summer hardware states are: `Manual + Off = stopped`, `Auto + Medium + On = filtration`, `Heat + Medium = heat`. Previously the filtration branch incorrectly set `Manual + Medium + On`, which left the controller in Manual mode and prevented it from running its own Auto schedule. With this fix the mode is set to `Auto` so the pump runs as expected.

## [0.4.1] – Startup timing fix and dashboard template fix

### Fixed
- **Startup: pool controller entities not found** — the post-startup write pass now waits for `EVENT_HOMEASSISTANT_STARTED` before attempting to write to the pump controller entities. Previously it fired immediately after integration setup, before the Bestway/WiFi controller integration had registered its entities, causing all writes to be silently skipped on every HA restart. When the integration is reloaded after HA is already running (e.g. after saving options), the pass still fires immediately.
- **Dashboard “Summer Filtration Progress” card crash** — `flow_rate_m3h` attribute is `None` while the sensor initialises; `| round(1)` on `None` caused a Jinja2 `ValueError` that broke the entire card. Fixed with `| float(0) | round(1)`.

## [0.4.0] – Temperature handling, backwash protection, daily summary

### Added
- **Backwash protection** — a new optional `backwash_sensor_entity` (binary sensor) suspends all pump control while backwash is active. Runtime, volume, and mode-runtime accumulators are paused for the duration. The `backwash_active` flag is exposed on `SummerPumpStateSensor` and `DailySummarySensor`.
- **Daily summary sensor** (`sensor.smart_pool_daily_summary`) — tracks per-mode runtime hours (heat, filtration, winter normal/freeze/extreme), daily volume, target volume, and key state flags in a single richly-attributed sensor. Dashboard view included.

### Fixed
- **Pool temperature now only cached when pump is running.** Readings taken with the pump off are not representative of the whole pool (water at the probe is stagnant). `_last_pool_temp` is only updated when `pump_on = True`; the last pump-on reading is used as a fallback when the pump is off.
- **Outdoor temperature excluded from summer volume calculation when sensor is unavailable.** Previously the stale last-known value was silently used. Now a fresh `outdoor_temp_current` field is added to the snapshot; summer calculations use `outdoor_temp_factor = 1.0` when the sensor is currently unavailable. Winter freeze logic is unaffected (continues to use last-known value for safety).
- **`pool_temp_factor` formula corrected** — was `T / 20`, now `1.0 + 0.1 × (T − 20)`, giving exactly 1 turnover at 20 °C and 2 turnovers at 30 °C (clamped [0.5, 3.0]).

### Changed
- **Target volume decoupled from max runtime** — `_calculate_target_volume_m3` is now pure physics with no clamping. The min/max runtime envelope is enforced separately in `_evaluate_summer`, keeping the target volume as an accurate display of what is needed.
- **`TargetRuntimeSensor` returns `None` in summer mode** — the concept of a target runtime does not apply to volume-based summer scheduling. The sensor is now unavailable during summer.
- **Winter filtration speed simplified to a single setting** — the three per-slot speed level fields (`slot1/2/3_speed_level`) are replaced by one `winter_filtration_speed_level` setting applied equally to all three time-program slots. Default: Slow.

## [0.3.0] – Summer volume-based filtration

### Added
- **Volume-based summer mode** — replaces time-slot scheduling with direct pump control driven by a daily filtration volume target (m³).
- `ActualVolumeSensor` (`sensor.smart_pool_actual_volume`) — filtered volume today in m³.
- `TargetVolumeSensor` (`sensor.smart_pool_target_volume`) — dynamic daily target volume in m³.
- `SummerPumpStateSensor` (`sensor.smart_pool_summer_pump_state`) — current summer pump state: `heat` / `filtration` / `stopped` / `unknown`; exposes `flow_rate_m3h` and `volume_target_achieved` as attributes.
- Physical flow-rate constants: `FLOW_RATE_HIGH_M3H` (8.0), `FLOW_RATE_MEDIUM_M3H` (4.0), `FLOW_RATE_LOW_M3H` (2.0), `FLOW_RATE_HEAT_M3H` (2.0).
- Two configurable **mandatory pump windows** (default 09:00–09:30 and 19:00–19:30) that force filtration regardless of volume target.
- Configurable **volume hysteresis** (default 0.5 m³) prevents rapid pump cycling near the target boundary.
- Summer Filtration Progress markdown card on the dashboard.

### Changed
- Summer scheduler replaced by `_evaluate_summer()` + `_apply_summer_state()` — simpler, no slot plans.
  - Solar excess + heating enabled → `heat` mode (Medium display, Slow hardware at 2 m³/h).
  - Otherwise → `filtration` mode (Manual + Medium, 4 m³/h).
  - Volume target achieved + outside mandatory window → `stopped` (Manual + OFF).
- Volume and `volume_target_achieved` are now persisted to storage and restored on restart.
- `target_runtime_minutes` in summer mode now reflects the Medium-speed equivalent of the volume target.
- Day rollover resets `actual_volume_m3` and `volume_target_achieved` in addition to `actual_runtime_minutes`.
- Debug log for each pump tick now includes flow rate and cumulative volume.

### Notes
- Winter mode logic is **completely unchanged**.
- `CONF_SUMMER_PUMP_FLOW_M3H` is retained in config for backward compatibility but is unused in the summer path from this version onward.

## [0.2.8] – Controller update visibility

### Added
- `ControllerUpdateSensor` state is now the update status string (`running` / `success` / `failed` / `never`) rather than a raw timestamp, making it immediately readable on the dashboard.
- Controller Update Status markdown card added to the dashboard overview for at-a-glance visibility.

## [0.2.7] - 2026-05-20

### Fixed
- Pump mode no longer oscillates between `Auto` and `Heat` on every scheduler tick when summer heating is active. `pump_mode` is now managed in one place at the end of summer evaluation instead of being independently reset by both the interval plan writer and the heating check.
- When heating demand clears (pool temperature reaches target or solar becomes unavailable), pump is now explicitly reverted to `Auto` mode.
- Startup: removed redundant "heating toggle disabled → revert to Auto" pass at the top of summer evaluation (the unified end-of-evaluation management now covers all cases including toggle-off).
- Startup: select entity `async_added_to_hass` no longer blocks platform setup by awaiting the full scheduler evaluation; follow-up work is queued as a background task.
- Writes to configured controller entities that are missing or `unavailable` are now skipped with a clear integration log entry instead of propagating through the HA service layer.

## [0.2.6] - 2026-05-20

### Fixed
- `Season Mode` and `Summer Heating` selects now recover correctly after restart and no longer become unavailable when restored state is missing or invalid.

- Select entities now immediately republish a valid current option after restore and defensively reject invalid values.

### Added
- New controller update status tracking: running state, last update time, last result (`success`/`failed`), and update context are now exposed in the integration.

- Dashboard now shows the controller update status sensor for visibility into hardware update execution.

## [0.2.5] - 2026-05-20

### Fixed
- Summer mode with heating `OFF` no longer overestimates runtime from stale Heat/Slow state. Runtime sizing now uses a medium-flow baseline in this mode.

- Summer mode with heating `OFF` now forces pump mode back to `Auto` if the controller was left in `Heat`.

### Changed
- Dashboard overview now includes the `Summer Heating` entity so the heating toggle can be controlled directly from the UI.

## [0.2.4] - 2026-05-20

### Fixed
- Season selection now persists across Home Assistant restarts (`summer`/`winter` no longer resets to default on startup).

- Summer heating toggle state now persists across Home Assistant restarts.

### Changed
- Summer scheduling is now more strongly focused on daytime by anchoring the main runtime block to end at `19:30`.

- Summer slot speed policy now enforces `Slow` for the night slot and `Medium` for daytime focus slots.

## [0.2.3] - 2026-05-20

### Added
- Summer runtime formula now uses configurable pool/hydraulic inputs (volume, pump flow at high speed, cover reduction, bather load, min/max runtime) and setup fields were added for all inputs.

- Summer mode now supports speed-dependent effective flow (high=100%, medium=50%, slow=20%) and treats Heat mode as slow-flow operation for runtime calculation.

- New `Summer Heating` toggle (on/off) was added as a selectable entity to control whether summer heat-mode automation is allowed.

- Summer heating controls were added: solar excess sensor input, target water temperature (default `31.5`), and hysteresis (default `0.5`).

### Changed
- Summer planning now guarantees required runtime windows around `09:00-09:30` and `19:00-19:30`, while keeping circulation mostly daytime with short night runtime.

- In summer with heating `OFF`, plan adjustments remain in `Auto` mode and are limited to at most three checks per day (`09:05`, `13:05`, `17:05`) once pool temperature is valid.

- In summer with heating `OFF`, no slot rewrite is performed when the calculated total runtime delta is within ±30 minutes of the current planned runtime.

## [0.2.2] - 2026-05-20

### Fixed
- Freeze and extreme freeze modes now bypass normal daily slot planning entirely and switch straight to continuous manual operation.

- Continuous freeze protection now applies values sequentially using the verified write flow: pump mode first, then pump speed, then pump on.

- Pending interval-plan retries are cleared when freeze protection becomes active so delayed slot writes cannot override continuous manual operation.

- GitHub release publishing now maps `vX.Y.Z` tags to `[X.Y.Z]` changelog headings, so future releases include the matching changelog section automatically.

## [0.2.1] - 2026-05-20

### Fixed
- Pump mode is now set to **Manual** (not Auto) in both freeze and extreme freeze states, ensuring correct sequential order: mode → speed → switch. This ensures the pump runs as expected for freeze protection.

## [0.2.0] - 2026-05-20

### Changed
- **Sequential write logic completely restructured**: Pump mode is now applied first as a prerequisite before any other settings. All interval values are then applied strictly one-by-one (never parallel).

- **Pump mode has dedicated connectivity check phase**: After applying pump mode, the integration waits 30 seconds, then checks connectivity up to 3 times (with 60-second wait between retries). If all connectivity checks fail, the entire process stops and a notification is sent.

- **Other interval values use single connectivity check**: No retry loop like pump mode; if pool not connected, the write is skipped and the entire interval apply aborts.

- **Post-startup writes are now non-blocking**: Added `fail_fast_on_no_connectivity` mode that skips writes if pool not connected, ensuring startup never blocks on connectivity issues.

### Added
- **Data availability tracking**: The integration now checks that outdoor temperature is available before attempting any winter mode control. If data is unavailable on startup, the winter state displays `waiting_for_sensors`.

- **120-minute sensor timeout notifications**: When a crucial sensor (outdoor temperature) has been unavailable for 120+ minutes, a notification is sent to alert the user.

- **Immediate winter state publication**: Winter state changes are now immediately visible in Home Assistant (entities receive notification callbacks) instead of waiting for next coordinator update.

- **Persistent runtime tracking across restarts**: The timestamp of the last runtime calculation (`last_tick`) is now persisted along with accumulated runtime. On Home Assistant restart, runtime calculation continues from where it left off instead of resetting.

### Fixed
- **Actual runtime calculation**: Runtime now persists across HA restarts. Previously accumulated minutes were lost if HA restarted; now only the timestamp is needed to resume accurate tracking.

- **Datetime format in action logs**: Timestamps in action logs now display as `DD-MM-YYYY - HH:MM:SS` (e.g., `20-05-2026 - 07:36:24`) instead of ISO format for improved readability.

### Technical Details
- Startup fast intervals (5s verify, 10s retry) are still used during startup phase.
- Normal operation uses standard intervals (30s verify, 60s retry).
- 30-minute retry delay applies when interval apply fails completely.
- No hardware writes occur during planning-only startup pass; writes happen asynchronously afterward.

## [0.1.13] - 2026-05-19

### Changed
- Startup interval apply checks now use shorter delays (5s verify, 10s retry wait, 30s plan retry) to reduce integration startup blocking time when connectivity is not ready yet.

- Startup now runs in a planning-only pass (no hardware writes), then performs writes asynchronously after integration initialization is complete.

## [0.1.12] - 2026-05-19

### Fixed
- Time entity writes now support both `time.set_value` payload variants (`value` and `time`) for compatibility with stricter schemas.

- Interval apply failure attempts are now capped at `3/3` and no longer continue logging `4/3`, `5/3`, etc.

- Retry callback now awaits scheduler execution directly to avoid un-awaited coroutine warnings.

## [0.1.11] - 2026-05-19

### Fixed
- Actual runtime is now persisted and restored across Home Assistant restarts for the current day.

- Connectivity gating for writes now accepts common binary sensor states (`on/true/1`) in addition to `connected`.

## [0.1.10] - 2026-05-19

### Changed
- Interval settings are now applied one-by-one instead of in a batch.

- Per slot order is now: `to` time, `from` time, then slot speed.

- After each write, the integration waits 30 seconds and verifies the received value before continuing.

- If verification fails for a step, the integration waits 60 seconds and retries that same step once before aborting the sequence.

- Before each write attempt, the integration checks `binary_sensor.pool_connected` and only writes when its state is `connected`.

## [0.1.9] - 2026-05-19

### Changed
- Increased Smart Pool action history retention from 5 to 20 entries.

- Increased interval apply verification delay from 2 seconds to 15 seconds to better match controller state propagation.

## [0.1.8] - 2026-05-19

### Fixed
- Planned slots are now published immediately as the intended daily plan, even while apply verification/retries are still in progress.

## [0.1.7] - 2026-05-19

### Changed
- Timeslot writes are now dispatched as one batched scheduler action (concurrent service calls) instead of six sequential writes, reducing failures when the pool controller becomes temporarily unavailable after a slot update.

- Interval apply now includes all slot from/to times and configured slot pump speeds in the same batch, plus the main pump speed select.

- Added readback verification after interval writes; only values that are actually confirmed on entities are logged as `set`.

- If verification fails, the integration retries after 2 minutes. After 3 failed attempts, a notification is sent (when `notify_service` is configured).

## [0.1.6] - 2026-05-19

### Fixed
- **Filtration interval times were not being set**: `time.set_value` requires the parameter `value`, not `time`. The wrong key caused the service call to be silently ignored by Home Assistant.

- **Pump speed was never set in normal winter mode**: the scheduler now sets the main pump speed select to the slot-1 configured speed (default: Slow) whenever the daily plan is written, not only during freeze protection.

- Added try/except with `_LOGGER.error` around all service calls so failures are visible in the Home Assistant log instead of silently aborting the update.

- Normalized time value comparison (`HH:MM` vs `HH:MM:SS`) so the before-value check does not cause unnecessary repeat writes.

## [0.1.5] - 2026-05-19

### Added
- Optional **fallback outdoor temperature sensor** in setup (entities step).

  When the primary sensor becomes unavailable, the integration automatically reads from the fallback sensor instead.

- **Notification on sensor unavailability**: if a notify service is configured, a push notification is sent when the primary outdoor temperature sensor goes unavailable, stating whether a fallback is in use or the last known value is being held.

- A recovery notification is sent when the primary sensor comes back online.

## [0.1.4] - 2026-05-19

### Added
- Temperature hysteresis (1 °C buffer) prevents rapid mode-switching when the outdoor temperature hovers near a freeze threshold.

  A colder state is entered immediately when the temperature crosses a threshold downward.

  Returning to a warmer state only happens once the temperature has risen at least 1 °C **above** the threshold — so a reading of 2.1 °C does not immediately cancel a freeze-protection mode triggered at 1.9 °C.

## [0.1.3] - 2026-05-19

### Fixed
- Scheduler now verifies the actual slot entity values on every update tick.

  If the pool controller loses power and its time slots reset, the integration detects the mismatch and re-applies the correct slots within the next update interval (default 5 min) — no HA restart or midnight required.

## [0.1.2] - 2026-05-19

### Fixed
- Removed spurious `pump_switch → off` log entry: in Auto mode the pump controller manages on/off via timeslots, no direct switch write is needed.

- Eliminated duplicate `pump_mode Heat → Auto` log entry caused by setting Auto mode twice per cycle (once in plan step, once in state evaluation).

- Shifted daily slot anchors from daytime (08:00 / 13:00 / 18:00) to night-time (22:00 / 02:00 / 05:00) so the pump runs during the coldest hours in winter.

## [0.1.1] - 2026-05-19

### Fixed
- Speed level dropdown in setup (slot desired speed) now shows `Slow/Medium/High` instead of `low/medium/high`.

- Dashboard "Last 5 Actions" card now renders each entry on its own line with proper line breaks.

## [0.1.0] - 2026-05-19

### Added
- Integration can now be reconfigured after initial setup via the "Configure" button in Home Assistant.

  All three setup steps (entities, settings, hardware option values) are accessible again to correct any value.

  Changes take effect immediately — the integration reloads automatically.

## [0.0.9] - 2026-05-19

### Fixed
- Changed default pump speed option values from `low/medium/high` to `Slow/Medium/High` to match hardware labels.

## [0.0.8] - 2026-05-19

### Changed
- Added setup fields for per-interval speed handling:

  - Optional speed select entities for slot 1/2/3 (`slot*_speed_select_entity`)

  - Desired speed level for each slot (`slot*_speed_level`)

- Daily plan application now also applies interval speed settings when slot speed entities are configured.

### Fixed
- Added optional `pump_running_sensor_entity` in setup to track actual runtime using a real running-status source instead of relying only on pump switch state.

- Improved state parsing (supports decimal comma values and additional ON-state tokens like `running`, `active`, `filtering`).

- Temperature handling now caches last valid values; `unknown/unavailable` no longer force temperature to `0.0`.

- Scheduler now enforces auto mode when applying normal daily plans.

## [0.0.7] - 2026-05-19

### Fixed
- Winter evaluation now runs immediately on integration startup, so `winter_state`, target runtime, and planned slots are populated without waiting for the first interval tick.

- Switching season to winter now triggers immediate schedule recalculation.

- Daily slot planning is recalculated on startup/winter-switch and logged as an action (`plan -> daily_slots`).

- Target runtime now always reflects configured winter minimum runtime.

- Pump runtime tracking now accepts additional ON-like pump states (`on`, `true`, `1`, `running`).

- Outdoor temperature `unknown/unavailable` no longer defaults to `0` and false-freeze behavior; state remains `unknown` until valid data arrives.

## [0.0.6] - 2026-05-19

### Changed
- Added setup helper descriptions for all configuration fields so users can select the correct entities and option values.

- Included clear explanations for key fields such as `pump_switch_entity` (main pump ON/OFF control), mode/speed selects, temperature sensors, and slot time entities.

- Added descriptions for winter settings and hardware option text mapping fields.

## [0.0.5] - 2026-05-19

### Fixed
- Added root [README.md](README.md) so HACS repository validation has standard project metadata.

- Restored [hacs.json](hacs.json) with explicit `domains: ["smart_pool_pump"]` and `content_in_root: false`.

- Updated integration manifest name to `Smart Pool Pump` and bumped version to `0.0.5`.

## [0.0.4] - 2026-05-19

### Fixed
- Removed [hacs.json](hacs.json) to avoid domain-resolution issues in HACS and rely on the standard integration layout scan (`custom_components/smart_pool_pump/manifest.json`).

- Bumped integration version to `0.0.4`.

## [0.0.3] - 2026-05-19

### Fixed
- Fixed HACS metadata parsing by changing [hacs.json](hacs.json) to use `domain: smart_pool_pump`.

- Bumped integration version to `0.0.3`.

## [0.0.2] - 2026-05-19

### Fixed
- Restored compatibility with existing HACS setup by renaming integration folder and domain back to `smart_pool_pump`.

- Added [hacs.json](hacs.json) for explicit HACS metadata.

## [0.0.1] - 2026-05-19

### Added
- Initial Smart Pool Pump integration scaffold with config flow, scheduler, sensors, services, and dashboard.
