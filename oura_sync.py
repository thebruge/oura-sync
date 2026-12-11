"""Pull Oura sleep, readiness and stress into data/ for garmin-dashboard.

    python3 oura_sync.py login     sign in to Oura (once, on CT 208)
    python3 oura_sync.py probe     which endpoints answer, and their field names
    python3 oura_sync.py status    the last pull's outcome and what's saved

Run it in one place only (CT 208): Oura's refresh tokens are single-use.
"""
import json
import secrets
import sys
from datetime import date, datetime, timedelta

import oura_api
from oura_api import ApiError, NeedsLogin, get_all, redact

ENV_FILE = oura_api.ENV_FILE
TOKEN_FILE = oura_api.TOKEN_FILE
DATA = oura_api.DATA
STATUS_FILE = DATA / "status.json"
FILES = {"sleep": DATA / "sleep.json", "readiness": DATA / "readiness.json", "stress": DATA / "stress.json"}
ENDPOINTS = ["daily_sleep", "sleep", "daily_readiness", "daily_stress"]
LOGIN_CMD = ("ssh -t pve 'pct exec 208 -- docker exec -it garmin-worker "
             "python3 /app/oura-sync/oura_sync.py login'")
USAGE = "Use: login, probe, pull [--days N | --full], status"


def _load(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def write_status(ok, needs_login=False, error="", latest_day=None):
    """data/status.json, read by garmin-dashboard for its warnings. latestDay is kept
    from the last status when not given, so a failed pull doesn't forget it."""
    latest_day = latest_day or _load(STATUS_FILE, {}).get("latestDay")
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps({
        "ok": ok, "needsLogin": needs_login, "error": redact(error),
        "lastPull": datetime.now().isoformat(timespec="seconds"), "latestDay": latest_day}))


def login(settings):
    state = secrets.token_urlsafe(16)
    print("1. Open this link and approve access:")
    print(oura_api.authorize_url(settings, state))
    print("2. The browser then goes to a page that doesn't load. Copy its whole address.")
    try:
        code = oura_api.code_from_redirect(input("3. Paste the address here: "), state)
        oura_api.exchange_code(settings, code, TOKEN_FILE)
    except ValueError as e:
        print(e)
        return 2
    except ApiError as e:
        print(e)
        return 1
    write_status(True)
    print("Signed in to Oura.")
    return 0


def probe(settings, today=None):
    """Prints each endpoint's status and field names (never values), plus each sleep
    period's day, type and bedtimes, for checking which date a night is filed under."""
    today = today or date.today()
    start, end = today - timedelta(days=7), today + timedelta(days=1)
    code = 0
    for ep in ENDPOINTS:
        try:
            records = get_all(ep, start, end, settings, TOKEN_FILE)
        except ApiError as e:
            print(f"{ep}: HTTP {e.status}")
            code = 1
            continue
        print(f"{ep}: {len(records)} records")
        if records:
            print("  fields: " + ", ".join(sorted(records[0])))
            for k, v in sorted(records[0].items()):
                if isinstance(v, dict):
                    print(f"  {k}: " + ", ".join(sorted(v)))
        if ep == "sleep":
            for r in records:
                print(f"  {r.get('day')} {r.get('type')} {r.get('bedtime_start')} → {r.get('bedtime_end')}")
    return code


def status():
    print(json.dumps(_load(STATUS_FILE, {}), indent=1))
    for name, path in FILES.items():
        days = sorted(_load(path, {}))
        print(f"{name}: {len(days)} days, {days[0]} – {days[-1]}" if days else f"{name}: no data")
    return 0


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "status":
        return status()
    if cmd not in ("login", "probe"):
        print(f'Unknown command "{cmd}". {USAGE}')
        return 2
    settings = oura_api.read_settings(ENV_FILE)
    try:
        return login(settings) if cmd == "login" else probe(settings)
    except NeedsLogin as e:
        print(f"Oura sign-in refused ({e}); run: {LOGIN_CMD}")
        write_status(False, needs_login=True, error=str(e))
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
