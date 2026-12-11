"""oura_sync commands: login, probe, status, and the sign-in-needed path."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import oura_api  # noqa: E402
import oura_sync  # noqa: E402

SETTINGS = {"client_id": "cid", "client_secret": "csecret", "redirect_uri": "http://localhost:8765/callback"}


class Folder(unittest.TestCase):
    """Points oura_sync at a temporary data folder and .env.local."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data"
        env = self.root / ".env.local"
        env.write_text("OURA_CLIENT_ID=cid\nOURA_CLIENT_SECRET=csecret\n")
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.multiple(
            oura_sync, ENV_FILE=env, TOKEN_FILE=self.data / "tokens.json", STATUS_FILE=self.data / "status.json",
            FILES={k: self.data / f"{k}.json" for k in ("sleep", "readiness", "stress")}))
        stack.enter_context(mock.patch.object(oura_api.time, "sleep", lambda s: None))

    def run_main(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = oura_sync.main(list(argv))
        return code, out.getvalue()

    def status_file(self):
        return json.loads((self.data / "status.json").read_text())


class Login(Folder):
    def test_login_saves_tokens(self):
        printed = []

        def answer(prompt=""):
            url = next(l for l in printed if l.startswith(oura_api.AUTHORIZE_URL))
            state = parse_qs(urlsplit(url).query)["state"][0]
            return f"http://localhost:8765/callback?code=abc&state={state}"

        net = mock.Mock(return_value=(200, {"access_token": "A", "refresh_token": "R", "expires_in": 86400}))
        with mock.patch("builtins.print", lambda *a, **k: printed.append(" ".join(map(str, a)))), \
                mock.patch("builtins.input", answer), mock.patch.object(oura_api, "_request", net):
            self.assertEqual(oura_sync.login(SETTINGS), 0)
        self.assertEqual(oura_api.load_tokens(self.data / "tokens.json")["refresh_token"], "R")
        self.assertTrue(self.status_file()["ok"])
        self.assertFalse(any("abc" in l or "csecret" in l for l in printed))

    def test_login_bad_paste_changes_nothing(self):
        oura_api.save_tokens({"access_token": "A1", "refresh_token": "R1", "expires_at": 1}, self.data / "tokens.json")
        before = (self.data / "tokens.json").read_bytes()
        net = mock.Mock()
        with redirect_stdout(io.StringIO()) as out, mock.patch("builtins.input", lambda p="": "http://localhost:8765/callback?code=abc&state=wrong"), \
                mock.patch.object(oura_api, "_request", net):
            self.assertEqual(oura_sync.login(SETTINGS), 2)
        self.assertEqual((self.data / "tokens.json").read_bytes(), before)
        net.assert_not_called()
        self.assertIn("isn't from this sign-in", out.getvalue())


class NeedsLogin(Folder):
    def test_needs_login_sets_status(self):
        code, out = self.run_main("probe")
        self.assertEqual(code, 2)
        self.assertTrue(self.status_file()["needsLogin"])
        self.assertFalse(self.status_file()["ok"])
        self.assertIn("Oura sign-in refused", out)
        self.assertIn("oura_sync.py login", out)


class Probe(Folder):
    def test_probe_prints_field_names_not_values(self):
        records = {
            "daily_sleep": [{"day": "2026-12-09", "score": 81, "contributors": {"deep_sleep": 70}}],
            "sleep": [{"day": "2026-12-09", "type": "long_sleep", "bedtime_start": "2026-12-08T23:10:00-05:00",
                       "bedtime_end": "2026-12-09T06:55:00-05:00", "average_hrv": 47}],
            "daily_readiness": [], "daily_stress": [],
        }
        with mock.patch.object(oura_sync, "get_all", lambda ep, *a, **k: records[ep]):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(oura_sync.probe(SETTINGS, today=date(2026, 12, 10)), 0)
        text = out.getvalue()
        for name in ["daily_sleep: 1 records", "contributors", "deep_sleep", "score", "average_hrv",
                     "2026-12-09 long_sleep 2026-12-08T23:10:00-05:00 → 2026-12-09T06:55:00-05:00",
                     "daily_stress: 0 records"]:
            self.assertIn(name, text)
        for value in ["81", "70", "47"]:
            self.assertNotIn(value, text)

    def test_probe_reports_http_errors_and_carries_on(self):
        def get(ep, *a, **k):
            if ep == "daily_stress":
                raise oura_api.ApiError(403, "Oura daily_stress: HTTP 403")
            return []
        with mock.patch.object(oura_sync, "get_all", get), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(oura_sync.probe(SETTINGS, today=date(2026, 12, 10)), 1)
        self.assertIn("daily_stress: HTTP 403", out.getvalue())
        self.assertIn("daily_readiness: 0 records", out.getvalue())


class Status(Folder):
    def test_status_redacts_error(self):
        oura_sync.write_status(False, error='{"refresh_token": "SECRET"}')
        self.assertNotIn("SECRET", (self.data / "status.json").read_text())

    def test_status_keeps_latest_day(self):
        oura_sync.write_status(True, latest_day="2026-12-09")
        oura_sync.write_status(False, error="HTTP 500")
        self.assertEqual(self.status_file()["latestDay"], "2026-12-09")

    def test_status_command(self):
        oura_sync.write_status(True, latest_day="2026-12-09")
        self.data.joinpath("sleep.json").write_text(json.dumps({"2026-12-01": {}, "2026-12-09": {}}))
        code, out = self.run_main("status")
        self.assertEqual(code, 0)
        self.assertIn("sleep: 2 days, 2026-12-01 – 2026-12-09", out)
        self.assertIn("readiness: no data", out)

    def test_unknown_command(self):
        code, out = self.run_main("frobnicate")
        self.assertEqual(code, 2)
        self.assertIn("login", out)


if __name__ == "__main__":
    unittest.main()
