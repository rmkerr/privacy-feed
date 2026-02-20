from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from privacy_feed.db import Database, utc_now_iso
from privacy_feed.models import SourceConfig, SourceType
from privacy_feed.normalize import canonicalize_url, compute_dedupe_key, normalize_title


class NormalizeAndDedupeTests(unittest.TestCase):
    def test_canonicalize_url_removes_tracking(self):
        url = "HTTPS://example.org/path/?utm_source=x&fbclid=abc&id=1"
        canonical = canonicalize_url(url)
        self.assertEqual(canonical, "https://example.org/path?id=1")

    def test_compute_dedupe_key_stable(self):
        title = normalize_title("A New Privacy Action")
        key1 = compute_dedupe_key(title, "https://example.org/a", "2026-02-19")
        key2 = compute_dedupe_key(title, "https://example.org/a", "2026-02-19")
        self.assertEqual(key1, key2)

    def test_find_title_duplicate(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.db"
            db = Database(db_path)
            self.addCleanup(db.close)
            db.init_db()
            now = utc_now_iso()
            db.upsert_sources(
                [
                    SourceConfig(
                        id="s1",
                        name="Source One",
                        source_type=SourceType.RSS,
                        cadence="daily",
                        enabled=True,
                        urls=[],
                        language_hint="en",
                    )
                ]
            )
            payload = {
                "source_id": "s1",
                "external_id": "e1",
                "canonical_url": "https://example.org/p1",
                "original_url": "https://example.org/p1",
                "title": "Privacy update",
                "normalized_title": "privacy update",
                "published_at": now,
                "published_date_bucket": "2026-02-19",
                "discovered_at": now,
                "lang": "en",
                "excerpt": "x",
                "excerpt_en": None,
                "body_text": None,
                "dedupe_key": "k1",
                "status": "new",
                "translation_provider": None,
                "llm_rank": None,
                "llm_rank_reason": None,
                "is_primary": 1,
                "primary_item_id": None,
                "created_at": now,
                "updated_at": now,
            }
            db.insert_item(payload)
            dup = db.find_title_duplicate("s1", "privacy update", "2026-02-19")
            self.assertIsNotNone(dup)


if __name__ == "__main__":
    unittest.main()
