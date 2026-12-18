# Handoff

Shared between Claude Code (code changes and releases) and Claude Cowork (installs updates, maintains dashboards).

## Last release

- Integration: Smart Pool Pump (`smart_pool_pump`)
- Version: v1.1.0
- Released: 2026-12-18
- Changes and entity changes: `CHANGELOG.md` → `## [1.1.0]` → "Dashboard notes"
- Home Assistant update entity: `update.smart_pool_pump_update`
- Installed in HA (2026-12-18 23:45): OK – installed_version v1.1.0, one restart (23:42, HA back, recorder run 23:43:06). Release and Validate workflows green (219 tests; Release run https://github.com/BigBasti84/ha_smart_pool/actions/runs/50403565660). No system log entries from smart_pool_pump. `switch.smart_pool_price_optimization` on; `sensor.smart_pool_status` attribute `price_plan` at 23:43:38: 2026-12-19, `tibber+pv`, 00:30-01:15, 10:30-13:00, 23:00-23:45, avg 12.73 ct (fixed 32.58 ct), 10 PV slots. Status `frost` before and after the restart (Netatmo -1.7 °C), pump confirmed running (224 W), `select.pool_pumpenmodus` manual, test mode off. **Not observed live:** writing a price plan to the pool. During frost no schedule is written, so the pool keeps 01:00-02:30, 04:30-06:00, 13:00-14:00 until frost ends; the plan of that day is then written (log action `price_plan_written`). 2026-12-18 itself shows `price_plan_fallback` in the log, as expected on the installation day.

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
