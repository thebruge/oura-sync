# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Oura sign-in (`login`), with token renewal saved safely before use, plus the
  `probe` and `status` commands.
- `pull` (what `sync.sh` runs): sleep score, hours and stages, HRV, readiness,
  temperature deviation (°C) and stress, for the last 7 days or `--full`.
- Sign-in asks for Oura's `stress` permission as well as `daily`.

[Unreleased]: https://github.com/thebruge/oura-sync/commits/main
