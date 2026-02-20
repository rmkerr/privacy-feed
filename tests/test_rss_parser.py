from __future__ import annotations

import unittest

from privacy_feed.fetchers import parse_feed_content


class RSSParserTests(unittest.TestCase):
    def test_parse_valid_feed(self):
        xml = """
        <rss version="2.0">
          <channel>
            <title>Sample Feed</title>
            <item>
              <title>Enforcement Action</title>
              <link>https://example.org/post/1</link>
              <description>Summary text</description>
              <pubDate>Thu, 19 Feb 2026 09:00:00 +0000</pubDate>
              <guid>abc-1</guid>
            </item>
          </channel>
        </rss>
        """
        rows = parse_feed_content(xml)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].title, "Enforcement Action")
        self.assertEqual(rows[0].url, "https://example.org/post/1")
        self.assertEqual(rows[0].external_id, "abc-1")

    def test_parse_malformed_feed(self):
        malformed = "<rss><channel><item><title>Bad"
        rows = parse_feed_content(malformed)
        self.assertEqual(rows, [])

    def test_parse_missing_date(self):
        xml = """
        <rss version="2.0">
          <channel>
            <item>
              <title>No date item</title>
              <link>https://example.org/post/no-date</link>
            </item>
          </channel>
        </rss>
        """
        rows = parse_feed_content(xml)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0].published_at)


if __name__ == "__main__":
    unittest.main()
