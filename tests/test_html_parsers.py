from __future__ import annotations

import unittest

from privacy_feed.adapters import get_adapter
from privacy_feed.models import SourceConfig, SourceType


class HTMLParserTests(unittest.TestCase):
    def test_cppa_adapter_extracts_items(self):
        source = SourceConfig(
            id="cppa",
            name="CPPA",
            source_type=SourceType.HTML,
            cadence="daily",
            enabled=True,
            urls=["https://privacy.ca.gov/about-us/newsroom/"],
            parser="cppa",
            language_hint="en",
        )
        html = """
        <html><body>
          <div class="newsroom-list">
            <article id="n1">
              <h2><a href="/post-1">Privacy Enforcement Update</a></h2>
              <time datetime="2026-02-18">Feb 18, 2026</time>
              <p>CPPA announced an update.</p>
            </article>
          </div>
        </body></html>
        """
        adapter = get_adapter("cppa")
        items = adapter.parse_documents(source, {source.urls[0]: html})
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Privacy Enforcement Update")
        self.assertEqual(items[0].url, "https://privacy.ca.gov/post-1")

    def test_ireland_adapter_extracts_items(self):
        source = SourceConfig(
            id="ireland_dpc",
            name="Ireland DPC",
            source_type=SourceType.HTML,
            cadence="daily",
            enabled=True,
            urls=["https://www.dataprotection.ie/en/news-media/latest-news"],
            parser="ireland_dpc",
            language_hint="en",
        )
        html = """
        <html><body>
          <div class="view-content">
            <div class="views-row" id="row-1">
              <h3><a href="/en/news-media/latest-news/case-update">Case Update</a></h3>
              <time datetime="2026-02-17">17 Feb 2026</time>
              <p>Consultation and enforcement update.</p>
            </div>
          </div>
        </body></html>
        """
        adapter = get_adapter("ireland_dpc")
        items = adapter.parse_documents(source, {source.urls[0]: html})
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://www.dataprotection.ie/en/news-media/latest-news/case-update")


if __name__ == "__main__":
    unittest.main()
