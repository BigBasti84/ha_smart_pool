# Handoff

Shared between Claude Code (code changes and releases) and Claude Cowork (installs updates, maintains dashboards).

## Last release

- Integration: Smart Pool Pump (`smart_pool_pump`)
- Version: v1.0.11
- Released: 2026-12-11
- Changes and entity changes: `CHANGELOG.md` → `## [1.0.11]` → "Dashboard notes"
- Home Assistant update entity: `update.smart_pool_pump_update`
- Installed in HA (2026-12-11 23:14): OK – installed_version v1.0.11, one restart (about 23:10, integration loaded 23:11:42), Release and Validate workflows green (181 tests), no system log entries from smart_pool_pump. Dashboard notes: no entity changes; `sensor.smart_pool_status` (`winter_normal`, as before the restart), `sensor.smart_pool_decision_log`, `sensor.smart_pool_actual_runtime` (373.7, as before) and `binary_sensor.smart_pool_pump_verified_running` (off, 5.1 W, `expected_running` false) are available. `switch.smart_pool_test_mode` off, `switch.smart_pool_detailed_log` on, `select.smart_pool_season_mode` winter. Status attributes as before: outdoor 2.4 °C (Netatmo, `outdoor_skipped` empty), `frost_level` none, active = planned schedule 01:00–02:30 / 04:30–06:00 / 13:00–14:00 slow, `schedule_matches` true, `schedule_problems` empty, no pending verifications, `retry` empty, no manual hold; `select.pool_pumpenmodus` auto, `switch.pool_filtration_2` off. Decision log kept its entries across the restart (18:47–19:18 still present); the only new entry is `state: winter_normal` at 23:11:47 – no write after the restart. **Not yet observable:** the moved write/verify/re-apply and manual-change paths have not run live under v1.0.11 yet (no write was needed); first live use is the next frost entry or schedule/mode write (covered by the 181 tests).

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
