"""Tracker column filters apply when a value is chosen; there is no visible 'Apply filters' button.

Keyboard behaviour (arrows browse, Enter or leaving the field applies) lives in static/js/tracker.js;
these tests pin the markup that script and the no-JavaScript fallback rely on.
"""
from datetime import datetime
import re
import unittest
from unittest.mock import patch

import test_add_interview


class TrackerFilterTests(unittest.TestCase):
    setUp = test_add_interview.AddInterviewTests.setUp

    def table_head(self):
        with patch("tracker_data._now_utc", return_value=datetime(2026, 7, 10)):
            html = self.client.get("/tracker").get_data(as_text=True)
        return html[html.index('<thead'):html.index('</thead>')]

    def test_every_column_filter_applies_on_its_own(self):
        head = self.table_head()

        for name in ("company", "role", "status"):
            with self.subTest(name=name):
                select = re.search(rf'<select name="{name}"[^>]*>', head).group(0)
                self.assertIn("data-auto-submit", select)

    def test_the_apply_button_is_only_a_no_javascript_fallback(self):
        head = self.table_head()

        outside_noscript = re.sub(r"<noscript>.*?</noscript>", "", head, flags=re.S)
        self.assertNotIn("Apply filters", outside_noscript)
        self.assertRegex(head, r'<noscript>\s*<button type="submit"[^>]*>Apply filters</button>\s*</noscript>')

    def test_clear_filters_still_shows_while_a_filter_is_on(self):
        with patch("tracker_data._now_utc", return_value=datetime(2026, 7, 10)):
            html = self.client.get("/tracker?status=Applied").get_data(as_text=True)

        self.assertIn('class="clear-filters', html)


if __name__ == "__main__":
    unittest.main()
