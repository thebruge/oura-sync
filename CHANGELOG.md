# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.2] - 2026-12-11

### Fixed

- `pull` reported "8 days updated" on every run, because it re-reads the last
  week each time. It now counts only what changed: "1 new day, 2 days revised",
  or "nothing new".

## [0.1.1] - 2026-12-10

### Changed

- garmin-dashboard is now [health-dashboard](https://github.com/thebruge/health-dashboard):
  the docs and the Oura sign-in message use its new name and the worker container's new name,
  `health-worker`.

## [0.1.0] - 2026-12-10

### Added

- Oura sign-in (`login`), with token renewal saved safely before use, plus the
  `probe` and `status` commands.
- `pull` (what `sync.sh` runs): sleep score, hours and stages, HRV, readiness,
  temperature deviation (°C) and stress, for the last 7 days or `--full`.
- Sign-in asks for Oura's `stress` permission as well as `daily`.

[Unreleased]: https://github.com/thebruge/oura-sync/compare/v0.1.2...HEAD
[0.1.2]: https://github.com/thebruge/oura-sync/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/thebruge/oura-sync/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/thebruge/oura-sync/releases/tag/v0.1.0
