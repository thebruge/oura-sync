# oura-sync

Pulls Oura sleep, readiness (with temperature) and stress into `data/` for
[health-dashboard](https://github.com/thebruge/health-dashboard), which reads
the files from `../oura-sync/data/`. It runs on CT 208 (`/opt/oura-sync`),
deployed by health-dashboard's `server/deploy.sh`. `README.md` covers the
commands, setup and files; read it before changing behaviour.

## Things to know

- Python standard library only, no dependencies. `oura_api.py` handles sign-in
  and HTTP; `oura_sync.py` holds the commands; `sync.sh` is what the server runs.
- **Run it in one place only.** Oura's refresh tokens are single-use. Keep the
  "save the new pair before using it" order in `oura_api.access_token`.
- `.env.local` (client ID and secret) and `data/` (tokens, pulled data, logs)
  exist only on CT 208. They're gitignored; never commit or print them, and
  never log tokens, the secret or sign-in codes (pass error text through
  `redact`).
- health-dashboard reads `data/status.json` and the pulled data files. Keep
  their formats compatible, or change health-dashboard in the same release.
- Try a new Oura endpoint with `probe` on CT 208 before building on it. Ask
  before running `login` there.

## Tests

```sh
python3 -m unittest discover -s tests
```

Made-up data only, with `oura_api._request` replaced by a fake. Add or update
tests with each change.

## Changes, versions and releases

- Commits use Conventional Commits (`feat:`, `fix:`, `docs:`, `refactor:`,
  `test:`, `chore:`).
- Add each user-visible change under `## [Unreleased]` in `CHANGELOG.md` in the
  same commit.
- To release: move the Unreleased entries under `## [X.Y.Z] - YYYY-MM-DD`,
  commit as `chore(release): vX.Y.Z`, and tag `vX.Y.Z`. There's no version file.
- Changes reach CT 208 only through health-dashboard's `server/deploy.sh`, which
  deploys committed code. Ask before each push and deploy.
