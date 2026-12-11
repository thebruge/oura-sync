"""Small read-only client for Oura's API v2 (standard library only).

Sign-in is OAuth2: `oura_sync.py login` swaps a one-time code for an access token
and a refresh token, saved in data/tokens.json (owner-only). Oura's refresh tokens
are single-use: each refresh returns a new pair, which is saved before it's used,
so a crash can't leave only a spent token on disk. Run this in one place only.

Tokens, the client secret and authorization codes are never printed.
"""
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
ENV_FILE = ROOT / ".env.local"
TOKEN_FILE = DATA / "tokens.json"
AUTHORIZE_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
BASE = "https://api.ouraring.com/v2/usercollection"
DEFAULT_REDIRECT = "http://localhost:8765/callback"
SCOPES = "daily stress"
REFRESH_MARGIN = 300            # refresh when fewer than this many seconds are left
RETRY_WAITS = (5, 15)           # 3 attempts in all, for 429, 5xx and network errors
NETWORK_ERRORS = (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError)


class NeedsLogin(Exception):
    """Oura refused the saved sign-in (or there isn't one): run `oura_sync.py login`."""


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def redact(text):
    """text with the values of tokens, codes and the client secret replaced by ***."""
    keys = r"access_token|refresh_token|client_secret|code"
    text = re.sub(rf'(["\']?(?:{keys})["\']?\s*[:=]\s*["\']?)[^"\'&\s,}}]+', r"\1***", str(text))
    return text


def read_settings(env_file=ENV_FILE):
    if not Path(env_file).exists():
        raise SystemExit(f"Missing {env_file}. Put OURA_CLIENT_ID and OURA_CLIENT_SECRET in it.")
    env = {}
    for line in Path(env_file).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("\"'")
    settings = {"client_id": env.get("OURA_CLIENT_ID", ""), "client_secret": env.get("OURA_CLIENT_SECRET", ""),
                "redirect_uri": env.get("OURA_REDIRECT_URI") or DEFAULT_REDIRECT}
    missing = [k for k in ("OURA_CLIENT_ID", "OURA_CLIENT_SECRET") if not env.get(k)]
    if missing:
        raise SystemExit(f"{' and '.join(missing)} missing or empty in {env_file}.")
    return settings


def load_tokens(path=TOKEN_FILE):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def save_tokens(tokens, path=TOKEN_FILE):
    write_private(tokens, path)


def write_private(obj, path):
    """Write JSON owner-only, so the old file stays whole until the new one is safely on disk."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def authorize_url(settings, state):
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": settings["client_id"],
        "redirect_uri": settings["redirect_uri"], "scope": SCOPES, "state": state})


def code_from_redirect(pasted, state):
    """The code in the address the browser landed on after approving."""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(pasted.strip()).query)
    if pasted.strip().startswith(AUTHORIZE_URL):
        raise ValueError(
            "That's the sign-in link itself. If the browser stays on it, Oura showed an error "
            "(often 400 invalid_request): the app's redirect URI in Oura's developer portal must be "
            f"exactly {q.get('redirect_uri', [DEFAULT_REDIRECT])[0]}. Fix it, then start again with login.")
    if "error" in q:
        raise ValueError(f"Oura said: {q['error'][0]}. Start again with login.")
    if q.get("state", [None])[0] != state:
        raise ValueError("That address isn't from this sign-in (wrong or missing state). Start again with login.")
    if not q.get("code", [""])[0]:
        raise ValueError("No code in that address. Paste the whole address from the browser's address bar.")
    return q["code"][0]


def _request(req):
    """Send req; (status, parsed JSON body). Network errors are raised."""
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
            return r.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else {}
        except ValueError:
            return e.code, {"detail": raw[:300].decode("utf-8", "replace")}


def _send(make_request):
    """Call _request with retries for 429, 5xx and network errors. (status, body)."""
    for attempt in range(len(RETRY_WAITS) + 1):
        last = attempt == len(RETRY_WAITS)
        try:
            status, body = _request(make_request())
        except NETWORK_ERRORS as e:
            if last:
                raise ApiError(0, f"Oura unreachable: {redact(e)}") from None
            time.sleep(RETRY_WAITS[attempt])
            continue
        if (status == 429 or status >= 500) and not last:
            time.sleep(RETRY_WAITS[attempt])
            continue
        return status, body


def _token_call(settings, form, path, now):
    data = urllib.parse.urlencode({**form, "client_id": settings["client_id"],
                                   "client_secret": settings["client_secret"]}).encode()
    status, body = _send(lambda: urllib.request.Request(
        TOKEN_URL, data=data, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"}))
    if status != 200 or not body.get("access_token"):
        return status, body
    save_tokens({"access_token": body["access_token"], "refresh_token": body.get("refresh_token"),
                 "expires_at": int(now() + int(body.get("expires_in", 0)))}, path)
    return status, body


def exchange_code(settings, code, path=TOKEN_FILE, now=time.time):
    status, body = _token_call(settings, {"grant_type": "authorization_code", "code": code,
                                          "redirect_uri": settings["redirect_uri"]}, path, now)
    if status != 200 or not body.get("access_token"):
        raise ApiError(status, f"Oura refused the sign-in (HTTP {status}): {redact(json.dumps(body))[:200]}")


def access_token(settings, path=TOKEN_FILE, now=time.time, force=False):
    """A current access token, refreshing (and saving the new pair) when it's nearly out,
    or when force is set (Oura rejected the one we have)."""
    tokens = load_tokens(path)
    if not tokens or not tokens.get("refresh_token"):
        raise NeedsLogin("No Oura sign-in saved")
    if not force and tokens.get("expires_at", 0) - REFRESH_MARGIN > now():
        return tokens["access_token"]
    status, body = _token_call(settings, {"grant_type": "refresh_token",
                                          "refresh_token": tokens["refresh_token"]}, path, now)
    if status in (400, 401):
        raise NeedsLogin(f"Oura refused the saved sign-in (HTTP {status})")
    if status != 200 or not body.get("access_token"):
        raise ApiError(status, f"Oura token refresh failed (HTTP {status}): {redact(json.dumps(body))[:200]}")
    return body["access_token"]


def get_all(endpoint, start, end, settings, path=TOKEN_FILE):
    """Every record of a v2 collection between start and end (dates), following next_token."""
    out, next_token, renewed = [], None, False
    while True:
        params = {"start_date": start.isoformat(), "end_date": end.isoformat()}
        if next_token:
            params["next_token"] = next_token
        url = f"{BASE}/{endpoint}?{urllib.parse.urlencode(params)}"
        token = access_token(settings, path)
        status, body = _send(lambda: urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"}))
        if status == 401 and not renewed:
            # Oura can drop an access token early: renew it once and try again.
            renewed = True
            token = access_token(settings, path, force=True)
            status, body = _send(lambda: urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"}))
        if status == 401:
            raise NeedsLogin(f"Oura refused the access token for {endpoint} (HTTP 401)")
        if status != 200:
            raise ApiError(status, f"Oura {endpoint}: HTTP {status} {redact(json.dumps(body))[:200]}")
        out += body.get("data") or []
        next_token = body.get("next_token")
        if not next_token:
            return out
