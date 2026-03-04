from __future__ import annotations

import unittest

from privacy_feed.briefs import build_brief, resolve_brief_window
from privacy_feed.models import ItemStatus


class FakeBriefDb:
    def __init__(self, item: dict, notes: list[dict]):
        self._item = item
        self._notes = notes

    def list_items_for_brief(self, _start_iso: str, _end_iso: str) -> list[dict]:
        return [self._item]

    def get_item_notes(self, _item_id: int) -> list[dict]:
        return self._notes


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


class BuildBriefTests(unittest.TestCase):
    def test_build_brief_includes_notes_and_no_excerpts(self):
        db = FakeBriefDb(
            item={
                "id": 10,
                "status": ItemStatus.LINKABLE.value,
                "title": "Important update",
                "source_id": "source_a",
                "source_name": "Source A",
                "published_at": "2026-02-22T12:00:00+00:00",
                "discovered_at": "2026-02-22T12:00:00+00:00",
                "canonical_url": "https://example.com/update",
                "original_url": "https://example.com/update",
                "assist_summary": "Generated summary that should not appear by default.",
                "page_summary_en": None,
                "excerpt": "Legacy excerpt text",
                "excerpt_en": "Legacy translated excerpt text",
            },
            notes=[
                {"note": "Regulatory angle worth tracking.", "created_at": "2026-02-23T00:00:00+00:00"},
                {"note": "Mention this in upcoming brief.", "created_at": "2026-02-24T00:00:00+00:00"},
            ],
        )
        brief = build_brief(
            db,
            window="day",
            anchor_date="2026-02-22",
            include_ai_summaries=False,
        )

        markdown = str(brief["markdown"])
        self.assertIn("Note (2026-02-23): Regulatory angle worth tracking.", markdown)
        self.assertIn("Note (2026-02-24): Mention this in upcoming brief.", markdown)
        self.assertNotIn("Excerpt:", markdown)
        self.assertNotIn("AI Summary:", markdown)

    def test_build_brief_can_include_ai_summaries(self):
        db = FakeBriefDb(
            item={
                "id": 11,
                "status": ItemStatus.FEATURED.value,
                "title": "AI item",
                "source_id": "source_b",
                "source_name": "Source B",
                "published_at": "2026-02-22T12:00:00+00:00",
                "discovered_at": "2026-02-22T12:00:00+00:00",
                "canonical_url": "https://example.com/ai-item",
                "original_url": "https://example.com/ai-item",
                "assist_summary": "Concise AI summary.",
                "page_summary_en": None,
                "excerpt": "Legacy excerpt text",
                "excerpt_en": None,
            },
            notes=[],
        )
        brief = build_brief(
            db,
            window="day",
            anchor_date="2026-02-22",
            include_ai_summaries=True,
        )

        markdown = str(brief["markdown"])
        self.assertIn("AI Summary: Concise AI summary.", markdown)
        self.assertNotIn("Excerpt:", markdown)


if __name__ == "__main__":
    unittest.main()
