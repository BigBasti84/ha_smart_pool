# Smart Pool Pump – code review (2026-12-09)

Scope: `custom_components/smart_pool_pump/` at v0.5.2 on `main`. Goal: optimize code and performance with the same functionality.
No version bump, no release. Entity IDs, unique_ids, names, states, dashboard attributes, config entry data and stored data are unchanged.

> **⚠ DECISION NEEDED (most important finding): the winter logic, including freeze protection, never runs.** See D1.
> It was not fixed in this review because fixing it turns on pump control that has been inactive since May 2026.

## (a) Fixes made

| # | File / function | What changed | Why |
|---|---|---|---|
| A1 | `scheduler.py` `_build_interval_targets` | Removed references to `CONF_SLOT1/2/3_SPEED_LEVEL`. These constants were deleted in commit 8a28cb0 ("replace per-slot winter speed settings with single setting") but were still used here. The main pump speed for winter now reads `CONF_WINTER_FILTRATION_SPEED_LEVEL`, as that refactor intended. The unused tuple columns were removed. | **Bug:** a `NameError` on every call. Winter slot planning (`_ensure_daily_plan` with writes allowed) would crash every tick. Right now this path is never reached because of D1, so the fix has no effect until D1 is decided. |
| A2 | `scheduler.py` | Removed dead code: the first `_calculate_target_runtime_minutes` (shadowed by a second definition with the same name further down the class), `_apply_summer_heat_mode`, `_summer_due_check_index`, `_set_time_entity`, and the unused `_summer_check_day`, `_summer_checks_done`, `_SUMMER_CHECK_*` items. | None of them was called anywhere (checked with grep). About 120 lines less. |
| A3 | `scheduler.py` `_set_switch` | The service call is now wrapped in `try/except`, logs an error and returns `False`, exactly like `_set_select`. | Before, a failing `homeassistant.turn_on/off` (pump controller offline) raised out of `_evaluate`, aborting the rest of the tick. That included the heating-boolean sync and the action log entry, without a clear log line. |
| A4 | `sensor.py` `ActionLogSensor` | `_unrecorded_attributes = {"entries"}`. | The 50-entry action log was written to the recorder database on every change (many times per tick). The admin view shows it live, so nothing visible changes. |

Checked: `python3 -m py_compile` on every module, plus a scan for undefined names (none left; before A1 there were three).

## (b) Suggestions not implemented

| # | Where | Suggestion | Benefit | Risk |
|---|---|---|---|---|
| B1 | `coordinator.py` `_collect_snapshot` | Put `"outdoor_temp_available": outdoor_temp_available` back into the snapshot (see D1). | Winter logic and freeze protection work again. | Pump control in winter starts again. Test mode is currently ON in HA, so only `would_set` entries would be logged until test mode is switched off. |
| B2 | `coordinator.py` `notify_listeners` | `async_set_updated_data(self.data)` is called for every action log entry, every controller-update mark and every state change. Each call rewrites all 15 entities **and resets the 1-minute coordinator poll timer**. Use `async_update_listeners()` instead (no timer reset), and/or notify once at the end of a tick. | Far fewer state writes per tick, and polling stays on schedule. | Low; it is a timing change only. |
| B3 | `scheduler.py` `_evaluate_body` | `await coordinator.async_request_refresh()` is debounced (10 s cooldown), so the scheduler may decide on data up to 10 s old. Use `await coordinator.async_refresh()` for a guaranteed fresh snapshot. | Decisions use current data. | Low. |
| B4 | `scheduler.py` `_evaluate` | The `_evaluating` guard silently drops overlapping calls. An evaluation can take minutes (connectivity waits of 30–60 s per write), so a season switch, "Force Check" or the post-start pass during that time is ignored until the next 5-minute tick. Better: remember that a re-run was requested and run once more at the end. | User actions are never lost. | Low. |
| B5 | `sensor.py` Outdoor/Pool temperature | Unit `"degC"` is not a Home Assistant unit. Use `UnitOfTemperature.CELSIUS` with `device_class=temperature`, `state_class=measurement`. | Correct unit display and statistics. | Statistics unit change; HA will ask to fix it. |
| B6 | `coordinator.py` / `scheduler.py` | Uses both naive `datetime.now()` (system time zone) and `dt_util.now()` (HA time zone) for the day reset, logs and the stored `runtime_date`. Use `dt_util.now()` everywhere. | No wrong midnight reset if the container and HA time zones differ. | Stored `last_tick_iso` format changes (aware vs naive), so it needs care when loading. |
| B7 | `scheduler.py` | The summer slot planning code is unreachable since summer became volume-based: `_build_summer_slots`, `_calculate_summer_runtime_minutes`, `_effective_pump_flow_m3h`, `_plan_total_minutes`, the summer branches in `_ensure_daily_plan`/`_build_interval_targets`, and `_SUMMER_RUNTIME_TOLERANCE_MIN`. `_ensure_daily_plan` is only called in winter "normal". It can be removed in the cleanup release. | About 150 more lines gone. | None functionally. Not removed now because it sits inside the winter path that is being decided in D1. |
| B8 | `scheduler.py` `_POOL_CONNECTIVITY_ENTITY_ID` | `binary_sensor.pool_connected` is hard-coded. Make it a config option or derive it from the device. | Portability. | Config flow change. |
| B9 | `const.py` / config flow | Options that are stored but never used: `backwash_sensor_entity` (`CONF_BACKWASH_SENSOR`) and `summer_day_end_hour` (`CONF_SUMMER_DAY_END_HOUR`). Remove them from the flow, or implement them. | A less confusing setup form. | None. |
| B10 | `sensor.py` / `binary_sensor.py` / `select.py` / `button.py` | unique_ids are global (`smart_pool_*`), not tied to the config entry, so only one instance is possible. That is fine for now; just don't add a second entry. | — | Changing them would create new entities. |
| B11 | `select.py` | `SeasonModeSelect.__init__` and `async_added_to_hass` both default and restore the season. When added, each select (Summer Heating only in summer) starts `async_run_now(force_schedule=True)` **with writes allowed and without fail-fast**. The platforms are set up after the no-write startup pass, so this select-triggered run is the first one that writes. It runs before HA has fully started, while `__init__` explicitly waits for `EVENT_HOMEASSISTANT_STARTED` before writing. Because of the `_evaluating` guard, the intended post-startup pass (fail-fast) can then be dropped. Suggestion: don't start runs from `async_added_to_hass`; let the post-startup pass do it. | Startup behaves as documented. | Changes when the first write after a restart happens, so it should be tested. |

## (c) Entity scope – dashboard `wohnzimmer-display` (redone 2026-12-09)

`wohnzimmer-display` is the **only** consumer this scope is checked against. The dashboards `smart-pool` and `dashboard-luftungsanlage` are obsolete and are no reason to keep any entity, attribute or service.

How it was checked (read-only): the full dashboard config (config hash `fd3ea22c9da4f972`, 8 views, all cards are `custom:button-card` templates `homio_*`) plus the inline dashboard JS resources the templates call. The cards render through `window.HM.*`, defined in the inline resource "HM – shared logic for the Wohnzimmer wall dashboard" and extended by "HMR" (which overrides `HM.poolMini` and `HM.winter`). "HMK" (kids' dashboards), "HMA" (cars) and the football card have no Smart Pool references. Both `triggers_update` lists and the JS were searched for every entity ID and every attribute this integration creates.

Consumers on `wohnzimmer-display`:
- `HM.pool`: the `homio_pool_body` card on view `pool` ("Smart Pool" panel, "Rückspülung" panel).
- `homio_head_pool`: the Pool view header ("Sommerbetrieb/Winterbetrieb").
- `HM.poolMini` (HMR version): the pool tile next to the Wohnzimmer card, summer only – backwash badge at ≤ 2 days.
- `HM.alerts`: the notices list (`homio_hinweise`, `homio_meldungen_pop`) – "Rückspülung fällig" at ≤ 0 days.
- Pump status, mode, speed and filtration on the dashboard come from the pool controller's own entities (`select.pool_pumpenmodus`, `select.pool_pumpendrehzahl`, `switch.pool_filtration_2`, `sensor.pool_pumpe_leistung`). The dashboard's winter/summer switch is `input_boolean.wintermodus`, **not** `select.smart_pool_season_mode`.

✔ = used, ✘ = not used, (✘) = read in JS but never displayed (dead variable). "trigger" = listed in a `triggers_update`.

| Entity | Used | Where / what is read |
|---|---|---|
| `select.smart_pool_season_mode` | ✔ | state only: `HM.pool` "Saison", `homio_head_pool` header; triggers. Display only, the dashboard never sets it |
| `select.smart_pool_summer_heating` | ✘ | |
| `sensor.smart_pool_actual_runtime` | ✔ | state: `HM.pool` "Laufzeit heute"; trigger |
| `sensor.smart_pool_backwash_reminder` – **state** (`due`/`ok`) | ✘ | the dashboard computes "due" itself from `days_remaining` |
| ↳ attribute `days_remaining` | ✔ | `HM.pool`, `HM.poolMini`, `HM.alerts`; triggers in 4 templates |
| ↳ attribute `interval_days` | ✔ | `HM.pool` (progress bar, "Intervall N Tage") |
| ↳ attribute `last_backwash_date` | ✔ | `HM.pool` ("zuletzt DD.MM.YYYY") |
| ↳ attribute `days_since_backwash` | ✘ | |
| `button.smart_pool_backwash_done` | ✔ | `HM.pool` "Erledigt" (`button.press`) |
| `sensor.smart_pool_winter_state` | (✘) | trigger in `homio_pool_body`; read into `ws` in `HM.pool` but never shown |
| `sensor.smart_pool_summer_pump_state` (+ attributes `flow_rate_m3h`, `volume_target_achieved`, `max_runtime_exceeded`, `device_mode`, `device_switch`, `max_runtime_minutes`) | (✘) | read into `ps` in `HM.pool` but never shown; no attribute is read |
| `sensor.smart_pool_target_runtime` | (✘) | read into `trt` in `HM.pool` but never shown |
| `sensor.smart_pool_actual_volume` | ✘ | |
| `sensor.smart_pool_target_volume` | ✘ | |
| `sensor.smart_pool_daily_summary` (+ 12 attributes) | ✘ | |
| `sensor.smart_pool_outdoor_temperature` | ✘ | the dashboard shows the Netatmo sensor directly |
| `sensor.smart_pool_pool_temperature` | ✘ | the dashboard shows `sensor.pool_temperatur` directly |
| `sensor.smart_pool_planned_slots` | ✘ | |
| `sensor.smart_pool_controller_update` (+ `last_at`, `last_result`, `context`) | ✘ | |
| `sensor.smart_pool_action_log` (+ `entries`) | ✘ | |
| `binary_sensor.smart_pool_test_mode` | ✘ | |
| `button.smart_pool_force_check` | ✘ | |

Services `smart_pool_pump.set_season_mode`, `recalculate_now`, `run_now`: not used by `wohnzimmer-display`.

Summary: 4 of 18 entities are really used (`select.smart_pool_season_mode` state, `sensor.smart_pool_actual_runtime` state, 3 attributes of `sensor.smart_pool_backwash_reminder`, `button.smart_pool_backwash_done`). 3 more are read in `HM.pool` but never displayed. None of the 3 services is used.

### Removal / simplification candidates (suggestions only, no changes made)

"Not on the dashboard" does not always mean "can be removed": some entities are **control inputs or the operator's only window into pump control**. They are marked "decision".

1. **Remove – pure display/statistics, unused:** `sensor.smart_pool_daily_summary` (duplicates `actual_runtime`/`actual_volume`/`target_volume`; also removes the per-mode minute counters in the coordinator), `sensor.smart_pool_outdoor_temperature` and `sensor.smart_pool_pool_temperature` (the dashboard reads the source sensors), `sensor.smart_pool_planned_slots`, `sensor.smart_pool_controller_update`. 5 entities.
2. **Remove or turn into attributes – volume sensors:** `sensor.smart_pool_actual_volume` and `sensor.smart_pool_target_volume` are unused, but the summer logic is volume-based. Either drop them as entities (the coordinator keeps the values internally) or keep one of them for statistics. Decision.
3. **Remove the dead dashboard reads (dashboard side):** `HM.pool` reads `sensor.smart_pool_winter_state`, `sensor.smart_pool_summer_pump_state` and `sensor.smart_pool_target_runtime` into variables that are never rendered, and `homio_pool_body` triggers on `winter_state`. Then the integration could drop `summer_pump_state` (with its 6 attributes) and `target_runtime`. **But:** `winter_state` is the only visible sign of D1 (`waiting_for_sensors`) and of freeze protection. Keep it until D1 is decided, and consider *showing* it on the Pool view instead (dashboard edit).
4. **`sensor.smart_pool_backwash_reminder`:** keep `days_remaining`, `interval_days`, `last_backwash_date`; drop `days_since_backwash`. The `due`/`ok` state could stay (cheap), or carry `days_remaining` as the state.
5. **Decision – control/diagnostic entities that are not on the dashboard:** `select.smart_pool_summer_heating` (turns solar heating on/off; without it this is only possible via the options flow), `binary_sensor.smart_pool_test_mode` (test mode is currently ON in HA; the dashboard does not show it), `button.smart_pool_force_check`, `sensor.smart_pool_action_log` (the only record of what the scheduler did). Removing them loses operator control or diagnostics; moving them to "diagnostic/config" entity categories (hidden from the default UI) is an alternative.
6. **`select.smart_pool_season_mode` vs. `input_boolean.wintermodus`:** the dashboard decides winter/summer from `input_boolean.wintermodus` and only *displays* the integration's season. If both are kept, they can disagree. Suggestion: one source of truth (e.g. an automation that sets the select from the boolean, or the dashboard reads the select). Decision.
7. **Services:** `set_season_mode` and `run_now` duplicate the season select and the Force Check button; `recalculate_now` only affects winter slot planning. All three are unused here. Remove them unless automations use them (not checked in this request).
8. **Bundled dashboard:** `custom_components/smart_pool_pump/dashboard/dashboard.yaml` is the old `smart-pool` layout. It is obsolete and can be removed from the repo.
9. **Logic simplifications (unchanged):** B2 (one notify per tick), B7 (remove summer slot code), B11 (no duplicate startup runs), and a single parsed-config object instead of reading `self.config.get(...)` with `float(...)`/`int(...)` dozens of times per tick.

Net effect if 1, 3 (without `winter_state`) and 4 are accepted: 7 fewer entities and 1 fewer attribute, with no visible change on `wohnzimmer-display`. A release with these removals needs "Dashboard notes" listing each removed entity and attribute.
The former item "View 0's markdown shows 'Max. Laufzeit/Tag'" is dropped: it referred to the obsolete `smart-pool` dashboard.

## (d) Logic gaps, contradictions and unclear behaviour

_Re-checked 2026-12-09 against `wohnzimmer-display`: none of D1–D12 depended on the old `smart-pool` dashboard, so they all still apply. What the Wohnzimmer dashboard changes: it does not show `winter_state`, test mode or the action log, so D1 (winter logic and freeze protection inactive) is **not visible anywhere** on the dashboard the household uses (see (c) item 3). D12 (backwash interval switches with the season) is visible on `wohnzimmer-display`: `days_remaining`/`interval_days` drive the "Rückspülung" panel, the summer tile badge and the "Rückspülung fällig" notice._

**D1 – Winter logic never runs (critical, needs a decision).** In commit a722b91 ("gate pool_temp cache on pump running…"), the key `outdoor_temp_available` was dropped from the coordinator snapshot. The variable is still computed, but it is never put into the dict. `_evaluate_body` reads `data.get("outdoor_temp_available", False)` and always returns early with `winter_state = waiting_for_sensors`.
Live check (2026-12-09 ~16:40): `sensor.smart_pool_winter_state = waiting_for_sensors`, while `sensor.smart_pool_outdoor_temperature = 1.5` °C (below the default freeze threshold of 2.0 °C). **Freeze protection, extreme-freeze protection and winter slot planning are all inactive.** The pump only runs whatever program the controller itself has.
Questions: (1) Should B1 be applied in the next release? (2) Should test mode stay ON (log only) at first? (3) Should A1's interpretation stand: the main pump speed in winter = the winter filtration speed?

**D2 – Mandatory windows vs. max runtime.** The docstring says mandatory windows (09:00–09:30, 19:00–19:30) "always force pump on". But `pump_should_run` requires `not max_runtime_exceeded` first, so once max runtime is reached the evening window is skipped. Which takes priority?

**D3 – Summer "filtration" uses Auto mode.** `_apply_summer_state("filtration")` sets mode **Auto** + Medium + switch on, and verify expects Auto. The comments say "Auto lets the controller run its own schedule", and the `_evaluate_summer` docstring says "Manual mode". In Auto, the pump probably only runs inside the controller's programmed time slots, which are the old winter/summer slots and are no longer written in summer. Volume is only counted while `pump_running` reports on, so the volume target may be reached late or not at all. Is Auto intended, or should it be Manual + on?

**D4 – Volume accounting uses the planned flow rate, not the measured one.** `current_flow_rate_m3h` is set when the scheduler *decides* a state, before the hardware has switched. The next minute's volume uses the new rate even while the pump still runs in the old state. Heat mode assumes the low factor (2 m³/h default). The error is small per switch, but it adds up over many switches. Is the measured `pump_running` plus the actual speed select a better basis?

**D5 – Pool temperature priming after every restart.** `_last_pool_temp` and `_temp_prime_done_day` exist only in memory. After each HA restart in summer, the pump is switched on for 3 minutes. This happens at any hour (also at night, before the day start hour) and ignores `max_runtime_exceeded`. Should the last pool temperature be persisted, or priming be limited to the daytime window?

**D6 – Season switch side effects.**
- Summer → winter: the pump stays in its last summer state (e.g. Manual/off or Heat) until winter logic writes. Because of D1 that never happens. The heating-tracking `input_boolean` is not reset. `summer_pump_state` keeps its last value, and the daily summary keeps counting `heat`/`filtration` minutes by that stale state.
- Winter → summer: the slot programs written in winter stay in the controller, which matters together with D3.
Should a season switch reset the pump to a defined state?

**D7 – Midnight reset.** The coordinator resets runtime/volume/flags at the first update after midnight (it uses `datetime.now()`, see B6). The scheduler's `_vol_achieved_at_target` is not reset, which is harmless because the flag is reset. A pump that is running at midnight keeps running until the next 5-minute tick: `volume_target_achieved=False`, and before the day start hour `pump_should_run=False`, so the pump is then stopped. OK, but the minutes from 00:00 until the stop are counted for the new day. Intended?

**D8 – HA restart mid-run.** Runtime/volume are restored for the same day; `last_tick` is restored; `_pump_last_on` starts False, so the downtime is not counted. That is correct. `max_runtime_exceeded` is not persisted, but it is recomputed from the restored runtime, which is fine. `_summer_heat_demand_active` (hysteresis state) is not persisted, so after a restart between target−hyst and target+hyst, heating demand starts as "off". Minor.

**D9 – Unavailable sensors.**
- `pump_running` unavailable → counts as off, so runtime/volume are not counted while the pump may be running.
- Outdoor temperature: falls back to the fallback sensor, otherwise the **last known value without a time limit**. Freeze protection could decide on a value that is hours old; there is only a notification after 120 minutes. Should freeze protection go to a safe state (run Low) when the outdoor temperature is stale for more than X hours?
- Solar sensor unavailable → no heating (safe).
- Pool controller offline (`binary_sensor.pool_connected`) → writes fail. In freeze states there is no notification and no faster retry than the 5-minute tick.

**D10 – Freeze protection uses outdoor temperature only.** The pool water temperature is not considered, for example to stop circulating when the water is warm. Is this intended?

**D11 – Winter slot plan edge cases.** `_build_three_slots` starts at 22:00, 02:00 and 05:00 with `total//3` minutes each. With `winter_min_runtime > 360` the 22:00 slot is cut at 23:59, and slots 2 and 3 overlap when each slot is longer than 180 minutes. The real runtime is then shorter than the target, without a warning.

**D12 – Backwash reminder.** If no backwash date has ever been recorded, today is silently stored as the "last backwash". The interval switches between summer (10 d) and winter (21 d) with the season, so switching season can turn "due" into "ok" and back. Intended?

## (e) Status after the Vistapool rewrite (HANDOFF request 6, 2026-12-09, on `main`, not released)

P numbers are Claude chat's numbering from the answers in HANDOFF request 6. "Superseded" means the old code is gone and the spec defines the new behaviour; where the spec differs from a REVIEW recommendation, the spec wins.

| Item | P | Status | Where / how |
|---|---|---|---|
| A1 winter slot NameError | – | superseded | `scheduler.py` removed; winter schedule = `logic.build_winter_schedule` |
| A2 dead scheduler code | – | superseded | `scheduler.py` removed |
| A3 `_set_switch` error handling | – | covered | `controller._write` catches every service error, logs `write_failed` |
| A4 action log unrecorded | – | covered | `sensor.smart_pool_decision_log` `entries` is unrecorded |
| B1 `outdoor_temp_available` missing (winter never ran) | P1–P3 | covered | new frost/winter logic; frost also without a valid source |
| B2 one notify per tick | P5 | covered | one dispatcher signal per run (`controller._publish`) |
| B3 fresh data for decisions | P6 | covered | inputs are read from `hass.states` at the start of every run (no coordinator cache) |
| B4 queue a re-run instead of dropping it | P7 | covered | `controller.request_run` sets a re-run flag while a run is active |
| B5 °C unit / device classes | P8 | superseded | the temperature mirror sensors are removed; temperatures are status attributes |
| B6 `dt_util.now()` everywhere | P9 | covered | only `dt_util.now()`; midnight reset by local date |
| B7 unreachable summer slot code | P10 | superseded | removed; summer uses `build_summer_schedule` |
| B8 configurable connectivity entity | P11 | not applicable | decided "no"; availability = the Vistapool control entities themselves |
| B9 unused options | P12 | covered | backwash sensor and day start/end hour removed; every option is used |
| B10 global unique_ids | – | not applicable | kept for the dashboard entities; single instance enforced in the config flow |
| B11 no writes before HA started | P13 | covered | writes only after `EVENT_HOMEASSISTANT_STARTED`; entities never start runs that write |
| (c)1 remove display-only sensors | P14 | covered | daily_summary, outdoor/pool temperature, planned_slots, controller_update removed |
| (c)2 volume sensors | P15 | covered | both removed |
| (c)3 dead dashboard reads | P16 | covered (integration side) | winter_state, summer_pump_state, target_runtime removed → `sensor.smart_pool_status`; dashboard JS must drop its reads (CHANGELOG Dashboard notes) |
| (c)4 backwash reminder | P17 | covered | `days_since_backwash` removed; the other attributes are unchanged |
| (c)5 control/diagnostic entities | P18 | covered | test mode → config switch, decision log kept, summer heating → config select, force check removed |
| (c)6 season select vs. `input_boolean.wintermodus` | P19 | covered | the select is the single source of truth (dashboard change pending, see the Dashboard notes) |
| (c)7 services | P20 | covered | all 3 services removed |
| (c)8 bundled dashboard | P21 | covered | removed |
| (c)9 logic simplifications / parse config once | P22 | covered | pure `logic.py`; `LogicConfig` parsed once at setup |
| D1 winter logic never runs | P1–P3 | covered | frost/winter rewritten; test mode ON at first; speed slow (frost) / medium (extreme) |
| D2 refill windows vs. max runtime | P23 | covered | max runtime wins (except frost) |
| D3 summer in Auto | P24 | superseded by spec | summer runs through the pool's own schedule in `auto` (not Manual+on) |
| D4 runtime from measured state | P25 | covered | counted from `binary_sensor.pool_filtration` |
| D5 priming after restart | P26 | superseded by spec | trusted water temperature is persisted, no priming run |
| D6 season switch side effects | P27 | covered | a season change forces the new season's state and schedule; heating is reset |
| D7 midnight reset | P28 | covered | reset at local midnight; minutes after 00:00 count for the new day; max-runtime off ends at midnight |
| D8 restart mid-run | P29 | covered | runtime, heating state + time, frost level, hold and trusted temperature are persisted |
| D9 unavailable sensors | P30 | covered | source chain with max age; no valid source = frost + notification; pool offline in frost → notification after the grace time |
| D10 water temperature in frost | P31 | covered | frost decisions use the outdoor temperature only (as specified) |
| D11 winter slot edge cases | P32 | covered | `merge_blocks` never loses runtime; intervals may cross midnight; overlaps are impossible and detected on the pool |
| D12 backwash default date / season interval | P33 | covered | no silent date (`unknown`); the interval follows the season (kept) |

Not verified on the real hardware yet: own-write detection with the cloud-polled Vistapool entities, the behaviour of 0-minute intervals (00:00–00:00), and how long the pool is unavailable after writes. The decision log and `sensor.smart_pool_unavailability` record these after the install (test mode first).
