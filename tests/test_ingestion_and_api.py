from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from privacy_feed.api import create_app
from privacy_feed.config import load_settings
from privacy_feed.db import Database
from privacy_feed.fetchers import BlockedSourceError
from privacy_feed.ingest import IngestionService
from privacy_feed.models import CandidateItem


class FakeFetcher:
    def __init__(self, blocked_source: str | None = None):
        self.blocked_source = blocked_source

    def fetch_feed_candidates(self, source):
        if source.id == self.blocked_source:
            raise BlockedSourceError("Request Rejected")
        return [
            CandidateItem(
                source_id=source.id,
                title=f"{source.id} item",
                url=f"https://example.org/{source.id}/1?utm_source=rss",
                published_at="2026-02-19",
                excerpt="Privacy regulator update",
                external_id=f"{source.id}-1",
                lang_hint="en",
            )
        ]

    def fetch_html_documents(self, source):
        if source.id == self.blocked_source:
            raise BlockedSourceError("403 Forbidden")
        return {
            source.urls[0]: "<html><body><article><h2><a href='/x'>X</a></h2><p>Body</p></article></body></html>"
        }

    def fetch_article_body(self, source, url):
        return "Full body text"


class IngestionAndAPITests(unittest.TestCase):
    def _write_sources(self, path: Path):
        payload = {
            "sources": [
                {
                    "id": "rss_one",
                    "name": "RSS One",
                    "source_type": "rss",
                    "cadence": "daily",
                    "enabled": True,
                    "urls": ["https://example.org/feed.xml"],
                    "language_hint": "en",
                },
                {
                    "id": "html_one",
                    "name": "HTML One",
                    "source_type": "html",
                    "cadence": "daily",
                    "enabled": True,
                    "urls": ["https://example.org/news"],
                    "parser": "base",
                    "language_hint": "en",
                },
            ]
        }
        path.write_text(json.dumps(payload), encoding="utf-8")

    def test_ingest_and_source_health_transition(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sources_path = root / "sources.yaml"
            self._write_sources(sources_path)

            db_path = root / "data.db"
            (root / ".env").write_text(
                f"PRIVACY_FEED_DB_PATH={db_path}\nPRIVACY_FEED_SOURCES_PATH={sources_path}\n",
                encoding="utf-8",
            )

            settings = load_settings(root)
            db = Database(settings.database_path)
            self.addCleanup(db.close)
            db.init_db()

            service = IngestionService(settings, db)
            service.fetcher = FakeFetcher(blocked_source="html_one")
            summary = service.run(trigger="test", source_id=None)

            self.assertGreaterEqual(summary.new_items, 1)
            self.assertGreaterEqual(summary.errors, 1)

            health_rows = db.list_sources_health()
            by_id = {row["id"]: row for row in health_rows}
            self.assertEqual(by_id["html_one"]["health"], "manual_review_required")

    def test_api_endpoints_for_item_mutation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sources_path = root / "sources.yaml"
            self._write_sources(sources_path)

            db_path = root / "data.db"
            (root / ".env").write_text(
                f"PRIVACY_FEED_DB_PATH={db_path}\nPRIVACY_FEED_SOURCES_PATH={sources_path}\n",
                encoding="utf-8",
            )
            settings = load_settings(root)
            db = Database(settings.database_path)
            self.addCleanup(db.close)
            db.init_db()
            service = IngestionService(settings, db)
            service.fetcher = FakeFetcher()
            service.run(trigger="test")

            app = create_app(settings)
            with TestClient(app) as client:
                items_resp = client.get("/api/items?status=new")
                self.assertEqual(items_resp.status_code, 200)
                payload = items_resp.json()
                self.assertGreaterEqual(payload["count"], 1)
                item_id = payload["items"][0]["id"]

                patch_resp = client.patch(
                    f"/api/items/{item_id}",
                    json={"status": "in_review", "tags": ["enforcement", "europe"]},
                )
                self.assertEqual(patch_resp.status_code, 200)
                patched = patch_resp.json()
                self.assertEqual(patched["item"]["status"], "in_review")

                save_resp = client.patch(
                    f"/api/items/{item_id}",
                    json={"status": "saved"},
                )
                self.assertEqual(save_resp.status_code, 200)
                self.assertEqual(save_resp.json()["item"]["status"], "saved")

                hide_resp = client.patch(
                    f"/api/items/{item_id}",
                    json={"status": "hidden"},
                )
                self.assertEqual(hide_resp.status_code, 200)
                self.assertEqual(hide_resp.json()["item"]["status"], "hidden")

                hidden_resp = client.get("/api/items?status=hidden")
                self.assertEqual(hidden_resp.status_code, 200)
                hidden_ids = {item["id"] for item in hidden_resp.json()["items"]}
                self.assertIn(item_id, hidden_ids)

                new_resp = client.get("/api/items?status=new")
                self.assertEqual(new_resp.status_code, 200)
                new_ids = {item["id"] for item in new_resp.json()["items"]}
                self.assertNotIn(item_id, new_ids)

                note_resp = client.post(f"/api/items/{item_id}/notes", json={"note": "Track this for story."})
                self.assertEqual(note_resp.status_code, 200)
                notes_payload = note_resp.json()
                self.assertEqual(len(notes_payload["notes"]), 1)

                digest_resp = client.get("/api/exports/digest?period=daily&date=2026-02-19")
                self.assertEqual(digest_resp.status_code, 200)
                self.assertIn("markdown", digest_resp.json())


if __name__ == "__main__":
    unittest.main()
