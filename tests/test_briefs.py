from __future__ import annotations

import unittest

from privacy_feed.briefs import resolve_brief_window


class BriefWindowTests(unittest.TestCase):
    def test_this_week_window_starts_on_monday(self):
        window = resolve_brief_window(window="this_week", anchor_date="2026-02-22")
        self.assertEqual(window["start_date"], "2026-02-16")
        self.assertEqual(window["end_date"], "2026-02-22")

    def test_custom_window_uses_explicit_dates(self):
        window = resolve_brief_window(
            window="custom",
            anchor_date="2026-02-22",
            start_date="2026-02-01",
            end_date="2026-02-10",
        )
        self.assertEqual(window["start_date"], "2026-02-01")
        self.assertEqual(window["end_date"], "2026-02-10")

    def test_custom_window_requires_start_and_end(self):
        with self.assertRaisesRegex(ValueError, "start_date and end_date are required"):
            resolve_brief_window(window="custom", anchor_date="2026-02-22", start_date="2026-02-01")


if __name__ == "__main__":
    unittest.main()
