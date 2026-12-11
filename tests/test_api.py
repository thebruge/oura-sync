"""oura_api: tokens, sign-in and GET calls, with the network replaced by a fake."""
import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import oura_api  # noqa: E402

SETTINGS = {"client_id": "cid", "client_secret": "csecret", "redirect_uri": "http://localhost:8765/callback"}


class FakeNetwork:
    """Stands in for oura_api._request: hands out queued (status, body) answers,
    or raises a queued exception, and records every request."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, req):
        self.requests.append(req)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def form(self, i):
        return {k: v[0] for k, v in parse_qs(self.requests[i].data.decode()).items()}

    def query(self, i):
        return {k: v[0] for k, v in parse_qs(urlsplit(self.requests[i].full_url).query).items()}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "data" / "tokens.json"
        self.sleeps = []
        patcher = mock.patch.object(oura_api.time, "sleep", self.sleeps.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def net(self, *answers):
        fake = FakeNetwork(*answers)
        patcher = mock.patch.object(oura_api, "_request", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake


class Tokens(Base):
    def test_save_tokens_is_atomic_and_private(self):
        oura_api.save_tokens({"access_token": "A", "refresh_token": "R", "expires_at": 1}, self.path)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(self.path.read_text())["refresh_token"], "R")
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["tokens.json"])

    def test_failed_save_keeps_old_tokens(self):
        old = {"access_token": "A1", "refresh_token": "R1", "expires_at": 1}
        oura_api.save_tokens(old, self.path)
        with mock.patch.object(oura_api.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                oura_api.save_tokens({"access_token": "A2", "refresh_token": "R2", "expires_at": 2}, self.path)
        self.assertEqual(oura_api.load_tokens(self.path), old)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["tokens.json"])

    def test_access_token_reused_while_fresh(self):
        oura_api.save_tokens({"access_token": "A1", "refresh_token": "R1", "expires_at": 1000 + 3600}, self.path)
        fake = self.net()
        self.assertEqual(oura_api.access_token(SETTINGS, self.path, now=lambda: 1000), "A1")
        self.assertEqual(fake.requests, [])

    def test_refresh_saves_new_pair_before_returning(self):
        oura_api.save_tokens({"access_token": "A1", "refresh_token": "R1", "expires_at": 1000 + 100}, self.path)
        fake = self.net((200, {"access_token": "A2", "refresh_token": "R2", "expires_in": 86400}))
        self.assertEqual(oura_api.access_token(SETTINGS, self.path, now=lambda: 1000), "A2")
        saved = oura_api.load_tokens(self.path)
        self.assertEqual(saved["refresh_token"], "R2")
        self.assertEqual(saved["expires_at"], 1000 + 86400)
        self.assertEqual(fake.requests[0].full_url, oura_api.TOKEN_URL)
        form = fake.form(0)
        self.assertEqual(form["grant_type"], "refresh_token")
        self.assertEqual(form["refresh_token"], "R1")
        self.assertEqual(form["client_id"], "cid")

    def test_refused_refresh_needs_login(self):
        oura_api.save_tokens({"access_token": "A1", "refresh_token": "R1", "expires_at": 0}, self.path)
        self.net((400, {"error": "invalid_grant"}))
        with self.assertRaises(oura_api.NeedsLogin):
            oura_api.access_token(SETTINGS, self.path, now=lambda: 1000)
        self.assertEqual(oura_api.load_tokens(self.path)["refresh_token"], "R1")

    def test_no_tokens_needs_login(self):
        with self.assertRaises(oura_api.NeedsLogin):
            oura_api.access_token(SETTINGS, self.path, now=lambda: 1000)


class SignIn(Base):
    def test_authorize_url(self):
        url = oura_api.authorize_url(SETTINGS, "s1")
        self.assertTrue(url.startswith(oura_api.AUTHORIZE_URL + "?"))
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        self.assertEqual(q, {"response_type": "code", "client_id": "cid", "redirect_uri": SETTINGS["redirect_uri"],
                             "scope": oura_api.SCOPES, "state": "s1"})

    def test_scopes_cover_sleep_readiness_and_stress(self):
        # Oura gives stress its own scope; "daily" alone covers sleep and readiness.
        self.assertEqual(set(oura_api.SCOPES.split()), {"daily", "stress"})

    def test_code_from_redirect(self):
        self.assertEqual(oura_api.code_from_redirect("http://localhost:8765/callback?code=abc&state=s1", "s1"), "abc")
        self.assertEqual(oura_api.code_from_redirect("  http://localhost:8765/callback?state=s1&code=abc\n", "s1"), "abc")

    def test_code_from_redirect_rejects_bad_state(self):
        for pasted in ["http://localhost:8765/callback?code=abc&state=s2",
                       "http://localhost:8765/callback?state=s1",
                       "http://localhost:8765/callback?error=access_denied&state=s1",
                       "not an address"]:
            with self.subTest(pasted=pasted), self.assertRaises(ValueError):
                oura_api.code_from_redirect(pasted, "s1")

    def test_pasting_the_sign_in_link_says_so(self):
        # Oura shows its own error page at the link (e.g. a redirect URI it doesn't know),
        # so the address bar never changes; say what to check.
        with self.assertRaises(ValueError) as e:
            oura_api.code_from_redirect(oura_api.authorize_url(SETTINGS, "s1"), "s1")
        self.assertIn("redirect URI", str(e.exception))
        self.assertIn(SETTINGS["redirect_uri"], str(e.exception))

    def test_exchange_code_saves_tokens(self):
        fake = self.net((200, {"access_token": "A", "refresh_token": "R", "expires_in": 86400}))
        oura_api.exchange_code(SETTINGS, "abc", self.path, now=lambda: 1000)
        self.assertEqual(oura_api.load_tokens(self.path), {"access_token": "A", "refresh_token": "R", "expires_at": 87400})
        form = fake.form(0)
        self.assertEqual((form["grant_type"], form["code"], form["redirect_uri"]),
                         ("authorization_code", "abc", SETTINGS["redirect_uri"]))

    def test_exchange_code_refused(self):
        self.net((400, {"error": "invalid_grant"}))
        with self.assertRaises(oura_api.ApiError):
            oura_api.exchange_code(SETTINGS, "abc", self.path, now=lambda: 1000)
        self.assertIsNone(oura_api.load_tokens(self.path))


class Settings(unittest.TestCase):
    def test_reads_env_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env.local"
            env.write_text('OURA_CLIENT_ID=cid\nOURA_CLIENT_SECRET="sec"\n')
            self.assertEqual(oura_api.read_settings(env),
                             {"client_id": "cid", "client_secret": "sec", "redirect_uri": oura_api.DEFAULT_REDIRECT})
            env.write_text("OURA_CLIENT_ID=cid\nOURA_CLIENT_SECRET=sec\nOURA_REDIRECT_URI=http://x/cb\n")
            self.assertEqual(oura_api.read_settings(env)["redirect_uri"], "http://x/cb")

    def test_missing_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env.local"
            env.write_text("OURA_CLIENT_ID=cid\n")
            with self.assertRaises(SystemExit):
                oura_api.read_settings(env)
            with self.assertRaises(SystemExit):
                oura_api.read_settings(Path(tmp) / "missing")


class Get(Base):
    def setUp(self):
        super().setUp()
        oura_api.save_tokens({"access_token": "A1", "refresh_token": "R1", "expires_at": 9e12}, self.path)

    def get(self):
        return oura_api.get_all("daily_sleep", date(2026, 12, 1), date(2026, 12, 8), SETTINGS, self.path)

    def test_get_all_follows_next_token(self):
        fake = self.net((200, {"data": [{"day": "a"}, {"day": "b"}], "next_token": "T"}),
                        (200, {"data": [{"day": "c"}], "next_token": None}))
        self.assertEqual([r["day"] for r in self.get()], ["a", "b", "c"])
        self.assertEqual(urlsplit(fake.requests[0].full_url).path, "/v2/usercollection/daily_sleep")
        self.assertEqual(fake.query(0), {"start_date": "2026-12-01", "end_date": "2026-12-08"})
        self.assertEqual(fake.query(1)["next_token"], "T")
        self.assertEqual(fake.requests[0].get_header("Authorization"), "Bearer A1")

    def test_get_all_retries_503_then_succeeds(self):
        self.net((503, {}), (200, {"data": [], "next_token": None}))
        self.assertEqual(self.get(), [])
        self.assertEqual(self.sleeps, [5])

    def test_get_all_retries_network_errors(self):
        import urllib.error
        self.net(urllib.error.URLError("down"), TimeoutError(), (200, {"data": [{"day": "a"}]}))
        self.assertEqual(len(self.get()), 1)
        self.assertEqual(self.sleeps, [5, 15])

    def test_get_all_gives_up_after_three_tries(self):
        self.net((429, {}), (500, {}), (502, {}))
        with self.assertRaises(oura_api.ApiError) as e:
            self.get()
        self.assertEqual(e.exception.status, 502)

    def test_get_all_404_raises_api_error_without_retry(self):
        fake = self.net((404, {"detail": "Not Found"}))
        with self.assertRaises(oura_api.ApiError) as e:
            self.get()
        self.assertEqual(e.exception.status, 404)
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(self.sleeps, [])

    def test_get_401_refreshes_once_and_retries(self):
        # Oura can drop an access token before it expires; a refresh fixes that
        fake = self.net((401, {}), (200, {"access_token": "A2", "refresh_token": "R2", "expires_in": 86400}),
                        (200, {"data": [{"day": "a"}]}))
        self.assertEqual(len(self.get()), 1)
        self.assertEqual(fake.requests[2].get_header("Authorization"), "Bearer A2")
        self.assertEqual(oura_api.load_tokens(self.path)["refresh_token"], "R2")

    def test_get_401_after_refresh_needs_login(self):
        self.net((401, {}), (200, {"access_token": "A2", "refresh_token": "R2", "expires_in": 86400}), (401, {}))
        with self.assertRaises(oura_api.NeedsLogin):
            self.get()

    def test_get_401_and_refused_refresh_needs_login(self):
        self.net((401, {}), (400, {"error": "invalid_grant"}))
        with self.assertRaises(oura_api.NeedsLogin):
            self.get()


class Redact(unittest.TestCase):
    def test_redact(self):
        out = oura_api.redact('{"access_token": "x1", "refresh_token": "y1"} code=z1&client_secret=w1 '
                              "access_token='q1'")
        for secret in ["x1", "y1", "z1", "w1", "q1"]:
            self.assertNotIn(secret, out)
        self.assertIn("access_token", out)


if __name__ == "__main__":
    unittest.main()
