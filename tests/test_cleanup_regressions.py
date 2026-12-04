"""Regressions for bugs found in the code audit: cookie security flag and the weekly chart."""
from datetime import date
import importlib
import os
import unittest
from unittest.mock import patch

from services import dashboard_service


def load_app(**environment):
    with patch.dict(os.environ, {"SECRET_KEY": "synthetic-test-key", **environment}, clear=True), \
            patch("dotenv.load_dotenv", return_value=False):
        return importlib.reload(importlib.import_module("app"))


class SecureCookieSettingTests(unittest.TestCase):
    def tearDown(self):
        load_app()  # leave a default app module for the other tests

    def test_secure_cookies_1_sends_cookies_over_https_only(self):
        config = load_app(SECURE_COOKIES="1").app.config

        self.assertTrue(config["SESSION_COOKIE_SECURE"])
        self.assertTrue(config["REMEMBER_COOKIE_SECURE"])

    def test_secure_cookies_0_or_unset_allows_plain_http_for_local_work(self):
        for environment in ({"SECURE_COOKIES": "0"}, {}):
            with self.subTest(environment=environment):
                config = load_app(**environment).app.config

                self.assertFalse(config["SESSION_COOKIE_SECURE"])
                self.assertFalse(config["REMEMBER_COOKIE_SECURE"])


class WeeklyApplicationCountTests(unittest.TestCase):
    TODAY = date(2026, 12, 2)  # a Wednesday

    def test_twelve_weeks_from_monday_with_quiet_weeks_as_zero(self):
        weeks = dashboard_service.weekly_counts(
            {date(2026, 12, 1): 1, date(2026, 11, 30): 1, date(2026, 11, 20): 3}, self.TODAY)

        self.assertEqual(len(weeks), dashboard_service.CHART_WEEKS)
        self.assertEqual(weeks[0]["week_start"], date(2026, 9, 14))
        self.assertEqual(weeks[-1], {"week_start": date(2026, 11, 30), "cnt": 2})
        self.assertEqual(weeks[-2], {"week_start": date(2026, 11, 23), "cnt": 0})
        self.assertEqual(weeks[-3], {"week_start": date(2026, 11, 16), "cnt": 3})
        self.assertTrue(all(week["week_start"].weekday() == 0 for week in weeks))

    def test_no_applications_in_range_keeps_the_empty_state(self):
        self.assertEqual(dashboard_service.weekly_counts({}, self.TODAY), [])

    def test_dates_outside_the_twelve_weeks_are_ignored(self):
        weeks = dashboard_service.weekly_counts({date(2026, 9, 13): 5, date(2027, 1, 1): 4}, self.TODAY)

        self.assertEqual(weeks, [])


if __name__ == "__main__":
    unittest.main()
