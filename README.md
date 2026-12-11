# oura-sync

Pulls [Oura](https://ouraring.com) sleep, readiness (with temperature) and
stress from Oura's API v2 into `data/`, for the
[health-dashboard](https://github.com/thebruge/health-dashboard) page to show
next to Garmin's data. It only reads from Oura and never writes anywhere else.
Plain Python standard library, no dependencies.

## Where it runs

On the health-dashboard server (CT 208) at `/opt/oura-sync`, deployed by
health-dashboard's `server/deploy.sh`. Every refresh there runs `sync.sh` after
the Hevy and Withings syncs and before the Garmin pull.

**Run it in one place only.** Oura's refresh tokens are single-use: each
renewal returns a new pair and the old one stops working, so two copies of the
sign-in would knock each other out. The new pair is written to disk before it's
used, so a crash mid-renewal can't lose it.

## Commands (on the server)

Keep the single quotes; they stop your Mac's shell from eating the inner ones.

```sh
ssh -t pve 'pct exec 208 -- docker exec -it health-worker python3 /app/oura-sync/oura_sync.py login'
ssh pve 'pct exec 208 -- docker exec -w /app/oura-sync health-worker python3 oura_sync.py probe'
ssh pve 'pct exec 208 -- docker exec -w /app/oura-sync health-worker python3 oura_sync.py status'
ssh pve 'pct exec 208 -- docker exec -w /app/oura-sync health-worker python3 oura_sync.py pull --full'
```

- `login` prints an Oura link. Approve access, and the browser goes to
  `http://localhost:8765/callback?code=…`, which doesn't load. Paste that whole
  address back in.
- `probe` lists, for each endpoint over the last 7 days, how many records came
  back and their field names (never their values), plus each sleep period's day,
  type and bedtimes. Use it after a sign-in, or to check a new endpoint.
- `pull` fetches the last 7 days (Oura revises recent days, so they're re-read
  each time) and replaces those days in the data files. `--days N` goes further
  back, `--full` fetches all history (from 2016, in 90-day steps); run it once
  after the first sign-in.
- `status` shows the last pull's outcome and the date range saved for each kind
  of data.

## Setup from scratch

1. Register an application in Oura's developer portal, with redirect URI
   `http://localhost:8765/callback`.
2. Put its credentials in `.env.local` here:
   ```
   OURA_CLIENT_ID=...
   OURA_CLIENT_SECRET=...
   ```
   Optional: `OURA_REDIRECT_URI`, if you registered a different one.
3. Deploy: health-dashboard's `server/deploy.sh --data oura-sync`, then delete
   `.env.local` here.
4. Sign in on the server with the `login` command above, then check with `probe`.

Oura's API needs an active Oura Membership for Gen3 and later rings.

## Files

| File | What it does |
|---|---|
| `oura_api.py` | Sign-in, token renewal (saved atomically, owner-only) and GET calls with retries for 429, 5xx and network errors |
| `oura_sync.py` | The commands |
| `sync.sh` | Runs a pull and logs to `data/sync.log` (what the server runs) |
| `data/tokens.json` | The Oura sign-in (git-ignored, owner-only) |
| `data/sleep.json` | Per night (the morning you woke): Oura's sleep `score`, `hours` asleep, `deep`, `light`, `rem` and `awake` hours, and `hrv` (ms). Only main sleeps count; naps are left out |
| `data/readiness.json` | Per day: readiness `score`, `temp` and `tempTrend` (deviation from your baseline, °C) |
| `data/stress.json` | Per day: minutes of high `stress` and high `recovery`, and Oura's `summary` (restored, normal, stressful) |
| `data/status.json` | Outcome of the last run (`ok`, `needsLogin`, `error`, `lastPull`, `latestDay`), read by health-dashboard for its warnings |

## Tests

```sh
python3 -m unittest discover -s tests
```

They use made-up data with the network replaced by a fake, and never touch
`data/` or Oura.

## Privacy

`.env.local` and `data/` are git-ignored and live on CT 208 only. Tokens, the
client secret and sign-in codes are never printed or logged.

## Versioning

[SemVer](https://semver.org/), with an annotated `vX.Y.Z` tag for each release;
there's no version file, so `CHANGELOG.md` and the tags are the record. To
release: move the Unreleased entries under `## [X.Y.Z] - YYYY-MM-DD`, update the
compare links, commit as `chore(release): vX.Y.Z`, tag with
`git tag -a vX.Y.Z -m "vX.Y.Z"`, push, and create a GitHub Release with that
changelog section as its notes.

## License

[MIT](LICENSE)
