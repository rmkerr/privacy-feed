from __future__ import annotations

import json
import sqlite3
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
    def _write_sources(self, path: Path, rss_metadata: dict | None = None):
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
                    "metadata": rss_metadata or {},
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

    def _build_env(self, root: Path, rss_metadata: dict | None = None) -> tuple[Database, IngestionService, TestClient]:
        sources_path = root / "sources.yaml"
        self._write_sources(sources_path, rss_metadata=rss_metadata)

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

    def test_metadata_can_disable_article_body_fetch(self):
        class CountingFetcher(FakeFetcher):
            def __init__(self):
                super().__init__()
                self.article_body_calls = 0

            def fetch_article_body(self, source, url):
                self.article_body_calls += 1
                return super().fetch_article_body(source, url)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, service, _ = self._build_env(root, rss_metadata={"fetch_article_body": False})

            fetcher = CountingFetcher()
            service.fetcher = fetcher
            service.run(trigger="test", source_id="rss_one")

            self.assertEqual(fetcher.article_body_calls, 0)

    def test_metadata_can_limit_article_body_fetch_to_recent_items(self):
        class RecencyFetcher(FakeFetcher):
            def __init__(self):
                super().__init__()
                self.article_body_calls = 0

            def fetch_feed_candidates(self, source):
                now = datetime.now(timezone.utc)
                recent = (now - timedelta(hours=12)).isoformat()
                stale = (now - timedelta(days=10)).isoformat()
                return [
                    CandidateItem(
                        source_id=source.id,
                        title="Recent item",
                        url="https://example.org/recent",
                        published_at=recent,
                        excerpt="Recent privacy update",
                        external_id="recent-1",
                        lang_hint="en",
                    ),
                    CandidateItem(
                        source_id=source.id,
                        title="Old item",
                        url="https://example.org/old",
                        published_at=stale,
                        excerpt="Older privacy update",
                        external_id="old-1",
                        lang_hint="en",
                    ),
                ]

            def fetch_article_body(self, source, url):
                self.article_body_calls += 1
                return super().fetch_article_body(source, url)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, service, _ = self._build_env(root, rss_metadata={"fetch_article_body_max_age_days": 2})

            fetcher = RecencyFetcher()
            service.fetcher = fetcher
            service.run(trigger="test", source_id="rss_one")

            self.assertEqual(fetcher.article_body_calls, 1)

    def test_discards_body_text_when_title_mismatch_but_excerpt_matches(self):
        class MismatchBodyFetcher(FakeFetcher):
            def fetch_feed_candidates(self, source):
                return [
                    CandidateItem(
                        source_id=source.id,
                        title="FTC Issues COPPA Policy Statement to Protect Children Online",
                        url="https://example.org/coppa-policy-statement",
                        published_at="2026-02-25T12:00:00+00:00",
                        excerpt="Policy statement announces COPPA enforcement approach for age verification technologies.",
                        external_id="coppa-1",
                        lang_hint="en",
                    )
                ]

            def fetch_article_body(self, source, url):
                return (
                    "Competition Matters How Loyalty Discounts Between Firms Harm Competition "
                    "When There Are Network Effects: FTC v. Surescripts"
                )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db, service, _ = self._build_env(root)
            service.fetcher = MismatchBodyFetcher()
            service.run(trigger="test", source_id="rss_one")

            rows = db.query_items(status="new", source="rss_one")
            self.assertEqual(len(rows), 1)
            self.assertIsNone(rows[0]["body_text"])

    def test_metadata_can_limit_ingestion_to_recent_items(self):
        class AgeGateFetcher(FakeFetcher):
            def fetch_feed_candidates(self, source):
                now = datetime.now(timezone.utc)
                recent = (now - timedelta(days=5)).isoformat()
                stale = (now - timedelta(days=60)).isoformat()
                return [
                    CandidateItem(
                        source_id=source.id,
                        title="Recent item",
                        url="https://example.org/recent",
                        published_at=recent,
                        excerpt="Recent privacy update",
                        external_id="recent-1",
                        lang_hint="en",
                    ),
                    CandidateItem(
                        source_id=source.id,
                        title="Stale item",
                        url="https://example.org/stale",
                        published_at=stale,
                        excerpt="Older privacy update",
                        external_id="stale-1",
                        lang_hint="en",
                    ),
                    CandidateItem(
                        source_id=source.id,
                        title="Undated archive item 2004-2005",
                        url="https://example.org/archive/2004-2005/item",
                        published_at=None,
                        excerpt="Archive item",
                        external_id="archive-1",
                        lang_hint="en",
                    ),
                    CandidateItem(
                        source_id=source.id,
                        title="Undated item without year",
                        url="https://example.org/archive/undated-item",
                        published_at=None,
                        excerpt="Undated item",
                        external_id="undated-1",
                        lang_hint="en",
                    ),
                ]

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db, service, _ = self._build_env(
                root,
                rss_metadata={"max_item_age_days": 30, "drop_undated_when_max_age": True},
            )
            service.fetcher = AgeGateFetcher()
            service.run(trigger="test", source_id="rss_one")

            rows = db.query_items(status="new", source="rss_one", sort_by="published_at", date_field="published_at")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["title"], "Recent item")

    def test_migration_remaps_legacy_statuses_drops_priority_and_preserves_tags(self):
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
            third = dict(payload_base)
            third.update(
                {
                    "external_id": "legacy-3",
                    "canonical_url": "https://example.org/legacy-3",
                    "original_url": "https://example.org/legacy-3",
                    "title": "Legacy Unknown",
                    "normalized_title": "legacy unknown",
                    "dedupe_key": "legacy-3",
                    "status": "forgotten",
                }
            )

            first_id = db.insert_item(first)
            db.insert_item(second)
            db.insert_item(third)
            db.set_item_review(
                item_id=first_id,
                status=None,
                tags=["forgotten"],
                theme_tags=["enforcement"],
                note_append=None,
            )

            db.migrate_schema_and_data()
            rows = db.query_items(sort_by="discovered_at")
            statuses = {row["title"]: row["status"] for row in rows}
            self.assertEqual(statuses["Legacy Saved"], "linkable")
            self.assertEqual(statuses["Legacy In Review"], "linkable")
            self.assertEqual(statuses["Legacy Unknown"], "linkable")
            self.assertEqual(db.get_item_tags(first_id), ["forgotten"])
            self.assertEqual(db.get_item_theme_tags(first_id), ["enforcement"])

            with sqlite3.connect(root / "data.db") as connection:
                column_rows = connection.execute("PRAGMA table_info(items)").fetchall()
            column_names = {row[1] for row in column_rows}
            self.assertNotIn("priority", column_names)

    def test_migration_hides_old_undated_canada_items(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db, _, _ = self._build_env(root)

            db.upsert_sources(
                [
                    SourceConfig(
                        id="opc_canada",
                        name="Office of the Privacy Commissioner of Canada",
                        source_type=SourceType.RSS,
                        cadence="daily",
                        enabled=True,
                        urls=["https://example.org/opc/rss.xml"],
                        language_hint="en",
                    )
                ]
            )

            now_iso = utc_now_iso()
            item_id = db.insert_item(
                {
                    "source_id": "opc_canada",
                    "external_id": "old-canada-1",
                    "canonical_url": "https://example.org/completed-contributions-program-projects/2004-2005/p_200405_08",
                    "original_url": "https://example.org/completed-contributions-program-projects/2004-2005/p_200405_08",
                    "title": "Legacy Canada Project 2004-2005",
                    "normalized_title": "legacy canada project 20042005",
                    "published_at": None,
                    "published_date_bucket": None,
                    "discovered_at": now_iso,
                    "reviewed_at": None,
                    "lang": "en",
                    "excerpt": "Old archive entry",
                    "excerpt_en": None,
                    "body_text": None,
                    "dedupe_key": "old-canada-1",
                    "status": "new",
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

            db.migrate_schema_and_data()
            updated = db.get_item(item_id)
            self.assertIsNotNone(updated)
            self.assertEqual(updated["status"], "hidden")
            self.assertIsNotNone(updated["published_at"])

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

    def test_review_api_rejects_priority_and_updates_without_it(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, service, client = self._build_env(root)
            service.fetcher = FakeFetcher()
            service.run(trigger="test")

            items_resp = client.get("/api/items?status=new")
            self.assertEqual(items_resp.status_code, 200)
            item_id = items_resp.json()["items"][0]["id"]

            rejected_priority = client.patch(
                f"/api/items/{item_id}",
                json={"status": "linkable", "priority": "p1"},
            )
            self.assertEqual(rejected_priority.status_code, 422)

            valid_update = client.patch(
                f"/api/items/{item_id}",
                json={
                    "status": "linkable",
                    "theme_tags": ["enforcement", "ai"],
                    "tags": ["europe", "consent"],
                    "note_append": "Potential cross-border enforcement angle.",
                },
            )
            self.assertEqual(valid_update.status_code, 200)
            payload = valid_update.json()["item"]
            self.assertEqual(payload["status"], "linkable")
            self.assertNotIn("priority", payload)
            self.assertEqual(payload["theme_tags"], ["ai", "enforcement"])
            self.assertIn("europe", payload["tags"])
            self.assertEqual(payload["notes"][0]["note"], "Potential cross-border enforcement angle.")

    def test_items_api_rejects_priority_filter(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, service, client = self._build_env(root)
            service.fetcher = FakeFetcher()
            service.run(trigger="test")

            response = client.get("/api/items?priority=p1")
            self.assertEqual(response.status_code, 400)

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
                json={"status": "linkable"},
            )
            self.assertEqual(response.status_code, 200)

            after = client.get("/api/items?status=new").json()["count"]
            self.assertEqual(after, before - 1)

    def test_manual_item_endpoint_creates_and_dedupes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, service, client = self._build_env(root)
            service.fetcher = FakeFetcher()
            service.run(trigger="test")

            create_resp = client.post(
                "/api/items/manual",
                json={
                    "url": "https://news.example.org/privacy/update?utm_source=social",
                    "title": "Manual Privacy Update",
                    "tags": ["newsletter", "curated"],
                    "theme_tags": ["policy"],
                    "note": "Potential mention in next issue.",
                },
            )
            self.assertEqual(create_resp.status_code, 200)
            create_payload = create_resp.json()
            self.assertTrue(create_payload["created"])
            self.assertFalse(create_payload["duplicate"])
            self.assertEqual(create_payload["item"]["source_id"], "manual_links")
            self.assertEqual(create_payload["item"]["title"], "Manual Privacy Update")
            self.assertEqual(create_payload["item"]["status"], "new")
            self.assertEqual(create_payload["item"]["theme_tags"], ["policy"])
            self.assertEqual(create_payload["item"]["tags"], ["curated", "newsletter"])
            self.assertEqual(create_payload["item"]["notes"][0]["note"], "Potential mention in next issue.")

            review_page = client.get(f"/review?item_id={create_payload['item']['id']}")
            self.assertEqual(review_page.status_code, 200)
            self.assertIn("Manual Privacy Update", review_page.text)

            duplicate_resp = client.post(
                "/api/items/manual",
                json={
                    "url": "https://news.example.org/privacy/update?utm_medium=email",
                },
            )
            self.assertEqual(duplicate_resp.status_code, 200)
            duplicate_payload = duplicate_resp.json()
            self.assertFalse(duplicate_payload["created"])
            self.assertTrue(duplicate_payload["duplicate"])
            self.assertEqual(duplicate_payload["item"]["id"], create_payload["item"]["id"])

    def test_manual_item_endpoint_rejects_invalid_url(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _, _, client = self._build_env(root)

            response = client.post(
                "/api/items/manual",
                json={"url": "not-a-url"},
            )
            self.assertEqual(response.status_code, 400)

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
                json={"status": "featured"},
            )
            self.assertEqual(promote.status_code, 200)

            linkable = client.patch(
                f"/api/items/{second_item_id}",
                json={"status": "linkable"},
            )
            self.assertEqual(linkable.status_code, 200)

            weekly_resp = client.get("/api/briefs")
            self.assertEqual(weekly_resp.status_code, 200)
            weekly_payload = weekly_resp.json()
            today_date = datetime.now(timezone.utc).date()
            week_start = today_date - timedelta(days=today_date.weekday())
            week_end = week_start + timedelta(days=6)
            self.assertEqual(weekly_payload["window"], "this_week")
            self.assertEqual(weekly_payload["start_date"], week_start.isoformat())
            self.assertEqual(weekly_payload["end_date"], week_end.isoformat())

            today = today_date.isoformat()
            brief_resp = client.get(f"/api/briefs/daily?date={today}")
            self.assertEqual(brief_resp.status_code, 200)
            markdown = brief_resp.json()["markdown"]
            self.assertIn("Featured", markdown)
            self.assertIn("Linkable", markdown)

            assist_resp = client.post(f"/api/items/{first_item_id}/assist")
            self.assertEqual(assist_resp.status_code, 200)
            self.assertFalse(assist_resp.json()["available"])
            self.assertFalse(assist_resp.json()["generated"])

            page_summary_resp = client.post(f"/api/items/{first_item_id}/page-summary")
            self.assertEqual(page_summary_resp.status_code, 200)
            self.assertFalse(page_summary_resp.json()["available"])
            self.assertFalse(page_summary_resp.json()["generated"])
            self.assertIsNone(page_summary_resp.json()["summary"])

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
            self.assertIn("Weekly Privacy Brief", briefs_page.text)

            ops_page = client.get("/ops")
            self.assertEqual(ops_page.status_code, 200)
            self.assertIn("Source Ops Queue", ops_page.text)


if __name__ == "__main__":
    unittest.main()
