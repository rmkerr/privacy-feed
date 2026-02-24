from __future__ import annotations

from datetime import datetime
from urllib.parse import urlparse

from ..fetchers import extract_absolute_url
from ..models import CandidateItem, SourceConfig
from .base import HTMLAdapter


class FPFBlogAdapter(HTMLAdapter):
    name = "fpf_blog"
    article_selectors = [
        ".posts-list .spotlight__colum--post",
        ".spotlight__colum--post",
    ]

    def _parse_node(self, source: SourceConfig, node, base_url: str) -> CandidateItem | None:
        title_link = node.select_one(".spotlight__body .title a[href], .title a[href]")
        if not title_link:
            return None

        url = extract_absolute_url(base_url, title_link.get("href", ""))
        if not url:
            return None
        if "/blog/" not in urlparse(url).path.lower():
            return None

        title = title_link.get_text(" ", strip=True)
        if not title:
            return None

        published = self._normalize_date(node.select_one(".spotlight__data"))
        excerpt_node = node.select_one(".spotlight__text p, p")
        excerpt = excerpt_node.get_text(" ", strip=True) if excerpt_node else None
        external_id = node.get("id") or url
        return CandidateItem(
            source_id=source.id,
            title=title,
            url=url,
            published_at=published,
            excerpt=excerpt,
            external_id=external_id,
            lang_hint=source.language_hint,
        )

    @staticmethod
    def _normalize_date(node) -> str | None:
        if not node:
            return None
        raw = node.get_text(" ", strip=True)
        if not raw:
            return None
        cleaned = " ".join(raw.split())
        for fmt in ("%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y"):
            try:
                return datetime.strptime(cleaned, fmt).date().isoformat()
            except ValueError:
                continue
        return cleaned
