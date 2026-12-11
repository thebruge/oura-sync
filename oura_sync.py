"""Pull Oura sleep, readiness and stress into data/ for health-dashboard.

    python3 oura_sync.py login     sign in to Oura (once, on CT 208)
    python3 oura_sync.py probe     which endpoints answer, and their field names
    python3 oura_sync.py pull      the last 7 days (--days N for more, --full for all history)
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
LOGIN_CMD = ("ssh -t pve 'pct exec 208 -- docker exec -it health-worker "
             "python3 /app/oura-sync/oura_sync.py login'")
USAGE = "Use: login, probe, pull [--days N | --full], status"


def _load(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def write_status(ok, needs_login=False, error="", latest_day=None):
    """data/status.json, read by health-dashboard for its warnings. latestDay is kept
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


FULL_START = date(2016, 1, 1)
RECENT_DAYS = 7       # Oura revises recent days, so each pull re-reads the last week
CHUNK_DAYS = 90


def _hours(seconds):
    return None if seconds is None else round(seconds / 3600, 2)


def sleep_days(daily_sleep, periods):
    """{day: {score, hours, deep, light, rem, awake, hrv}}. Only main sleeps
    (type long_sleep) count, summed when a night was split; hrv is the longest one's."""
    out = {d["day"]: {"score": d.get("score"), "hours": None, "deep": None, "light": None, "rem": None,
                      "awake": None, "hrv": None} for d in daily_sleep if d.get("day")}
    seen, by_day = set(), {}
    for p in periods:
        if p.get("type") != "long_sleep" or not p.get("day") or p.get("id") in seen:
            continue
        seen.add(p.get("id"))
        by_day.setdefault(p["day"], []).append(p)
    for day, ps in by_day.items():
        row = out.setdefault(day, {"score": None})

        def total(key):
            vals = [p.get(key) for p in ps if p.get(key) is not None]
            return _hours(sum(vals)) if vals else None
        row.update(hours=total("total_sleep_duration"), deep=total("deep_sleep_duration"),
                   light=total("light_sleep_duration"), rem=total("rem_sleep_duration"),
                   awake=total("awake_time"),
                   hrv=max(ps, key=lambda p: p.get("total_sleep_duration") or 0).get("average_hrv"))
    return out


def readiness_days(items):
    """{day: {score, temp, tempTrend}}, temperatures in °C as Oura gives them."""
    r2 = lambda v: None if v is None else round(v, 2)
    return {d["day"]: {"score": d.get("score"), "temp": r2(d.get("temperature_deviation")),
                       "tempTrend": r2(d.get("temperature_trend_deviation"))} for d in items if d.get("day")}


def stress_days(items):
    """{day: {stress, recovery, summary}}: minutes of high stress and of high recovery."""
    mins = lambda v: None if v is None else round(v / 60)
    return {d["day"]: {"stress": mins(d.get("stress_high")), "recovery": mins(d.get("recovery_high")),
                       "summary": d.get("day_summary")} for d in items if d.get("day")}


def merge(path, new):
    """Add new days to a data file (replacing those days), written atomically, sorted by day."""
    data = {**_load(path, {}), **new}
    oura_api.write_private(dict(sorted(data.items())), path)


def summary(new):
    """The pull's one-line result, counting only days that differ from what's saved, since
    every pull re-reads the last week. A day is new if any file didn't have it yet."""
    old = {name: _load(FILES[name], {}) for name in new}
    added, revised = set(), set()
    for name, rows in new.items():
        for day, row in rows.items():
            if day not in old[name]:
                added.add(day)
            elif old[name][day] != row:
                revised.add(day)
    revised -= added
    s = lambda n: "" if n == 1 else "s"
    parts = []
    if added:
        parts.append(f"{len(added)} new day{s(len(added))}")
    if revised:
        parts.append(f"{len(revised)} day{s(len(revised))} revised")
    return "Oura: " + (", ".join(parts) or "nothing new")


def chunks(start, end, size=CHUNK_DAYS):
    out = []
    while start < end:
        out.append((start, min(start + timedelta(days=size), end)))
        start = out[-1][1]
    return out


def pull(settings, days=RECENT_DAYS, full=False, today=None):
    today = today or date.today()
    start = FULL_START if full else today - timedelta(days=days)
    end = today + timedelta(days=1)
    try:
        got = {ep: [] for ep in ENDPOINTS}
        for s, e in chunks(start, end):
            for ep in ENDPOINTS:
                got[ep] += get_all(ep, s, e, settings, TOKEN_FILE)
    except ApiError as e:
        print(f"Oura pull failed: {redact(e)}")
        write_status(False, error=str(e))
        return 1
    new = {"sleep": sleep_days(got["daily_sleep"], got["sleep"]),
           "readiness": readiness_days(got["daily_readiness"]),
           "stress": stress_days(got["daily_stress"])}
    result = summary(new)
    for name, rows in new.items():
        merge(FILES[name], rows)
    write_status(True, latest_day=max(_load(FILES["sleep"], {}), default=None))
    print(result)
    return 0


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
    kw = {}
    if cmd == "pull":
        args = argv[1:]
        if args == ["--full"]:
            kw = {"full": True}
        elif len(args) == 2 and args[0] == "--days" and args[1].isdigit():
            kw = {"days": int(args[1])}
        elif args:
            print(f"Unknown pull options {' '.join(args)}. {USAGE}")
            return 2
    elif cmd not in ("login", "probe"):
        print(f'Unknown command "{cmd}". {USAGE}')
        return 2
    settings = oura_api.read_settings(ENV_FILE)
    try:
        if cmd == "pull":
            return pull(settings, **kw)
        return login(settings) if cmd == "login" else probe(settings)
    except NeedsLogin as e:
        print(f"Oura sign-in refused ({e}); run: {LOGIN_CMD}")
        write_status(False, needs_login=True, error=str(e))
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
