"""The pull: turning Oura's records into per-day files, and the date ranges it asks for."""
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import oura_api  # noqa: E402
import oura_sync  # noqa: E402
from test_sync import SETTINGS, Folder  # noqa: E402

H = 3600


def period(day, type_="long_sleep", hours=8, hrv=45, id_=None, **extra):
    p = {"id": id_ or f"{day}-{type_}-{hours}", "day": day, "type": type_,
         "total_sleep_duration": hours * H, "deep_sleep_duration": 1 * H, "light_sleep_duration": 5 * H,
         "rem_sleep_duration": 2 * H, "awake_time": 0.5 * H, "average_hrv": hrv}
    p.update(extra)
    return p


class Transforms(unittest.TestCase):
    def test_sleep_long_sleep_only(self):
        days = oura_sync.sleep_days([{"day": "2026-12-09", "score": 82}],
                                    [period("2026-12-09", hours=8, hrv=45), period("2026-12-09", "late_nap", 1, 60),
                                     period("2026-12-09", "sleep", 0.5, 70)])
        self.assertEqual(days["2026-12-09"], {"score": 82, "hours": 8.0, "deep": 1.0, "light": 5.0, "rem": 2.0,
                                              "awake": 0.5, "hrv": 45})

    def test_sleep_two_long_sleeps_summed(self):
        days = oura_sync.sleep_days([], [period("2026-12-09", hours=3, hrv=40), period("2026-12-09", hours=4, hrv=50)])
        d = days["2026-12-09"]
        self.assertEqual((d["hours"], d["deep"], d["hrv"], d["score"]), (7.0, 2.0, 50, None))

    def test_sleep_periods_deduplicated_by_id(self):
        # chunk edges can return the same period twice; it mustn't count double
        p = period("2026-12-09", hours=8, id_="same")
        self.assertEqual(oura_sync.sleep_days([], [p, dict(p)])["2026-12-09"]["hours"], 8.0)

    def test_null_fields_are_kept_as_none(self):
        days = oura_sync.sleep_days([{"day": "2026-12-09", "score": 80}], [])
        self.assertEqual(days["2026-12-09"], {"score": 80, "hours": None, "deep": None, "light": None, "rem": None,
                                              "awake": None, "hrv": None})
        nulls = oura_sync.sleep_days([], [period("2026-12-08", average_hrv=None, deep_sleep_duration=None)])
        self.assertEqual((nulls["2026-12-08"]["hrv"], nulls["2026-12-08"]["deep"]), (None, None))
        r = oura_sync.readiness_days([{"day": "2026-12-09", "score": 77, "temperature_deviation": None,
                                       "temperature_trend_deviation": 0.12}])
        self.assertEqual(r["2026-12-09"], {"score": 77, "temp": None, "tempTrend": 0.12})
        s = oura_sync.stress_days([{"day": "2026-12-09", "stress_high": None, "recovery_high": 1800,
                                    "day_summary": None}])
        self.assertEqual(s["2026-12-09"], {"stress": None, "recovery": 30, "summary": None})

    def test_readiness_in_celsius(self):
        r = oura_sync.readiness_days([{"day": "2026-12-09", "score": 77, "temperature_deviation": 0.234,
                                       "temperature_trend_deviation": -0.1}])
        self.assertEqual(r["2026-12-09"], {"score": 77, "temp": 0.23, "tempTrend": -0.1})

    def test_stress_minutes(self):
        s = oura_sync.stress_days([{"day": "2026-12-09", "stress_high": 5400, "recovery_high": 3630,
                                    "day_summary": "restored"}])
        self.assertEqual(s["2026-12-09"], {"stress": 90, "recovery": 60, "summary": "restored"})

    def test_chunks(self):
        cs = oura_sync.chunks(date(2016, 1, 1), date(2016, 7, 1))
        self.assertEqual(cs[0][0], date(2016, 1, 1))
        self.assertEqual(cs[-1][1], date(2016, 7, 1))
        self.assertTrue(all((e - s).days <= 90 for s, e in cs))
        self.assertTrue(all(cs[i][1] == cs[i + 1][0] for i in range(len(cs) - 1)))


class FakeOura:
    """Stands in for get_all: records each call's range and returns canned records."""

    def __init__(self, records=None, fail=None):
        self.records = records or {}
        self.fail = fail
        self.calls = []

    def __call__(self, endpoint, start, end, settings, path):
        self.calls.append((endpoint, start, end))
        if self.fail:
            raise self.fail
        return [r for r in self.records.get(endpoint, []) if start.isoformat() <= r["day"] < end.isoformat()]


class Pull(Folder):
    TODAY = date(2026, 12, 10)

    def pull(self, fake, **kw):
        with mock.patch.object(oura_sync, "get_all", fake), redirect_stdout(io.StringIO()) as out:
            code = oura_sync.pull(SETTINGS, today=self.TODAY, **kw)
        return code, out.getvalue()

    def saved(self, name):
        return json.loads((self.data / f"{name}.json").read_text())

    def test_pull_ranges(self):
        fake = FakeOura()
        self.pull(fake)
        self.assertEqual({(s, e) for _, s, e in fake.calls}, {(date(2026, 12, 3), date(2026, 12, 11))})
        self.assertEqual(sorted({ep for ep, _, _ in fake.calls}), sorted(oura_sync.ENDPOINTS))
        fake = FakeOura()
        self.pull(fake, full=True)
        starts = sorted({s for _, s, _ in fake.calls})
        self.assertEqual(starts[0], date(2016, 1, 1))
        self.assertEqual(max(e for _, _, e in fake.calls), date(2026, 12, 11))
        self.assertTrue(all((e - s).days <= 90 for _, s, e in fake.calls))

    def test_pull_overwrites_recent_days_keeps_older(self):
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "sleep.json").write_text(json.dumps({"2026-11-01": {"score": 60}, "2026-12-08": {"score": 70}}))
        self.pull(FakeOura({"daily_sleep": [{"day": "2026-12-08", "score": 75}]}))
        saved = self.saved("sleep")
        self.assertEqual(saved["2026-11-01"], {"score": 60})
        self.assertEqual(saved["2026-12-08"]["score"], 75)
        self.assertEqual(list(saved), sorted(saved))

    def test_pull_prints_summary_and_status(self):
        code, out = self.pull(FakeOura({
            "daily_sleep": [{"day": "2026-12-08", "score": 75}, {"day": "2026-12-09", "score": 80}],
            "sleep": [period("2026-12-09")],
            "daily_readiness": [{"day": "2026-12-09", "score": 70, "temperature_deviation": 0.1,
                                 "temperature_trend_deviation": 0.0}],
            "daily_stress": [{"day": "2026-12-09", "stress_high": 600, "recovery_high": 0, "day_summary": "normal"}]}))
        self.assertEqual(code, 0)
        self.assertIn("Oura: 2 new days", out)
        status = self.status_file()
        self.assertTrue(status["ok"])
        self.assertEqual(status["latestDay"], "2026-12-09")
        self.assertEqual(self.saved("readiness")["2026-12-09"]["temp"], 0.1)
        self.assertEqual(self.saved("stress")["2026-12-09"]["stress"], 10)

    def test_pull_summary_counts_only_changes(self):
        # each pull re-reads the last week, so unchanged days mustn't be reported
        week = {"daily_sleep": [{"day": "2026-12-08", "score": 75}, {"day": "2026-12-09", "score": 80}]}
        self.pull(FakeOura(week))
        self.assertIn("Oura: nothing new", self.pull(FakeOura(week))[1])
        week["daily_sleep"][0]["score"] = 76
        self.assertIn("Oura: 1 day revised", self.pull(FakeOura(week))[1])
        week["daily_sleep"].append({"day": "2026-12-10", "score": 70})
        week["daily_sleep"][1]["score"] = 81
        self.assertIn("Oura: 1 new day, 1 day revised", self.pull(FakeOura(week))[1])

    def test_pull_summary_day_new_to_one_file_is_new(self):
        # today's stress can be saved before its night's sleep arrives
        self.pull(FakeOura({"daily_stress": [{"day": "2026-12-10", "stress_high": 600}]}))
        out = self.pull(FakeOura({"daily_stress": [{"day": "2026-12-10", "stress_high": 600}],
                                  "daily_sleep": [{"day": "2026-12-10", "score": 70}]}))[1]
        self.assertIn("Oura: 1 new day", out)
        self.assertNotIn("revised", out)

    def test_pull_failure_status(self):
        code, out = self.pull(FakeOura(fail=oura_api.ApiError(500, 'Oura sleep: HTTP 500 {"refresh_token": "SECRET"}')))
        self.assertEqual(code, 1)
        self.assertIn("Oura pull failed", out)
        self.assertNotIn("SECRET", out)
        self.assertFalse(self.status_file()["ok"])
        self.assertFalse((self.data / "sleep.json").exists())

    def test_pull_command_arguments(self):
        calls = []
        with mock.patch.object(oura_sync, "pull", lambda s, **kw: calls.append(kw) or 0):
            self.assertEqual(self.run_main("pull")[0], 0)
            self.assertEqual(self.run_main("pull", "--days", "30")[0], 0)
            self.assertEqual(self.run_main("pull", "--full")[0], 0)
            self.assertEqual(self.run_main("pull", "--days", "x")[0], 2)
        self.assertEqual(calls, [{}, {"days": 30}, {"full": True}])

    def test_pull_needs_login(self):
        with mock.patch.object(oura_sync, "get_all", FakeOura(fail=oura_api.NeedsLogin("refused"))):
            code, out = self.run_main("pull")
        self.assertEqual(code, 2)
        self.assertTrue(self.status_file()["needsLogin"])
        self.assertIn("Oura sign-in refused", out)


if __name__ == "__main__":
    unittest.main()
