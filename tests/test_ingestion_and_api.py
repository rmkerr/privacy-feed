from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from privacy_feed.api import create_app
from privacy_feed.config import load_settings
from privacy_feed.db import Database, utc_now_iso
from privacy_feed.fetchers import BlockedSourceError
from privacy_feed.ingest import IngestionService
from privacy_feed.models import CandidateItem, SourceConfig, SourceIssueState, SourceType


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

    def _build_env(self, root: Path) -> tuple[Database, IngestionService, TestClient]:
        sources_path = root / "sources.yaml"
        self._write_sources(sources_path)

        db_path = root / "data.db"
        (root / ".env").write_text(
            (
                f"PRIVACY_FEED_DB_PATH={db_path}\n"
                f"PRIVACY_FEED_SOURCES_PATH={sources_path}\n"
                "OPENAI_API_KEY=\n"
            ),
            encoding="utf-8",
        )

        settings = load_settings(root)
        db = Database(settings.database_path)
        self.addCleanup(db.close)
        db.init_db()

        service = IngestionService(settings, db)
        app = create_app(settings)
        client = TestClient(app)
        self.addCleanup(client.close)
        return db, service, client

    def test_migration_backfills_old_statuses_and_priorities(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db, _, _ = self._build_env(root)

            now = utc_now_iso()
            db.upsert_sources(
                [
                    SourceConfig(
                        id="rss_one",
                        name="RSS One",
                        source_type=SourceType.RSS,
                        cadence="daily",
                        enabled=True,
                        urls=["https://example.org/feed.xml"],
                        language_hint="en",
                    )
                ]
            )

            payload_base = {
                "source_id": "rss_one",
                "canonical_url": "https://example.org/base",
                "original_url": "https://example.org/base",
                "normalized_title": "legacy",
                "published_at": now,
                "published_date_bucket": "2026-02-19",
                "discovered_at": now,
                "reviewed_at": None,
                "lang": "en",
                "excerpt": "x",
                "excerpt_en": None,
                "body_text": None,
                "dedupe_key": "k",
                "priority": None,
                "translation_provider": None,
                "llm_rank": None,
                "llm_rank_reason": None,
                "assist_summary": None,
                "assist_angle": None,
                "is_primary": 1,
                "primary_item_id": None,
                "created_at": now,
                "updated_at": now,
            }

            first = dict(payload_base)
            first.update(
                {
                    "external_id": "legacy-1",
                    "canonical_url": "https://example.org/legacy-1",
                    "original_url": "https://example.org/legacy-1",
                    "title": "Legacy Saved",
                    "normalized_title": "legacy saved",
                    "dedupe_key": "legacy-1",
                    "status": "saved",
                }
            )
            second = dict(payload_base)
            second.update(
                {
                    "external_id": "legacy-2",
                    "canonical_url": "https://example.org/legacy-2",
                    "original_url": "https://example.org/legacy-2",
                    "title": "Legacy In Review",
                    "normalized_title": "legacy in review",
                    "dedupe_key": "legacy-2",
                    "status": "in_review",
                }
            )

            db.insert_item(first)
            db.insert_item(second)

            db.migrate_schema_and_data()
            rows = db.query_items(sort_by="discovered_at")
            statuses = {row["title"]: row["status"] for row in rows}
            priorities = {row["title"]: row.get("priority") for row in rows}
            self.assertEqual(statuses["Legacy Saved"], "triaged")
            self.assertEqual(statuses["Legacy In Review"], "shortlisted")
            self.assertEqual(priorities["Legacy Saved"], "p2")
            self.assertEqual(priorities["Legacy In Review"], "p1")

    def test_ingest_and_ops_issue_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db, service, client = self._build_env(root)

            service.fetcher = FakeFetcher(blocked_source="html_one")
            summary = service.run(trigger="test", source_id=None)
            self.assertGreaterEqual(summary.errors, 1)

            issues_resp = client.get("/api/ops/issues?state=open")
            self.assertEqual(issues_resp.status_code, 200)
            issues = issues_resp.json()["issues"]
            self.assertGreaterEqual(len(issues), 1)
            issue_id = issues[0]["id"]

            patch_resp = client.patch(
                f"/api/ops/issues/{issue_id}",
                json={
                    "state": "snoozed",
                    "severity": "high",
                    "note": "Investigating source-side block.",
                },
            )
            self.assertEqual(patch_resp.status_code, 200)
            self.assertEqual(patch_resp.json()["issue"]["state"], "snoozed")

            service.fetcher = FakeFetcher(blocked_source=None)
            service.run(trigger="test_recovery", source_id=None)

            open_issues = db.list_source_issues(state=SourceIssueState.OPEN.value)
            resolved_issues = db.list_source_issues(state=SourceIssueState.RESOLVED.value)
            self.assertEqual(len(open_issues), 0)
            self.assertGreaterEqual(len(resolved_issues), 1)

    def test_review_api_requires_priority_when_leaving_new(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, service, client = self._build_env(root)
            service.fetcher = FakeFetcher()
            service.run(trigger="test")

            items_resp = client.get("/api/items?status=new")
            self.assertEqual(items_resp.status_code, 200)
            item_id = items_resp.json()["items"][0]["id"]

            missing_priority = client.patch(
                f"/api/items/{item_id}",
                json={"status": "triaged"},
            )
            self.assertEqual(missing_priority.status_code, 422)

            valid_update = client.patch(
                f"/api/items/{item_id}",
                json={
                    "status": "triaged",
                    "priority": "p1",
                    "theme_tags": ["enforcement", "ai"],
                    "tags": ["europe", "consent"],
                    "note_append": "Potential cross-border enforcement angle.",
                },
            )
            self.assertEqual(valid_update.status_code, 200)
            payload = valid_update.json()["item"]
            self.assertEqual(payload["status"], "triaged")
            self.assertEqual(payload["priority"], "p1")
            self.assertEqual(payload["theme_tags"], ["ai", "enforcement"])
            self.assertIn("europe", payload["tags"])
            self.assertEqual(payload["notes"][0]["note"], "Potential cross-border enforcement angle.")

    def test_queue_count_decrements_after_review_update(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, service, client = self._build_env(root)
            service.fetcher = FakeFetcher()
            service.run(trigger="test")

            before = client.get("/api/items?status=new").json()["count"]
            item_id = client.get("/api/items?status=new").json()["items"][0]["id"]

            response = client.patch(
                f"/api/items/{item_id}",
                json={"status": "shortlisted", "priority": "p1"},
            )
            self.assertEqual(response.status_code, 200)

            after = client.get("/api/items?status=new").json()["count"]
            self.assertEqual(after, before - 1)

    def test_review_queue_limits_items_to_last_30_days(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db, service, client = self._build_env(root)
            service.fetcher = FakeFetcher()
            service.run(trigger="test")

            old_published_at = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
            now_iso = utc_now_iso()
            db.insert_item(
                {
                    "source_id": "rss_one",
                    "external_id": "old-item-1",
                    "canonical_url": "https://example.org/old-item",
                    "original_url": "https://example.org/old-item",
                    "title": "Too Old For Review",
                    "normalized_title": "too old for review",
                    "published_at": old_published_at,
                    "published_date_bucket": old_published_at[:10],
                    "discovered_at": old_published_at,
                    "reviewed_at": None,
                    "lang": "en",
                    "excerpt": "Old item",
                    "excerpt_en": None,
                    "body_text": None,
                    "dedupe_key": "old-item-1",
                    "status": "new",
                    "priority": None,
                    "translation_provider": None,
                    "llm_rank": None,
                    "llm_rank_reason": None,
                    "assist_summary": None,
                    "assist_angle": None,
                    "is_primary": 1,
                    "primary_item_id": None,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            )

            review_page = client.get("/review")
            self.assertEqual(review_page.status_code, 200)
            self.assertNotIn("Too Old For Review", review_page.text)

            api_items = client.get("/api/items?status=new")
            self.assertEqual(api_items.status_code, 200)
            self.assertIn("Too Old For Review", {row["title"] for row in api_items.json()["items"]})

    def test_briefs_and_assist_endpoints(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, service, client = self._build_env(root)
            service.fetcher = FakeFetcher()
            service.run(trigger="test")

            items_payload = client.get("/api/items?status=new").json()
            first_item_id = items_payload["items"][0]["id"]
            second_item_id = items_payload["items"][1]["id"]

            promote = client.patch(
                f"/api/items/{first_item_id}",
                json={"status": "story_idea", "priority": "p1"},
            )
            self.assertEqual(promote.status_code, 200)

            hide = client.patch(
                f"/api/items/{second_item_id}",
                json={"status": "hidden", "priority": "p3"},
            )
            self.assertEqual(hide.status_code, 200)

            today = datetime.now(timezone.utc).date().isoformat()
            brief_resp = client.get(f"/api/briefs/daily?date={today}")
            self.assertEqual(brief_resp.status_code, 200)
            markdown = brief_resp.json()["markdown"]
            self.assertIn("Story Ideas", markdown)

            assist_resp = client.post(f"/api/items/{first_item_id}/assist")
            self.assertEqual(assist_resp.status_code, 200)
            self.assertFalse(assist_resp.json()["available"])
            self.assertFalse(assist_resp.json()["generated"])

    def test_ui_pages_render(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, service, client = self._build_env(root)
            service.fetcher = FakeFetcher()
            service.run(trigger="test")

            review_page = client.get("/review")
            self.assertEqual(review_page.status_code, 200)
            self.assertIn("Daily Review Queue", review_page.text)

            briefs_page = client.get("/briefs")
            self.assertEqual(briefs_page.status_code, 200)
            self.assertIn("Daily Brief", briefs_page.text)

            ops_page = client.get("/ops")
            self.assertEqual(ops_page.status_code, 200)
            self.assertIn("Source Ops Queue", ops_page.text)


if __name__ == "__main__":
    unittest.main()
