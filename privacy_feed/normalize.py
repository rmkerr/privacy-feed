from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

TRACKING_PARAM_PREFIXES = (
    "utm_",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "source",
)

_YMD_PATTERN = re.compile(r"(?<!\d)(19\d{2}|20\d{2})[-_/](0?[1-9]|1[0-2])[-_/](0?[1-9]|[12]\d|3[01])(?!\d)")
_YEAR_RANGE_PATTERN = re.compile(r"(?<!\d)(19\d{2}|20\d{2})\s*[-_/]\s*(19\d{2}|20\d{2})(?!\d)")
_YEAR_PATTERN = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")



def normalize_title(title: str) -> str:
    compact = re.sub(r"\s+", " ", title).strip().lower()
    return re.sub(r"[^a-z0-9\s]", "", compact)



def canonicalize_url(url: str) -> str:
    parsed = urlparse(url)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    query_items = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered.startswith(TRACKING_PARAM_PREFIXES):
            continue
        query_items.append((key, value))
    query = urlencode(sorted(query_items))
    return urlunparse((scheme, netloc, path.rstrip("/") or "/", "", query, ""))



def parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        dt = datetime.fromisoformat(cleaned)
        if not dt.tzinfo:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    known_formats = [
        "%a, %d %b %Y %H:%M:%S %z",
        "%Y-%m-%d",
        "%d %B %Y",
        "%d %b %Y",
    ]
    for fmt in known_formats:
        try:
            dt = datetime.strptime(cleaned, fmt)
            if not dt.tzinfo:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def infer_datetime_from_texts(*values: str | None, allow_year_only: bool = True) -> datetime | None:
    fragments = [value.strip() for value in values if isinstance(value, str) and value.strip()]
    if not fragments:
        return None
    text = " ".join(fragments)

    ymd_match = _YMD_PATTERN.search(text)
    if ymd_match:
        year, month, day = (int(part) for part in ymd_match.groups())
        try:
            return datetime(year, month, day, tzinfo=timezone.utc)
        except ValueError:
            pass

    range_match = _YEAR_RANGE_PATTERN.search(text)
    if range_match:
        year = min(int(range_match.group(1)), int(range_match.group(2)))
        return datetime(year, 1, 1, tzinfo=timezone.utc)

    if allow_year_only:
        max_year = datetime.now(timezone.utc).year + 1
        for year_match in _YEAR_PATTERN.finditer(text):
            year = int(year_match.group(1))
            if 1900 <= year <= max_year:
                return datetime(year, 1, 1, tzinfo=timezone.utc)
    return None


def published_date_bucket(published_at: str | None) -> str | None:
    dt = parse_datetime(published_at)
    if not dt:
        return None
    return dt.date().isoformat()



def compute_dedupe_key(normalized_title_value: str, canonical_url: str, published_bucket: str | None) -> str:
    host = urlparse(canonical_url).netloc.lower()
    bucket = published_bucket or "none"
    payload = f"{normalized_title_value}|{host}|{bucket}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


COMMON_ENGLISH_WORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "from",
    "this",
    "privacy",
    "data",
    "regulator",
    "news",
}



def detect_language(text: str | None, hint: str | None = None) -> str | None:
    if hint:
        hint = hint.strip().lower()
        if len(hint) >= 2:
            return hint[:2]

    if not text:
        return None

    sample = text[:300].lower()
    if not sample.strip():
        return None

    ascii_chars = sum(1 for ch in sample if ord(ch) < 128)
    ratio = ascii_chars / max(len(sample), 1)
    words = {token for token in re.split(r"\W+", sample) if token}

    if ratio > 0.96 and len(words.intersection(COMMON_ENGLISH_WORDS)) >= 2:
        return "en"
    if ratio < 0.85:
        return "non-en"
    return "unknown"
