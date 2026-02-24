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

    def test_fpf_blog_adapter_extracts_blog_posts_and_normalizes_date(self):
        source = SourceConfig(
            id="fpf_blog",
            name="Future of Privacy Forum Blog",
            source_type=SourceType.HTML,
            cadence="daily",
            enabled=True,
            urls=["https://fpf.org/blog/"],
            parser="fpf_blog",
            language_hint="en",
        )
        html = """
        <html><body>
          <div class="posts-list">
            <div class="spotlight__colum--post" id="post-1">
              <div class="spotlight__img">
                <a href="https://fpf.org/blog/sample-privacy-post/"><img src="/img.jpg" /></a>
              </div>
              <div class="spotlight__body">
                <h6 class="title"><a href="https://fpf.org/blog/sample-privacy-post/">Sample Privacy Post</a></h6>
                <div class="spotlight__header">
                  <div class="spotlight__data">Feb 23, 2026</div>
                </div>
                <div class="spotlight__text"><p>Short summary.</p></div>
              </div>
            </div>
            <div class="spotlight__colum--post" id="post-2">
              <div class="spotlight__body">
                <h6 class="title">
                  <a href="https://fpf.org/press-releases/not-a-blog-post/">Press Release</a>
                </h6>
                <div class="spotlight__header">
                  <div class="spotlight__data">Feb 22, 2026</div>
                </div>
              </div>
            </div>
          </div>
        </body></html>
        """
        adapter = get_adapter("fpf_blog")
        items = adapter.parse_documents(source, {source.urls[0]: html})
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Sample Privacy Post")
        self.assertEqual(items[0].url, "https://fpf.org/blog/sample-privacy-post/")
        self.assertEqual(items[0].published_at, "2026-02-23")
        self.assertEqual(items[0].excerpt, "Short summary.")
        self.assertEqual(items[0].external_id, "post-1")

    def test_pipc_adapter_extracts_notice_ids_from_script_rows(self):
        source = SourceConfig(
            id="pipc_korea",
            name="PIPC Korea",
            source_type=SourceType.HTML,
            cadence="daily",
            enabled=True,
            urls=["https://www.pipc.go.kr/eng/user/ltn/new/noticeList.do"],
            parser="pipc_korea",
            language_hint="en",
        )
        html = """
        <html><body>
          <table class="board_list">
            <tbody>
              <tr onclick="javascript:fn_noticeView('BBSMSTR_000000000001','2934');">
                <td>189</td>
                <td class="subject"><a href="javascript:void(0);">Meeting Minutes from the 3rd Plenary Meeting of 2025 and Preliminary Notice of the 4th Plenary Meeting</a></td>
                <td>PIPC</td>
                <td>2026.02.20</td>
              </tr>
              <tr>
                <td>188</td>
                <td class="subject"><a href="/eng/user/ltn/new/noticeDetail.do?bbsId=BBSMSTR_000000000001&nttId=2931">The PIPC Discusses AI and Data Privacy in Bilateral Meeting with UK ICO</a></td>
                <td>PIPC</td>
                <td>2026.02.19</td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """

        adapter = get_adapter("pipc_korea")
        items = adapter.parse_documents(source, {source.urls[0]: html})
        self.assertEqual(len(items), 2)
        self.assertEqual(
            items[0].url,
            "https://www.pipc.go.kr/eng/user/ltn/new/noticeDetail.do?bbsId=BBSMSTR_000000000001&nttId=2934",
        )
        self.assertEqual(items[0].published_at, "2026-02-20")
        self.assertEqual(items[0].external_id, "nttid:2934")
        self.assertEqual(
            items[1].url,
            "https://www.pipc.go.kr/eng/user/ltn/new/noticeDetail.do?bbsId=BBSMSTR_000000000001&nttId=2931",
        )

    def test_pipc_adapter_builds_synthetic_url_when_detail_link_missing(self):
        source = SourceConfig(
            id="pipc_korea",
            name="PIPC Korea",
            source_type=SourceType.HTML,
            cadence="daily",
            enabled=True,
            urls=["https://www.pipc.go.kr/eng/user/ltn/new/noticeList.do"],
            parser="pipc_korea",
            language_hint="en",
        )
        html = """
        <html><body>
          <table>
            <tbody>
              <tr>
                <td>187</td>
                <td class="subject">Sanctions Against SK Telecom and SK Broadband for Information Security Failures</td>
                <td>PIPC</td>
                <td>2026.02.17</td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """
        adapter = get_adapter("pipc_korea")
        items = adapter.parse_documents(source, {source.urls[0]: html})
        self.assertEqual(len(items), 1)
        self.assertEqual(
            items[0].url,
            "https://www.pipc.go.kr/eng/user/ltn/new/noticeList.do?notice_no=187",
        )
        self.assertEqual(items[0].external_id, "notice_no:187")
        self.assertEqual(items[0].published_at, "2026-02-17")


if __name__ == "__main__":
    unittest.main()
