# Smart Pool Pump — Home Assistant custom integration

Distributed through the Home Assistant Marketplace (HACS). Integration code lives in `custom_components/smart_pool_pump/`.

## Key files

- `custom_components/smart_pool_pump/manifest.json` — `version` is the released version. Keys: `domain`, `name`, then the rest alphabetically (hassfest enforces this).
- `hacs.json` — HACS metadata. Do not add `domains` or other keys not in the HACS schema.
- `CHANGELOG.md` — one section per version: `## [X.Y.Z] - YYYY-MM-DD – short title`. The release workflow copies this section into the GitHub release. Every section must contain `### Dashboard notes` (see below).
- `HANDOFF.md` — hand-off between Claude Code (releases) and Claude Cowork (installs the update, maintains dashboards). Lists the last release and open dashboard requests.
- `strings.json` and `translations/en.json` must stay in sync (including `services` entries for every service in `services.yaml`, if present).

## CI

- `.github/workflows/validate.yml` — HACS validation + hassfest on push to `main`, PRs, and weekly.
- `.github/workflows/release.yml` — on a pushed `v*` tag, runs hassfest and HACS validation first and creates the GitHub release only if both pass. Fails if the tag does not match `manifest.json` `version`, or if the CHANGELOG section for the version has no `### Dashboard notes`. A tag with a hyphen (e.g. `v1.2.0-beta.1`) becomes a pre-release.

## Before starting work

Read `HANDOFF.md`. Open items under "Dashboard requests" are things the dashboard needs from the integration (new entity, attribute, service). Include them in the next release where it makes sense.

## Dashboard notes

Every CHANGELOG section has a `### Dashboard notes` subsection. Cowork uses it after an update to check and adjust dashboards. List, with full entity IDs (e.g. `sensor.smart_..._x`):

- New entities, services and attributes.
- Renamed or removed entities and attributes (say what replaces them).
- Changed states, units or value meaning that affect cards or conditions.
- Changes to the bundled dashboard YAML.

If nothing changed for dashboards, write `- No entity changes.`

## Release procedure

1. Make sure `main` is clean and up to date: `git status`, `git pull`.
2. Pick the new version `X.Y.Z` (semver: patch = fixes, minor = features, major = breaking changes).
3. Set `"version": "X.Y.Z"` in `custom_components/smart_pool_pump/manifest.json`.
4. Add a `## [X.Y.Z] - YYYY-MM-DD – short title` section at the top of `CHANGELOG.md` with `### Added` / `### Changed` / `### Fixed` / `### Removed` as needed, and always `### Dashboard notes`.
5. Update `HANDOFF.md`: set "Last release" to this version and date. Move any dashboard requests this release delivers to "Done" with the version.
6. Commit: `git commit -am "vX.Y.Z: <short summary>"`.
7. Tag: `git tag vX.Y.Z` (tag = `v` + manifest version, exactly).
8. Push branch and tag: `git push origin main && git push origin vX.Y.Z`.
9. Check the Release workflow on GitHub succeeds; the release appears under Releases and the Marketplace offers it as an update (HA entity `update.smart_pool_pump_update`).

Never move or delete a tag that has already been pushed — release a new patch version instead.
If the release workflow failed, fix the cause and re-run it via *Actions → Release → Run workflow* with the tag.
