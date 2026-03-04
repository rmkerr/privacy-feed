from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock

import requests

from privacy_feed.config import Settings
from privacy_feed.fetchers import FetchError, HTTPFetcher, parse_feed_content
from privacy_feed.models import SourceConfig, SourceType


def _settings(respect_robots_default: bool = False) -> Settings:
    return Settings(
        database_path=Path("./data/test.db"),
        sources_path=Path("./sources.yaml"),
        log_level="INFO",
        user_agent="privacy-feed-test",
        rate_limit_per_domain_seconds=0,
        respect_robots_default=respect_robots_default,
        translation_enabled=False,
        translation_model="gpt-4o-mini",
        assist_model="gpt-4o-mini",
        page_summary_model="gpt-5.2",
        openai_api_key=None,
        llm_ranking_enabled=False,
        max_retries=1,
        backoff_base_seconds=1.5,
    )


def _source(
    metadata: dict[str, object] | None = None,
    respect_robots: bool | None = None,
) -> SourceConfig:
    return SourceConfig(
        id="test-source",
        name="Test Source",
        source_type=SourceType.RSS,
        cadence="daily",
        enabled=True,
        urls=["https://example.org/feed.xml"],
        respect_robots=respect_robots,
        metadata=metadata or {},
    )


class FetcherTLSTests(unittest.TestCase):
    def test_resolve_tls_verify_accepts_bool_and_string_forms(self):
        self.assertIs(HTTPFetcher._resolve_tls_verify(_source(metadata={"tls_verify": True})), True)
        self.assertIs(HTTPFetcher._resolve_tls_verify(_source(metadata={"tls_verify": False})), False)
        self.assertIs(HTTPFetcher._resolve_tls_verify(_source(metadata={"tls_verify": "false"})), False)
        self.assertIs(HTTPFetcher._resolve_tls_verify(_source(metadata={"tls_verify": "true"})), True)
        self.assertEqual(
            HTTPFetcher._resolve_tls_verify(_source(metadata={"tls_verify": "/tmp/custom-ca.pem"})),
            "/tmp/custom-ca.pem",
        )

    def test_fetch_text_honors_source_tls_verify_flag(self):
        fetcher = HTTPFetcher(_settings())
        source = _source(metadata={"tls_verify": False})
        fetcher._can_fetch = MagicMock(return_value=True)
        fetcher._wait_for_rate_limit = MagicMock()

        response = MagicMock()
        response.status_code = 200
        response.text = "<rss />"
        fetcher._session.get = MagicMock(return_value=response)

        body = fetcher.fetch_text(source, "https://example.org/feed.xml", timeout_seconds=7)

        self.assertEqual(body, "<rss />")
        self.assertEqual(fetcher._session.get.call_args.kwargs["verify"], False)

    def test_fetch_text_wraps_ssl_error(self):
        fetcher = HTTPFetcher(_settings())
        source = _source()
        fetcher._can_fetch = MagicMock(return_value=True)
        fetcher._wait_for_rate_limit = MagicMock()
        fetcher._session.get = MagicMock(side_effect=requests.exceptions.SSLError("bad cert"))

        with self.assertRaises(FetchError) as caught:
            fetcher.fetch_text(source, "https://example.org/feed.xml")

        self.assertIn("tls verification failed", str(caught.exception))

    def test_fetch_article_body_skips_on_tls_error(self):
        fetcher = HTTPFetcher(_settings())
        source = _source()
        fetcher._can_fetch = MagicMock(return_value=True)
        fetcher._wait_for_rate_limit = MagicMock()
        fetcher._session.get = MagicMock(side_effect=requests.exceptions.SSLError("bad cert"))

        body = fetcher.fetch_article_body(source, "https://example.org/post/1")

        self.assertIsNone(body)


class FetcherRobotsTests(unittest.TestCase):
    def test_source_can_disable_robots_when_global_default_enabled(self):
        fetcher = HTTPFetcher(_settings(respect_robots_default=True))
        source = _source(respect_robots=False)

        fetcher._request = MagicMock(side_effect=AssertionError("robots should not be fetched"))
        can_fetch = fetcher._can_fetch("https://example.org/feed.xml", source)

        self.assertTrue(can_fetch)
        fetcher._request.assert_not_called()


class FeedParsingTests(unittest.TestCase):
    def test_parse_feed_content_uses_dc_date_when_published_missing(self):
        xml = """<?xml version="1.0"?>
        <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
          <channel>
            <title>Test Feed</title>
            <item>
              <title>Item One</title>
              <link>https://example.org/item-one</link>
              <dc:date>2026-02-10T12:34:56Z</dc:date>
            </item>
          </channel>
        </rss>
        """
        entries = parse_feed_content(xml, default_lang="en")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].published_at, "2026-02-10T12:34:56Z")

    def test_fetch_feed_candidates_resolves_relative_links(self):
        xml = """<?xml version="1.0"?>
        <rss version="2.0">
          <channel>
            <title>Test Feed</title>
            <item>
              <title>Item One</title>
              <link>/news/item-one</link>
              <pubDate>Tue, 10 Feb 2026 12:34:56 +0000</pubDate>
            </item>
          </channel>
        </rss>
        """
        fetcher = HTTPFetcher(_settings())
        fetcher.fetch_text = MagicMock(return_value=xml)
        source = _source()
        candidates = fetcher.fetch_feed_candidates(source)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].url, "https://example.org/news/item-one")


class ArticleBodyExtractionTests(unittest.TestCase):
    def test_fetch_article_body_prefers_richer_main_content_over_first_article(self):
        html = """<html><body>
        <article>
          <p>Competition Matters: How Loyalty Discounts Between Firms Harm Competition with network effects and related commentary.</p>
        </article>
        <main>
          <h1>FTC Issues COPPA Policy Statement</h1>
          <p>The Federal Trade Commission announced a COPPA policy statement focused on age verification technologies to protect children online.</p>
          <p>The statement explains an enforcement approach for operators using personal information only to determine a user's age.</p>
        </main>
        </body></html>"""
        fetcher = HTTPFetcher(_settings())
        fetcher.fetch_text = MagicMock(return_value=html)

        body = fetcher.fetch_article_body(_source(), "https://example.org/post/1")

        self.assertIsNotNone(body)
        self.assertIn("FTC Issues COPPA Policy Statement", body)
        self.assertNotIn("Competition Matters:", body)


if __name__ == "__main__":
    unittest.main()
