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
