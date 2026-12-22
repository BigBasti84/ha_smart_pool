# Handoff

Shared between Claude Code (code changes and releases) and Claude Cowork (installs updates, maintains dashboards).

## Last release

- Integration: Smart Pool Pump (`smart_pool_pump`)
- Version: v1.2.0
- Released: 2026-12-22
- Changes and entity changes: `CHANGELOG.md` → `## [1.2.0]` → "Dashboard notes"
- Home Assistant update entity: `update.smart_pool_pump_update`
- Tests: 245 green locally (Python 3.9 venv, pytest), 19 new.
- Previous release v1.1.1 Installed in HA (2026-12-22 04:46): OK (details in git history of this file).

## Code requests

<!--
Process:
1. Claude chat writes a request here when a change needs integration code
   (one numbered entry: date, what, why, acceptance criteria). If the change
   is for a dashboard, add a "Dashboard:" line with the dashboard (url_path),
   the view, and the card to add or change (card type, entities, position).
2. A file trigger on the Mac starts Claude Code about one minute after this
   file changes (plus an hourly check) and picks up open requests.
3. Claude Code implements, releases (CLAUDE.md procedure, CHANGELOG with
   "Dashboard notes"), updates "Last release", and moves the request to
   "Done" with the version.
4. The same Claude Code run installs the release via HACS, restarts HA,
   verifies the Dashboard notes entities and applies each request's
   "Dashboard:" change. Claude chat only steps in for problems or
   dashboard work without a code change.
-->

_No open requests._

## Dashboard requests

<!--
Cowork: add a request here only when a dashboard needs something the integration
does not provide (new entity, attribute or service). One bullet per request, with
the date and what the card needs.
Claude Code: when a release delivers a request, move it to "Done" with the version.
-->

_No open requests._

## Done

Older entries: `HANDOFF-archive.md`.

23. **2026-12-22: Show the savings of the price-optimised plan (today, month, total)** — Done in v1.2.0. Released 2026-12-22: new module `savings.py`, slot prices stored with the plan. Two cases the request did not name are also not counted: test mode (the pool does not follow the plan) and pump modes other than `auto`. Install result under "Last release".
   - What (requested by the user in chat): measured savings against the fixed schedule, added up over time. `saving_ct_estimate` in `price_plan` stays as it is (a forecast for one plan day, never added up).
     1. New sensors, unit EUR, device class `monetary`, state class `total` (a day can be negative), usable in long-term statistics:
        - `sensor.smart_pool_price_savings_today` (resets at local midnight)
        - `sensor.smart_pool_price_savings_month` (resets on the 1st)
        - `sensor.smart_pool_price_savings_total` (since the start; attribute `since`)
     2. Calculation per evaluation interval while the pump runs, from the measured pump power (`CONF_PUMP_POWER_SENSOR`):
        - Run inside a block of the day's price plan: energy (kWh) × (`fixed_avg_price_ct` − effective price of the current 15-min slot).
        - Unplanned run in `auto` outside the blocks: energy × effective slot price is **subtracted** (e.g. the 34 min on 2026-12-22 after the lost schedule).
        - Not counted at all: frost, manual hold, PV heating (mode heat), switch off, source `fallback`, pump power unavailable. Minutes missed during a restart are not estimated.
     3. Effective prices as in the plan (Tibber 15-min price, forecast PV slots = 0 ct). Store the day's effective slot prices with the plan, so the calculation survives a restart. A stored plan without slot prices is not counted.
     4. Attributes on `_today`: `energy_kwh`, `paid_avg_ct`, `fixed_avg_ct`, `unplanned_cost_ct`. On `_total`: `since`, `days_counted`, and `history` with the last 30 days (day, saving in ct, kWh).
     5. Totals are stored and survive restarts and updates. No backfill of earlier days; counting starts with the first plan that has slot prices.
   - Why: The user wants to see what the price optimisation really saves. Adding up the estimate would overstate it: on frost days the pump runs continuously and the plan saves nothing (since 2026-12-18 the status was `frost` for more than half of the time).
   - Unchanged: all pump decisions, schedules and writes. This is reporting only.
   - Done when: unit tests cover a normal planned day, a day with frost in part of a block, an unplanned run (subtracted), fallback day (0), restart in the middle of a block, midnight and month change. `docs/LOGIC.md` (with the note that PV slots count as 0 ct, so lost feed-in payment is not included) and CHANGELOG "Dashboard notes" updated; released, installed and "Last release" says "Installed in HA (...): OK".
   - Dashboard: smart-pool / Übersicht and zuhause-app / Pool, directly below the existing "Preisplan" line: markdown line "Ersparnis: heute x ct · Monat y € · gesamt z € (seit <date>)" from the three sensors. On smart-pool also a statistics graph card (bar, period day, 30 days, stat type `change`) of `sensor.smart_pool_price_savings_total`, title "Ersparnis pro Tag".
   - Dashboard: pending

22. **2026-12-22: Recover faster and completely when the pool loses its schedule after a write** – release v1.1.1 — Done in v1.1.1. Released 2026-12-22: `PendingVerify.others` remembers the schedule times a batch did not write; a change of one of them during the verification logs `schedule_lost` once per batch (all 6 reported times with seconds). On a revert, if an untouched interval changed or the pool schedule is invalid, `_reapply_complete` writes the complete planned schedule (times that differ from `Decision.pool_slots`, which `decide` assigns fresh from the current pool values; safe order; then differing speeds) and the batch verifies all 6 times (not in frost, manual hold or with an unavailable schedule entity). `_write_schedule(..., full)` replaces a partial write that has no safe order or would leave an invalid schedule by the complete schedule; plain order only for the complete schedule. New option `retry_delay_invalid_minutes` (5): `RetryBackoff.failed(..., fast=True)` for the first failed `schedule` attempt when the pool schedule is invalid afterwards; decided here: later retries keep 30 × 2, × 4 (60, 120 min), not 5 × 2. 226 tests (7 new: incident sequence → complete re-apply and 6 times verified; invalid schedule → complete re-apply; valid partial revert → batch only as before; stale snapshot within settle → no extra write; partial without safe order → complete; retry 5 vs 30 min; backoff unit test). `docs/LOGIC.md` updated. Root cause: not found; neither the integration code nor `aioaquarite` was analysed for it in this run (the request only limits the effect). Not covered (outside the request): a batch whose own values verify while an untouched interval is lost still counts as verified (only `schedule_lost` is logged); the next evaluation then repairs only if the schedule is invalid or a rewrite is due. Install result under "Last release".
   - What (seen live 2026-12-22, requested by the user in chat):
     1. **Repair the whole schedule, not only the failed batch.** When a revert is found, compare all 6 interval times with the plan again. If any interval outside the batch changed too, or the pool schedule is invalid, write the complete planned schedule (all slots that differ, slot assignment and safe order computed fresh from the current pool values) and verify all 6 times. Do not re-apply a subset that cannot give a valid schedule.
     2. **No unsafe "plain order" for a partial re-apply.** If `plan_schedule_writes` finds no order for the subset, plan the complete schedule instead. Plain order stays only as the last resort for the complete schedule.
     3. **Faster first retry while the schedule on the pool is invalid.** New option `retry_delay_invalid_minutes`, default 5: used instead of `retry_delay_minutes` (30) for the first retry of kind `schedule` when `schedule_problems` is not empty after the failed attempt. Later retries double as today; `retry_max_attempts` is unchanged. A failed write that leaves a valid schedule keeps the 30 min.
     4. **Log it.** New decision log action `schedule_lost` when interval times that were not written change during a verification, with the reported values of all 6 times (including seconds, e.g. 18:12:16).
   - Why: The 00:05 price plan write for 2026-12-22 used a write order without overlaps (`2_ende=13:01 → 2_start=13:00 → 1_ende=13:00 → 1_start=09:45`), so the write order was not the visible cause. Sequence:
     - Before: 1 = 00:30-01:15, 2 = 10:30-13:00, 3 = 23:00-23:45. Writes 00:05:05 to 00:05:12.
     - 00:05:18: interval 3, which was **not** written, changed to 00:00:01-00:00:01. 00:05:35 to 00:05:42: 2 read 00:00:00-18:12:16, 1 read 00:00:00-00:00:00. None of these values was ever written by the integration.
     - 00:08:56: revert detected; the re-apply wrote only `1_ende` and `1_start`, in "plain order". Intervals 2 and 3 stayed wrong.
     - 00:09:04: pump started in mode `auto`. 00:12:56: attempt failed, next attempt 00:42.
     - 00:42:56 to 00:43:08: repair write of all 6 times, pump off 00:43:06, verified 00:45:56. The pump ran about 34 min outside the plan.
     - Similar resets to 00:00:00 after writes are in the recorder on 2026-12-13 (10:34 to 10:46) and 2026-12-20 (11:13).
     - The root cause on the pool/cloud side is not known. This request limits the effect; it does not claim to prevent the reset. If the code or `aioaquarite` shows a cause, note it in "Done".
   - Unchanged: frost protection, manual hold, the settle time (180 s, stale snapshots must not trigger a repair early), price plan rules. No pump switching outside the existing logic.
   - Done when: unit test with the sequence above (untouched interval 3 lost, 2 = 00:00:00-18:12:16) → the re-apply covers the complete schedule and all 6 times are verified. Unit test: failed attempt with an invalid schedule → next attempt after 5 min; with a valid schedule → 30 min. Unit test: a stale snapshot that corrects itself within the settle time → no extra write. Existing tests green; `docs/LOGIC.md` and CHANGELOG updated; released, installed and "Last release" says "Installed in HA (...): OK".

21. **2026-12-18: Price-optimised schedule (Tibber + PV forecast)** – release v1.1.0 — Done in v1.1.0. Released 2026-12-18: pure planner `price_plan.py` (exact optimum on 15-min slots), `pricing.py` (Tibber prices, Forecast.Solar, stored plans, background task), new options step "Price optimization", 219 tests (30 new); `docs/LOGIC.md` updated. Details decided here: prices missing until 00:25 → fixed schedule for the day; a day without a plan made in advance (installation day, season change) uses the fixed schedule; `saving_ct_estimate` uses the last measured running pump power. Install result under "Last release".
   - What: New switch `switch.smart_pool_price_optimization` (default on, restored). When on and the pool is not in frost protection or manual hold, the daily schedule (summer and winter) is planned by price instead of the fixed block times:
     - Prices: `tibber.get_prices` (15-min prices, response data) for the plan day. Plan day D is computed as soon as D's prices exist (usually ~13:00 on D-1) and written once shortly after midnight (00:05; first block not before 00:30). This is the day's one allowed structure rewrite. No prices → the existing fixed plan for that season (logged, the status `reason` names it).
     - PV: Forecast.Solar hourly forecast (energy platform of the configured forecast_solar entry). Slots whose forecast power ≥ option `pv_free_power_w` (default 1000 W) count as 0 ct/kWh.
     - Runtime unchanged: summer target_runtime (incl. min/max), winter runtime. Pool rules unchanged: max 3 intervals, none across midnight, 1-min fillers.
     - Shape: 2–3 blocks, each ≥ option `price_min_block_minutes` (45). Gap ≤ option `price_max_gap_hours` (10 h): in winter between all blocks incl. around midnight; in summer only between blocks inside the day window (the night pause does not count). Within that, choose the cheapest 15-min slots.
     - Summer: all blocks lie inside a day window, options `summer_window_start` (08:00) and `summer_window_end` (20:00); no runtime is moved into the night (the pool is used during the day). Refill windows stay fixed blocks (window 2 always); the remaining runtime goes to the cheapest slots / PV slots inside the window (blocks may extend a refill window or use a free interval). If the target runtime does not fit the window, the window is filled completely and the reason names the shortfall.
     - Winter: whole day allowed.
     - Unchanged: frost protection (priority 1), manual hold, PV heating (mode heat), max runtime, interval speeds per season.
     - Status attributes: `active_schedule`/`planned_schedule` keep the "HH:MM-HH:MM" format (sensor.display_alarmstufe parses it). New attribute `price_plan`: {day, source: tibber|tibber+pv|fallback, avg_price_ct, fixed_avg_price_ct, saving_ct_estimate, pv_slots, blocks}. The `reason` names the price plan or the fallback.
     - Decision log entry when a price plan is computed and when it is written.
   - Why: Outside frost protection the exact run times do not matter. Running in the cheapest Tibber hours and in PV surplus lowers cost without changing the runtime, while 2–3 blocks keep filtration and salt electrolysis (`sensor.pool_elektrolyse`) spread over the day.
   - Done when: tests cover summer with refill windows and the 08:00–20:00 window (never a summer block outside it; target runtime longer than the window), winter, PV slots, missing prices (fallback), midnight split and the 45-min/10-h rules. In HA, with the switch on, `price_plan` shows the next day's blocks after ~13:00 and the pool holds that schedule after midnight. With the switch off, or in frost, the existing behaviour is unchanged.
   - Dashboard: smart-pool / Pool / tile `switch.smart_pool_price_optimization` next to the season select + markdown line "Preisplan: <blocks> · Ø x ct (fest y ct)" from `sensor.smart_pool_status` attribute `price_plan`; zuhause-app / Pool / same switch tile + line. (Wall display pool tab: done by chat 5 after the release.)
     Dashboard: done (2026-12-18 23:45, smart-pool/uebersicht, backup smart-pool-20261218-2340.json; zuhause-app/pool, backup zuhause-app-20261218-2340.json). smart-pool has no view "Pool"; the season select is in "Übersicht", so the cards are there.

20. **2026-12-13: No frost entry from the fallback outdoor sensor alone during startup – release v1.0.12** — Done in v1.0.12. Released 2026-12-13: new option `startup_grace_minutes` (default 3, winter step); after an HA start (controller set up before HA was running, `_startup_at`) `pool_state._frost_entry_wait_s` gives the seconds left while the outdoor value comes only from the fallback sensor; `logic.decide` then does not raise the frost level (none → frost, frost → extreme), status `waiting_unavailable`, no writes, `reason` "startup: waiting for primary outdoor source, N s (…)". Primary source back → decided on it; grace over → fallback as before. Restored frost kept; no source at all still frost; integration reload while HA runs has no grace. 189 tests (8 new incl. the 13:42 sequence); `docs/LOGIC.md` updated. Install result under "Last release".
   - What: During HA startup (before `EVENT_HOMEASSISTANT_STARTED`, or while the primary outdoor sources `sensor.weather_station_netatmo_outdoor_temperatur` and `weather.forecast_home` are still unavailable after a start), do not enter frost based only on the fallback sensor (`sensor.thermometer_garage_temperatur` with offset). Wait up to a startup grace period (new option, default 3 min, winter/sources step) for a primary source; if one becomes available, decide on it; if none comes back within the grace period, use the fallback as today. Outside startup, frost entry stays immediate (fallback included). An existing frost level from before the restart stays as it is (v1.0.10 rule unchanged).
   - Why (seen live 2026-12-13, approved by the user in chat): two HA restarts today caused false frost entries. 10:23:25 restart → frost, exit 10:34 (followed by ~15 min of reverted schedule writes, verified 10:50). 13:42:53 restart → Netatmo and forecast unavailable for ~2 s, garage 2.60 °C − 1.5 = 1.1 °C < 2.0 → `frost`, `select.pool_pumpenmodus` → manual; 2 s later Netatmo 4.7 °C, then the 10-min exit wait. The user got a "Frostschutz" warning on the dashboard at 4.7 °C outside. v1.0.10 only blocked the frost *exit* during startup, not the entry.
   - Acceptance: unit test for the 13:42 sequence (status `winter_normal`, restart, only the fallback available at 1.1 °C, Netatmo 4.7 °C after 2 s) → no frost entry, no write, status goes back to `winter_normal` via `waiting_unavailable`. Unit test: only the fallback available for the whole grace period at < 2.0 °C → frost after the grace period. Unit test: frost before restart + fallback only → frost kept (existing rule). `reason` names the wait during the grace period (e.g. "startup: waiting for primary outdoor source, N s"). Existing tests stay green; `docs/LOGIC.md` updated.

17. **2026-12-11: Delayed frost exit, offset on the fallback outdoor sensor, no frost exit during startup – release v1.0.10** — Done in v1.0.10. Released 2026-12-11: `logic.frost_level_delayed` lowers a frost level one step only after the exit condition held without interruption for `frost_exit_delay_minutes` (default 10, winter step; start stored as `frost_exit_since`, `reason` shows "frost exit in N min"); `logic.apply_fallback_offset` subtracts `outdoor_fallback_offset_c` (default 1.5, sources step) only when the fallback sensor is the source (`outdoor_temp` = corrected value, `reason` names raw value and offset); no exit and no wait start before `EVENT_HOMEASSISTANT_STARTED` or while the pool control entities are unavailable (implemented as `_started and pool_available`, the condition behind `waiting_unavailable`); entry stays immediate. Additional, same rule: with no valid outdoor source a previous `extreme` level is kept (before: lowered to frost at once). 121 unit tests incl. the live sequence; `docs/LOGIC.md` updated; install result under "Last release".
   - What: Frost protection hardening, approved by the user 2026-12-11 19:00 (project doc "integrationen-review-2026-12-11", P8).
     **Seen live today:** HA restart for smart_kwl v0.6.2 at ~19:00. Before the restart the status was `frost` (Netatmo 1.9 °C). At startup the Netatmo sensor (`sensor.weather_station_netatmo_outdoor_temperatur`) was not loaded yet, so the fallback `sensor.thermometer_garage_temperatur` (3.01 °C, the garage is warmer than outside) was used; 3.01 ≥ frost temp 2.0 + hysteresis 1.0 → frost level dropped to none while the status was still `waiting_unavailable` (no log entry, the status did not change). At 19:01:43 Netatmo came back with 2.0 °C – with the hysteresis the integration should still be in frost (2.0 < 3.0), but the level was already `none`, so 2.0 (not < 2.0) gave `winter_normal`, and at 19:02:10 it wrote `select.pool_pumpenmodus → auto` (verified 19:05:31). Frost protection ended about 1 °C too early. The same thing happened briefly at the 18:47 start (3.1 °C from a fallback for 11 s).
     1. **Delayed frost exit.** Lower the frost level (frost → none, extreme → frost) only when the exit condition (outdoor ≥ threshold + hysteresis) has been met without interruption for N minutes. New option in the options flow `frost_exit_delay_minutes`, default 10. The timer restarts as soon as the value falls below the exit threshold again. Store the start of the waiting time so a restart does not shorten it. Frost ENTRY stays immediate. The `reason` text shows the running wait ("frost exit in 7 min").
     2. **Offset on the fallback sensor.** When `pick_outdoor_source` chooses `CONF_OUTDOOR_TEMP_FALLBACK_SENSOR`, subtract an offset before all frost decisions. New option `outdoor_fallback_offset_c`, default 1.5. Not applied to the main sensor (Netatmo) and not to `weather.forecast_home`. The `outdoor_temp` attribute shows the value actually used (corrected); `reason`/log name the raw value and the offset; `outdoor_source` unchanged.
     3. **No frost exit during startup.** Never lower a restored frost level before `EVENT_HOMEASSISTANT_STARTED` or while the status is `waiting_unavailable`; the restored level stays until a normal evaluation decides (with rule 1). Frost entry is still possible at any time.
     4. Unit tests for 1–3 (including the sequence above: restored `frost`, fallback 3.01 during startup, then main sensor 2.0 → stays `frost`), update `docs/LOGIC.md`. No new, renamed or removed entities; existing config entries get the defaults.
   - Why: The fallback sensor reads warmer than outside and the main sensor is often not loaded during HA startup; together with an immediate exit this ends frost protection too early (seen today 19:01–19:02).
   - Done when: v1.0.10 released and installed via Marketplace, HA restarted once, "Last release" says "Installed in HA (...): OK"; unit tests green; CHANGELOG Dashboard notes: "No new, renamed or removed entities." plus the two new options; after the restart no frost exit and no `winter_normal` caused by the fallback sensor during startup; if the outdoor temperature is below 2.0 °C at install time the status is `frost`, otherwise note the current values. Test mode stays **off**, detailed log stays **on**.

18. **2026-12-11: Controller tests, then split controller.py into modules (structure only) – release v1.0.11** — Done in v1.0.11. Released 2026-12-11: controller tests on stubbed HA first (commit 68866e5, 181 tests green against the 1.0.10 controller), then `controller.py` 1,277 → 453 lines; parts moved unchanged into `pool_state.py`, `writer.py`, `verification.py`, `manual.py`, `notifications.py`, `status.py`, `util.py` (mixins of `SmartPoolController`); `_async_evaluate`, `_apply`, `_verify` broken into named steps, no controller method over 60 lines; 181 tests green after the split without test changes; logger name and store format unchanged; `docs/LOGIC.md` and `README.md` updated (`CLAUDE.md` names no code files besides manifest). Install result under "Last release".
   - What: Structure change from the chat review (project doc "integrationen-review-2026-12-11", item P6), approved by the user 2026-12-11 18:14. No functional change.
     1. **Tests first.** Add tests for the controller paths that are not covered yet: one evaluation run (decision → writes → status attributes), `_apply` (batch order, schedule write order, own-write marking), `_verify` (verified / reverted / re-apply / backoff), manual-change detection (`_on_hw_change` with own vs. foreign context, revert during verification, mode in flight), notifications (`_notify`/`_resolve` once per key), frost override and the v1.0.10 startup/exit rules. Use a mocked `hass` or HA-free helpers, whichever fits the existing test setup. All tests must pass against the current code BEFORE the split.
     2. **Then split `controller.py`** (about 1,200 lines; `_async_evaluate` ~106, `_verify` ~92, `_apply` ~81 lines) into focused modules, for example: writing + verification, notifications, manual-change handling, status attributes/publishing, while `SmartPoolController` keeps the lifecycle (setup/unload, triggers, store) and wires the parts together. Long methods are broken into smaller named steps.
     3. Strictly identical behaviour: same decisions, writes, timings, log entries and texts, notifications, entity IDs, states, attributes, services, config/options and store format (no store migration). Keep `logic.py`/`tracking.py` as they are unless code moves there naturally.
     4. Update `docs/LOGIC.md` / `CLAUDE.md` where they name files or functions.
   - Why: The controller is the largest and least tested part; smaller modules with tests make future changes safer.
   - Done when: v1.0.11 released and installed via Marketplace, HA restarted once, "Last release" says "Installed in HA (...): OK"; all tests green (including the new controller tests, written before the split); `controller.py` clearly smaller, no method over ~60 lines; CHANGELOG Dashboard notes: "No new, renamed or removed entities."; after the restart status, decision log (entries kept), runtime and pump verification look as before. Test mode stays **off**, detailed log stays **on**.

19. **2026-12-12: Token-saving rules in CLAUDE.md, archive old Done entries (no release)** — Done 2026-12-12, no release (on `main`, no tag, no version bump, no HACS install, no HA restart). `CLAUDE.md` has a new "Token usage" section (19 lines). Done entries 1–16 moved unchanged to `HANDOFF-archive.md`; "Done" keeps the newest 3 entries (this one included). New size of `HANDOFF.md`: 10795 bytes.
