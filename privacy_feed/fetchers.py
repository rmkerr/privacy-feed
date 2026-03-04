from __future__ import annotations

import logging
import time
import warnings
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import feedparser
import requests
from bs4 import BeautifulSoup
from urllib3.exceptions import InsecureRequestWarning

from .config import Settings
from .models import CandidateItem, SourceConfig


BLOCKING_SIGNATURES = [
    "request rejected",
    "access denied",
    "forbidden",
    "automated requests",
    "bot detection",
]
ROBOTS_FETCH_TIMEOUT_SECONDS = 10
_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}
logger = logging.getLogger(__name__)


class FetchError(RuntimeError):
    pass


class BlockedSourceError(FetchError):
    pass


@dataclass(slots=True)
class FetchedFeedEntry:
    title: str
    url: str
    excerpt: str | None
    published_at: str | None
    external_id: str | None
    lang_hint: str | None



def parse_feed_content(feed_content: str, default_lang: str | None = None) -> list[FetchedFeedEntry]:
    parsed = feedparser.parse(feed_content)
    entries: list[FetchedFeedEntry] = []
    for entry in parsed.entries:
        link = entry.get("link")
        title = entry.get("title")
        if not link or not title:
            continue
        published = (
            entry.get("published")
            or entry.get("updated")
            or entry.get("dc_date")
            or entry.get("date")
            or entry.get("created")
        )
        if not published:
            for parsed_key in ("published_parsed", "updated_parsed", "created_parsed"):
                parsed_value = entry.get(parsed_key)
                if not parsed_value:
                    continue
                try:
                    published = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", parsed_value)
                except (TypeError, ValueError):
                    published = None
                if published:
                    break
        excerpt = entry.get("summary") or entry.get("description")
        external_id = entry.get("id") or entry.get("guid") or link
        lang = entry.get("language") or parsed.feed.get("language") or default_lang
        entries.append(
            FetchedFeedEntry(
                title=title,
                url=link,
                excerpt=excerpt,
                published_at=published,
                external_id=external_id,
                lang_hint=lang,
            )
        )
    return entries


class HTTPFetcher:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._session = requests.Session()
        self._robots_cache: dict[str, RobotFileParser] = {}
        self._last_request_by_domain: dict[str, float] = defaultdict(float)

    def _domain(self, url: str) -> str:
        return urlparse(url).netloc.lower()

    def _respect_robots(self, source: SourceConfig) -> bool:
        if source.respect_robots is not None:
            return source.respect_robots
        return self.settings.respect_robots_default

    @staticmethod
    def _resolve_tls_verify(source: SourceConfig) -> bool | str:
        raw = source.metadata.get("tls_verify")
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            lowered = raw.strip().lower()
            if lowered in _TRUE_VALUES:
                return True
            if lowered in _FALSE_VALUES:
                return False
            # Any other string is treated as a CA bundle file path.
            return raw
        return True

    def _request(self, source: SourceConfig, url: str, headers: dict[str, str], timeout_seconds: int) -> requests.Response:
        verify = self._resolve_tls_verify(source)
        try:
            if verify is False:
                # Caller explicitly disabled TLS verification for this source.
                # Suppress urllib3 warning noise for this deliberate configuration.
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", InsecureRequestWarning)
                    return self._session.get(url, headers=headers, timeout=timeout_seconds, verify=verify)
            return self._session.get(url, headers=headers, timeout=timeout_seconds, verify=verify)
        except requests.exceptions.SSLError as exc:
            raise FetchError(f"tls verification failed for {url}: {exc}") from exc
        except requests.RequestException as exc:
            raise FetchError(f"request failed for {url}: {exc}") from exc

    def _can_fetch(self, url: str, source: SourceConfig) -> bool:
        if not self._respect_robots(source):
            return True

        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        robots_url = f"{parsed.scheme or 'https'}://{domain}/robots.txt"
        parser = self._robots_cache.get(domain)
        if not parser:
            parser = RobotFileParser()
            parser.set_url(robots_url)
            try:
                # RobotFileParser.read() uses urllib with no timeout, which can hang.
                headers = {"User-Agent": self.settings.user_agent, "Accept": "text/plain,*/*"}
                response = self._request(
                    source,
                    robots_url,
                    headers=headers,
                    timeout_seconds=ROBOTS_FETCH_TIMEOUT_SECONDS,
                )
                if response.status_code >= 400:
                    return True
                parser.parse(response.text.splitlines())
            except Exception:
                return True
            self._robots_cache[domain] = parser
        return parser.can_fetch(self.settings.user_agent, url)

    def _wait_for_rate_limit(self, url: str) -> None:
        domain = self._domain(url)
        elapsed = time.time() - self._last_request_by_domain[domain]
        wait_for = self.settings.rate_limit_per_domain_seconds - elapsed
        if wait_for > 0:
            time.sleep(wait_for)
        self._last_request_by_domain[domain] = time.time()

    def fetch_text(self, source: SourceConfig, url: str, timeout_seconds: int = 25) -> str:
        if not self._can_fetch(url, source):
            raise BlockedSourceError(f"robots disallow fetching {url}")

        self._wait_for_rate_limit(url)
        headers = {"User-Agent": self.settings.user_agent, "Accept": "text/html,application/xml,text/xml,*/*"}
        response = self._request(source, url, headers=headers, timeout_seconds=timeout_seconds)

        lowered = response.text.lower()
        if response.status_code in {403, 429} or any(sig in lowered for sig in BLOCKING_SIGNATURES):
            raise BlockedSourceError(f"blocked by source status={response.status_code} url={url}")
        if response.status_code >= 400:
            raise FetchError(f"failed to fetch {url} status={response.status_code}")

        return response.text

    def fetch_feed_candidates(self, source: SourceConfig) -> list[CandidateItem]:
        candidates: list[CandidateItem] = []
        for url in source.urls:
            content = self.fetch_text(source, url)
            entries = parse_feed_content(content, default_lang=source.language_hint)
            logger.info("feed_fetched source=%s url=%s entries=%s", source.id, url, len(entries))
            for entry in entries:
                entry_url = extract_absolute_url(url, entry.url)
                candidates.append(
                    CandidateItem(
                        source_id=source.id,
                        title=entry.title,
                        url=entry_url,
                        excerpt=entry.excerpt,
                        published_at=entry.published_at,
                        external_id=entry.external_id,
                        lang_hint=entry.lang_hint,
                    )
                )
        logger.info("feed_candidates source=%s total=%s", source.id, len(candidates))
        return candidates

    def fetch_html_documents(self, source: SourceConfig) -> dict[str, str]:
        docs = {}
        for url in source.urls:
            docs[url] = self.fetch_text(source, url)
        return docs

    def fetch_article_body(self, source: SourceConfig, url: str) -> str | None:
        try:
            html = self.fetch_text(source, url)
        except FetchError:
            return None

        soup = BeautifulSoup(html, "html.parser")
        # Prefer content-centric containers, and score all matches instead of
        # taking the first hit. Some publishers include unrelated teaser
        # <article> blocks before the primary content.
        selectors = [
            "main",
            "[role='main']",
            "#main-content",
            ".main-content",
            ".node__content",
            ".field--name-body",
            ".layout-content",
            ".content",
            ".entry-content",
            ".post-content",
            "article",
        ]
        candidates: list[str] = []
        seen_nodes: set[int] = set()
        for selector in selectors:
            for node in soup.select(selector):
                node_id = id(node)
                if node_id in seen_nodes:
                    continue
                seen_nodes.add(node_id)
                text = " ".join(piece.strip() for piece in node.get_text(" ").split())
                if len(text) >= 120:
                    candidates.append(text)

        if candidates:
            best = max(candidates, key=self._body_quality_score)
            return best[:6000]

        paragraphs = [p.get_text(" ", strip=True) for p in soup.find_all("p")]
        body = " ".join(part for part in paragraphs if part)
        return body[:6000] if body else None

    @staticmethod
    def _body_quality_score(text: str) -> int:
        sentence_like = text.count(".") + text.count("!") + text.count("?")
        words = len(text.split())
        return len(text) + min(sentence_like, 120) * 30 + min(words, 2500)



def extract_absolute_url(base_url: str, url: str) -> str:
    return urljoin(base_url, url)
