# Handoff

Shared between Claude Code (code changes and releases) and Claude Cowork (installs updates, maintains dashboards).

## Last release

- Integration: Smart Pool Pump (`smart_pool_pump`)
- Version: v0.5.2
- Released: 2026-12-09
- Changes and entity changes: `CHANGELOG.md` → `## [0.5.2]` → "Dashboard notes"
- Home Assistant update entity: `update.smart_pool_pump_update`
- Installed in HA (2026-12-09 16:25): OK – installed_version v0.5.2; no entities listed in Dashboard notes; no errors from smart_pool_pump (only a startup warning that the outdoor temperature sensor was not yet available)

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

1. **2026-12-09: Release v0.5.0 (marker release).** — Done in v0.5.0. From now on all changes to ha_smart_pool are made through Claude Code; v0.5.0 marks that.
   - No functional changes beyond what is already on `main` since the last release.
   - `manifest.json` version `0.5.0`; CHANGELOG `## [0.5.0] - <release date>` with `### Changed` (maintenance via Claude Code, CI validation + tag-based release workflow, MIT license, HANDOFF.md, Dashboard notes required per release) and `### Dashboard notes`: "No new, renamed or removed entities."
   - Done when: v0.5.0 GitHub release exists, Validate + Release workflows passed, "Last release" above updated.
2. **2026-12-09: Release v0.5.1 (process test, no changes).** — Done in v0.5.1. Test of the chat → HANDOFF.md → Claude Code → HA install process, requested from Claude chat.
   - No code changes. Only `manifest.json` version `0.5.1` and CHANGELOG `## [0.5.1] - <release date>` with `### Changed`: "Process test release, no functional changes." and `### Dashboard notes`: "No new, renamed or removed entities."
   - Done when: v0.5.1 GitHub release exists, Validate + Release workflows passed, "Last release" above updated, v0.5.1 installed in HA (installed_version v0.5.1) and the install result noted under "Last release".
3. **2026-12-09: Release v0.5.2 (process test, no changes).** — Done in v0.5.2.
   - What: No code changes. Bump `manifest.json` version to `0.5.2`; CHANGELOG `## [0.5.2] - <release date>` with `### Changed`: "Process test release, no functional changes." and `### Dashboard notes`: "No new, renamed or removed entities."
   - Why: Test the chat → HANDOFF.md → file trigger → Claude Code → release → HA install process end to end.
   - Done when: v0.5.2 GitHub release exists, Validate + Release workflows passed, HA Marketplace shows installed_version v0.5.2, "Last release" says "Installed in HA (...): OK".
4. **2026-12-09: Deep code review – optimize code and performance (no release)** — Done 2026-12-09, no release (fixes on `main`, no tag). Summary: NameError in winter slot planning fixed (constants removed in 8a28cb0), about 120 lines of dead scheduler code removed, `_set_switch` error handling, action log entries excluded from the recorder. **Critical finding D1 in `REVIEW.md`, needs a decision:** the winter logic including freeze protection never runs, because `outdoor_temp_available` is missing from the coordinator snapshot (live: winter_state `waiting_for_sensors` at 1.5 °C outdoor). Not fixed because it turns pump control back on; see `REVIEW.md` B1/D1. 12 logic questions in (d). No entity changes.
   - What: Deep code review of the whole integration (`custom_components/smart_pool_pump/`), main goal: optimize code and performance with the functionality kept the same.
     - Fix directly whatever you are confident is wrong (bugs, race conditions, thread-safety, wrong HA API usage, unnecessary polling/state writes, dead code, inefficient loops/listeners). Keep behaviour identical.
     - No breaking changes: keep entity IDs, unique_ids, entity names/states/attributes used by the dashboards, config entry data/options, services and stored data compatible.
     - Where you are not sure, do NOT change it: write it as a suggestion instead.
     - **No release, no version bump, no HACS install, no HA restart.** Commit and push the fixes to `main` only (no tag). A release follows later, after all changes are done.
     - Write all findings to `REVIEW.md` in the repo root (commit it): (a) fixes made, with file/function and why; (b) suggestions not implemented, with risk/benefit; (c) the items below.
   - Entity scope: the main dashboard is `smart-pool` (view 0 Overview, view 1 Statistics, view 2 Admin/debug). List every entity/attribute the integration creates, mark which view uses it, and suggest (no changes yet) which entities, attributes or functionality could be removed, and where logic could be simplified/optimized.
     - Logic analysis: check whether the summer/winter logic, volume/runtime targets, heat/solar decisions, mandatory windows, max-runtime cap, backwash reminder, freeze protection and startup/restart behaviour make sense together. List gaps, contradictions, edge cases and unclear behaviour (e.g. season switch, midnight reset, HA restart mid-run, unavailable sensors) as questions/suggestions.
   - Why: Optimize code and performance and reduce the integration to what is actually needed, without changing functionality; prepare decisions for a later cleanup release.
   - Done when: fixes committed and pushed to `main` without a tag, validation workflow green, `REVIEW.md` committed with sections (a) fixes, (b) suggestions, (c) entity scope, (d) logic gaps/unclear behaviour; request moved to "Done" with "no release" and a short summary.
5. **2026-12-09: Code review – redo entity scope against the Wohnzimmer dashboard (no release)** — Done 2026-12-09, no release (REVIEW.md only, no tag). Summary: only 4 of 18 entities are really used on `wohnzimmer-display` (`select.smart_pool_season_mode` state, `sensor.smart_pool_actual_runtime`, `sensor.smart_pool_backwash_reminder` attributes `days_remaining`/`interval_days`/`last_backwash_date`, `button.smart_pool_backwash_done`); `winter_state`, `summer_pump_state` and `target_runtime` are read in JS but never shown; no service is used. Removal suggestions: `daily_summary`, `outdoor_temperature`, `pool_temperature`, `planned_slots`, `controller_update`, plus `summer_pump_state` and `target_runtime` once the dead dashboard reads are removed, and the `days_since_backwash` attribute (7 entities, 1 attribute). Need a decision: the volume sensors, the control/diagnostic entities (`summer_heating`, `test_mode`, `force_check`, `action_log`), the services, and the season select vs. `input_boolean.wintermodus`. Keep `winter_state` until D1 is decided: D1 is not visible anywhere on the Wohnzimmer dashboard. Section (d) re-checked: D1–D12 still apply.
   - What: Rewrite `REVIEW.md` section (c) (entity scope) with dashboard `wohnzimmer-display` as the ONLY consumer of this integration. The dashboards `smart-pool` and `dashboard-luftungsanlage` are obsolete and are no reason to keep any entity, attribute or service. The Wohnzimmer cards are custom:button-card templates (`homio_*`) that reference entities in `triggers_update` and in JS templates; check both, including which attributes are read. Entities seen there: `select.smart_pool_season_mode`, `sensor.smart_pool_backwash_reminder`, `sensor.smart_pool_winter_state`, `sensor.smart_pool_actual_runtime`. For every entity/attribute the integration creates, mark used/unused on `wohnzimmer-display` and suggest what could be removed or simplified. Also re-check section (d) where it relied on the old dashboards. Suggestions only: no entity removals or code changes, no release, no version bump, no install.
   - Why: The user corrected the reference: only the Wohnzimmer dashboard is relevant, the two old dashboards are not.
   - Done when: `REVIEW.md` section (c) rewritten against `wohnzimmer-display`, committed and pushed to `main` without a tag; request moved to "Done" with "no release" and a short summary of the removal suggestions.
