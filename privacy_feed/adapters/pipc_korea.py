from __future__ import annotations

import re
from html import unescape
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from ..models import CandidateItem, SourceConfig
from .base import HTMLAdapter

_DATE_RE = re.compile(r"(?<!\d)(20\d{2})[./-]\s*(0?[1-9]|1[0-2])[./-]\s*(0?[1-9]|[12]\d|3[01])(?!\d)")
_NOTICE_ID_RE = re.compile(r"\b(nttId|nttNo)\s*[=:'\"()\s,]*([0-9]{1,12})", re.IGNORECASE)
_BBS_ID_RE = re.compile(r"\bbbsId\s*[=:'\"()\s,]*([A-Za-z0-9_]+)", re.IGNORECASE)
_BBS_ARG_ID_RE = re.compile(r"['\"](BBS[A-Za-z0-9_]*)['\"]\s*,\s*['\"]([0-9]{1,12})['\"]", re.IGNORECASE)
_ABS_DETAIL_URL_RE = re.compile(r"https?://[^\"'\s>]+noticeDetail\.do[^\"'\s>]*", re.IGNORECASE)
_REL_DETAIL_URL_RE = re.compile(r"/eng/user/ltn/new/noticeDetail\.do\?[^\"'\s>]*", re.IGNORECASE)
_DEFAULT_BBS_ID = "BBSMSTR_000000000001"


class PIPCKoreaAdapter(HTMLAdapter):
    name = "pipc_korea"
    article_selectors = [
        ".board_list tbody tr",
        ".board-list tbody tr",
        ".bbs_list tbody tr",
        "table tbody tr",
    ]

    def parse_documents(self, source: SourceConfig, documents: dict[str, str]) -> list[CandidateItem]:
        items: list[CandidateItem] = []
        seen: set[str] = set()
        for base_url, html in documents.items():
            soup = BeautifulSoup(html, "html.parser")
            for row in self._iter_notice_rows(soup):
                candidate = self._parse_row(source, row, base_url)
                if not candidate:
                    continue
                canonical_key = f"{candidate.title}|{candidate.url}"
                if canonical_key in seen:
                    continue
                seen.add(canonical_key)
                items.append(candidate)
        return items

    def _iter_notice_rows(self, soup: BeautifulSoup):
        for selector in self.article_selectors:
            rows = [node for node in soup.select(selector) if node.find_all("td")]
            if rows:
                return rows
        return []

    def _parse_row(self, source: SourceConfig, row, base_url: str) -> CandidateItem | None:
        cells = row.find_all("td")
        if len(cells) < 2:
            return None

        title = self._extract_title(cells)
        if not title:
            return None
        lower_title = title.lower()
        if lower_title in {"no data", "no result", "no results", "there are no data"}:
            return None

        row_number = self._extract_row_number(cells)
        url, external_id = self._extract_url_and_external_id(base_url, row, row_number, title)
        published_at = self._extract_published_at(row, cells)
        excerpt = self._extract_department(cells)
        return CandidateItem(
            source_id=source.id,
            title=title,
            url=url,
            published_at=published_at,
            excerpt=excerpt,
            external_id=external_id or url,
            lang_hint=source.language_hint,
        )

    @staticmethod
    def _clean_text(value: str) -> str:
        return " ".join(value.split())

    def _extract_title(self, cells) -> str:
        title_cell = cells[1] if len(cells) > 1 else cells[0]
        link = title_cell.find("a")
        if link:
            title = self._clean_text(link.get_text(" ", strip=True))
            if title:
                return title

        title = self._clean_text(title_cell.get_text(" ", strip=True))
        if title:
            return title

        for cell in cells:
            text = self._clean_text(cell.get_text(" ", strip=True))
            if text and not text.isdigit() and not _DATE_RE.search(text):
                return text
        return ""

    def _extract_row_number(self, cells) -> str | None:
        if not cells:
            return None
        token = self._clean_text(cells[0].get_text(" ", strip=True))
        if token.isdigit():
            return token
        match = re.search(r"\b\d{1,6}\b", token)
        return match.group(0) if match else None

    def _extract_published_at(self, row, cells) -> str | None:
        time_node = row.find("time")
        if time_node:
            datetime_text = self._clean_text(time_node.get("datetime") or time_node.get_text(" ", strip=True))
            normalized = self._normalize_date(datetime_text)
            if normalized:
                return normalized

        for cell in reversed(cells):
            normalized = self._normalize_date(self._clean_text(cell.get_text(" ", strip=True)))
            if normalized:
                return normalized

        return self._normalize_date(self._clean_text(row.get_text(" ", strip=True)))

    def _normalize_date(self, value: str) -> str | None:
        match = _DATE_RE.search(value)
        if not match:
            return None
        year, month, day = (int(part) for part in match.groups())
        return f"{year:04d}-{month:02d}-{day:02d}"

    def _extract_department(self, cells) -> str | None:
        if len(cells) < 3:
            return None
        for index in range(2, len(cells)):
            text = self._clean_text(cells[index].get_text(" ", strip=True))
            if not text or text.isdigit() or _DATE_RE.search(text):
                continue
            return text
        return None

    def _extract_url_and_external_id(
        self,
        base_url: str,
        row,
        row_number: str | None,
        title: str,
    ) -> tuple[str, str | None]:
        fallback_title_url: str | None = None
        for anchor in row.find_all("a", href=True):
            raw_href = unescape(anchor.get("href", "")).strip()
            if not raw_href:
                continue

            if raw_href.lower().startswith("javascript:"):
                notice_match = _NOTICE_ID_RE.search(raw_href)
                if notice_match:
                    key, notice_id = notice_match.groups()
                    bbs_match = _BBS_ID_RE.search(raw_href)
                    bbs_id = bbs_match.group(1) if bbs_match else None
                    url = self._build_detail_url(base_url, key, notice_id, bbs_id=bbs_id)
                    return url, f"{key.lower()}:{notice_id}"
                bbs_arg_match = _BBS_ARG_ID_RE.search(raw_href)
                if bbs_arg_match:
                    bbs_id, notice_id = bbs_arg_match.groups()
                    url = self._build_detail_url(base_url, "nttId", notice_id, bbs_id=bbs_id)
                    return url, f"nttid:{notice_id}"
                continue

            if raw_href == "#" or raw_href.lower().startswith(("mailto:", "tel:")):
                continue

            absolute = urljoin(base_url, raw_href)
            if "noticedetail.do" in absolute.lower():
                external_id = self._extract_external_id_from_url(absolute)
                return absolute, external_id

            anchor_text = self._clean_text(anchor.get_text(" ", strip=True))
            if anchor_text and (anchor_text == title or len(anchor_text) >= 10):
                fallback_title_url = absolute

        serialized = unescape(str(row))
        for regex in (_ABS_DETAIL_URL_RE, _REL_DETAIL_URL_RE):
            match = regex.search(serialized)
            if match:
                absolute = urljoin(base_url, match.group(0))
                external_id = self._extract_external_id_from_url(absolute)
                return absolute, external_id

        notice_match = _NOTICE_ID_RE.search(serialized)
        if notice_match:
            key, notice_id = notice_match.groups()
            bbs_match = _BBS_ID_RE.search(serialized)
            bbs_id = bbs_match.group(1) if bbs_match else None
            url = self._build_detail_url(base_url, key, notice_id, bbs_id=bbs_id)
            return url, f"{key.lower()}:{notice_id}"
        bbs_arg_match = _BBS_ARG_ID_RE.search(serialized)
        if bbs_arg_match:
            bbs_id, notice_id = bbs_arg_match.groups()
            url = self._build_detail_url(base_url, "nttId", notice_id, bbs_id=bbs_id)
            return url, f"nttid:{notice_id}"

        if fallback_title_url:
            external_id = self._extract_external_id_from_url(fallback_title_url)
            if row_number and not external_id:
                external_id = f"notice_no:{row_number}"
            return fallback_title_url, external_id

        synthetic_key = row_number or self._slugify(title)
        synthetic_url = self._build_synthetic_url(base_url, synthetic_key, use_row_number=bool(row_number))
        external_id = f"notice_no:{synthetic_key}" if row_number else f"notice_key:{synthetic_key}"
        return synthetic_url, external_id

    def _build_detail_url(self, base_url: str, raw_key: str, notice_id: str, bbs_id: str | None) -> str:
        split = urlsplit(base_url)
        detail_path = split.path.replace("noticeList.do", "noticeDetail.do")
        if detail_path == split.path:
            detail_path = "/eng/user/ltn/new/noticeDetail.do"

        key = "nttId" if raw_key.lower() == "nttid" else "nttNo"
        query = urlencode([("bbsId", bbs_id or _DEFAULT_BBS_ID), (key, notice_id)])
        return urlunsplit((split.scheme or "https", split.netloc, detail_path, query, ""))

    def _build_synthetic_url(self, base_url: str, synthetic_key: str, use_row_number: bool) -> str:
        split = urlsplit(base_url)
        query_key = "notice_no" if use_row_number else "notice_key"
        query = urlencode([(query_key, synthetic_key)])
        return urlunsplit((split.scheme or "https", split.netloc, split.path, query, ""))

    @staticmethod
    def _slugify(value: str) -> str:
        token = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
        return token[:64] or "item"

    def _extract_external_id_from_url(self, url: str) -> str | None:
        params = parse_qs(urlsplit(url).query)
        for key, values in params.items():
            lowered = key.lower()
            if lowered not in {"nttid", "nttno"}:
                continue
            for value in values:
                token = self._clean_text(value)
                if token:
                    return f"{lowered}:{token}"
        return None
