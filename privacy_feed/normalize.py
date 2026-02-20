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
