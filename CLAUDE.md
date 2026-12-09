# Smart Pool Pump — Home Assistant custom integration

Distributed through HACS. Integration code lives in `custom_components/smart_pool_pump/`.

## Key files

- `custom_components/smart_pool_pump/manifest.json` — `version` is the released version. Keys: `domain`, `name`, then the rest alphabetically (hassfest enforces this).
- `hacs.json` — HACS metadata. Do not add `domains` or other keys not in the HACS schema.
- `CHANGELOG.md` — one section per version: `## [X.Y.Z] ...`. The release workflow copies this section into the GitHub release.
- `strings.json` and `translations/en.json` must stay in sync (including `services` entries for every service in `services.yaml`, if present).

## CI

- `.github/workflows/validate.yml` — HACS validation + hassfest on push to `main`, PRs, and weekly.
- `.github/workflows/release.yml` — on a pushed `v*` tag, runs hassfest and HACS validation first and creates the GitHub release only if both pass. Fails if the tag does not match `manifest.json` `version`. A tag with a hyphen (e.g. `v1.2.0-beta.1`) becomes a pre-release.

## Release procedure

1. Make sure `main` is clean and up to date: `git status`, `git pull`.
2. Pick the new version `X.Y.Z` (semver: patch = fixes, minor = features, major = breaking changes).
3. Set `"version": "X.Y.Z"` in `custom_components/smart_pool_pump/manifest.json`.
4. Add a `## [X.Y.Z] - YYYY-MM-DD` section at the top of `CHANGELOG.md` (`### Added` / `### Changed` / `### Fixed`).
5. Commit: `git commit -am "vX.Y.Z: <short summary>"`.
6. Tag: `git tag vX.Y.Z` (tag = `v` + manifest version, exactly).
7. Push branch and tag: `git push origin main && git push origin vX.Y.Z`.
8. Check the Release and Validate workflow runs on GitHub; the release appears under Releases and HACS offers it as an update.

Never move or delete a tag that has already been pushed — release a new patch version instead.
If the release workflow failed, fix the cause and re-run it via *Actions → Release → Run workflow* with the tag.
