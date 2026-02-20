from __future__ import annotations

from typing import Iterable

from bs4 import BeautifulSoup

from ..fetchers import extract_absolute_url
from ..models import CandidateItem, SourceConfig


class HTMLAdapter:
    name = "base"

    article_selectors = ["article", ".news-item", ".post", "li", ".views-row"]

    def parse_documents(self, source: SourceConfig, documents: dict[str, str]) -> list[CandidateItem]:
        items: list[CandidateItem] = []
        seen: set[str] = set()
        for base_url, html in documents.items():
            soup = BeautifulSoup(html, "html.parser")
            for node in self._iter_article_nodes(soup):
                candidate = self._parse_node(source, node, base_url)
                if not candidate:
                    continue
                canonical_key = f"{candidate.title}|{candidate.url}"
                if canonical_key in seen:
                    continue
                seen.add(canonical_key)
                items.append(candidate)
        return items

    def _iter_article_nodes(self, soup: BeautifulSoup) -> Iterable:
        for selector in self.article_selectors:
            nodes = soup.select(selector)
            if nodes:
                return nodes
        return []

    def _parse_node(self, source: SourceConfig, node, base_url: str) -> CandidateItem | None:
        link = node.find("a", href=True)
        if not link:
            return None

        url = extract_absolute_url(base_url, link["href"])

        title = ""
        title_node = node.select_one("h1, h2, h3, h4, .title")
        if title_node:
            title = title_node.get_text(" ", strip=True)
        if not title:
            title = link.get_text(" ", strip=True)
        if not title:
            return None

        time_node = node.find("time")
        published = None
        if time_node:
            published = time_node.get("datetime") or time_node.get_text(" ", strip=True)

        excerpt_node = node.select_one("p, .summary, .excerpt")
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
