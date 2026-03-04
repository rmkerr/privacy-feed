from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError

from .adapters import get_adapter
from .config import Settings
from .db import Database, utc_now_iso
from .fetchers import BlockedSourceError, FetchError, HTTPFetcher
from .models import CandidateItem, IngestResult, RunStatus, SourceConfig, SourceType
from .normalize import (
    canonicalize_url,
    compute_dedupe_key,
    detect_language,
    infer_datetime_from_texts,
    normalize_title,
    parse_datetime,
    published_date_bucket,
)
from .ranking import RankingService
from .sources import filter_sources, load_source_configs
from .translation import ExcerptTranslator


logger = logging.getLogger(__name__)
_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}
_TITLE_STOPWORDS = {
    "about",
    "after",
    "against",
    "also",
    "among",
    "announces",
    "from",
    "here",
    "into",
    "issue",
    "issues",
    "over",
    "policy",
    "press",
    "release",
    "statement",
    "that",
    "their",
    "this",
    "today",
    "under",
    "with",
}


@dataclass(slots=True)
class RunSummary:
    run_id: int
    status: RunStatus
    new_items: int
    duplicate_items: int
    errors: int


class IngestionService:
    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db
        self.fetcher = HTTPFetcher(settings)
        self.translator = ExcerptTranslator(settings, db)
        self.ranker = RankingService(settings)

    def bootstrap_sources(self) -> list[SourceConfig]:
        source_configs = load_source_configs(self.settings.sources_path)
        self.db.upsert_sources(source_configs)
        return source_configs

    def run(self, trigger: str, source_id: str | None = None, include_disabled: bool = False) -> RunSummary:
        source_configs = self.bootstrap_sources()
        selected = filter_sources(source_configs, source_id=source_id, include_disabled=include_disabled)
        if source_id and not selected:
            raise ValueError(f"Unknown source id: {source_id}")

        run_id = self.db.begin_run(trigger=trigger, source_id=source_id)
        totals = IngestResult()

        for source in selected:
            logger.info(
                "source_start source=%s type=%s urls=%s attempt_limit=%s",
                source.id,
                source.source_type.value,
                len(source.urls),
                self.settings.max_retries,
            )
            source_result = self._run_source_with_retries(source, run_id)
            totals.new_items += source_result.new_items
            totals.duplicate_items += source_result.duplicate_items
            totals.errors += source_result.errors

        if totals.errors == 0:
            status = RunStatus.SUCCEEDED
        elif totals.new_items > 0 or totals.duplicate_items > 0:
            status = RunStatus.PARTIAL
        else:
            status = RunStatus.FAILED

        summary = (
            f"sources={len(selected)} new_items={totals.new_items} duplicates={totals.duplicate_items} errors={totals.errors}"
        )
        self.db.finish_run(
            run_id=run_id,
            status=status,
            items_new=totals.new_items,
            items_duplicate=totals.duplicate_items,
            errors_count=totals.errors,
            summary=summary,
        )
        return RunSummary(
            run_id=run_id,
            status=status,
            new_items=totals.new_items,
            duplicate_items=totals.duplicate_items,
            errors=totals.errors,
        )

    def run_failed_sources(self, trigger: str = "manual_failed_only") -> RunSummary:
        self.bootstrap_sources()
        source_ids = self.db.get_source_ids_requiring_review()
        run_id = self.db.begin_run(trigger=trigger, source_id=None)
        totals = IngestResult()
        for source_id in source_ids:
            source = next((s for s in load_source_configs(self.settings.sources_path) if s.id == source_id), None)
            if not source:
                continue
            result = self._run_source_with_retries(source, run_id)
            totals.new_items += result.new_items
            totals.duplicate_items += result.duplicate_items
            totals.errors += result.errors

        status = RunStatus.SUCCEEDED if totals.errors == 0 else RunStatus.PARTIAL
        summary = f"failed_sources={len(source_ids)} new_items={totals.new_items} duplicates={totals.duplicate_items} errors={totals.errors}"
        self.db.finish_run(
            run_id=run_id,
            status=status,
            items_new=totals.new_items,
            items_duplicate=totals.duplicate_items,
            errors_count=totals.errors,
            summary=summary,
        )
        return RunSummary(run_id=run_id, status=status, new_items=totals.new_items, duplicate_items=totals.duplicate_items, errors=totals.errors)

    def _run_source_with_retries(self, source: SourceConfig, run_id: int) -> IngestResult:
        last_error: Exception | None = None
        for attempt in range(1, self.settings.max_retries + 1):
            try:
                result = self._ingest_source(source, run_id)
                self.db.mark_source_success(source.id)
                return result
            except BlockedSourceError as exc:
                last_error = exc
                self.db.record_source_event(
                    source.id,
                    run_id,
                    "blocked",
                    str(exc),
                    details={"attempt": attempt},
                )
                self.db.mark_source_failure(source.id, str(exc), manual_review_required=True, run_id=run_id)
                logger.warning(
                    "source_blocked source=%s attempt=%s/%s error=%s",
                    source.id,
                    attempt,
                    self.settings.max_retries,
                    exc,
                )
                return IngestResult(new_items=0, duplicate_items=0, errors=1)
            except Exception as exc:  # broad by design for source isolation
                last_error = exc
                self.db.record_source_event(
                    source.id,
                    run_id,
                    "error",
                    str(exc),
                    details={"attempt": attempt},
                )
                if attempt < self.settings.max_retries:
                    backoff = self.settings.backoff_base_seconds ** attempt
                    logger.warning(
                        "source_error source=%s attempt=%s/%s retry_in=%.2fs error=%s",
                        source.id,
                        attempt,
                        self.settings.max_retries,
                        backoff,
                        exc,
                    )
                    time.sleep(backoff)
                else:
                    self.db.mark_source_failure(source.id, str(exc), manual_review_required=False, run_id=run_id)
                    logger.error(
                        "source_failed source=%s attempt=%s/%s error=%s",
                        source.id,
                        attempt,
                        self.settings.max_retries,
                        exc,
                    )
                    return IngestResult(new_items=0, duplicate_items=0, errors=1)

        if last_error:
            self.db.mark_source_failure(source.id, str(last_error), manual_review_required=False, run_id=run_id)
        return IngestResult(new_items=0, duplicate_items=0, errors=1)

    def _ingest_source(self, source: SourceConfig, run_id: int) -> IngestResult:
        if source.source_type == SourceType.RSS:
            candidates = self.fetcher.fetch_feed_candidates(source)
        elif source.source_type == SourceType.HTML:
            documents = self.fetcher.fetch_html_documents(source)
            adapter = get_adapter(source.parser)
            candidates = adapter.parse_documents(source, documents)
        else:
            raise ValueError(f"Unsupported source type: {source.source_type}")

        result = IngestResult()
        for candidate in candidates:
            inserted = self._persist_candidate(source, run_id, candidate)
            if inserted == "new":
                result.new_items += 1
            elif inserted == "duplicate":
                result.duplicate_items += 1

        logger.info(
            "source_ingested source=%s new=%s duplicate=%s",
            source.id,
            result.new_items,
            result.duplicate_items,
        )
        return result

    def _persist_candidate(self, source: SourceConfig, run_id: int, candidate: CandidateItem) -> str:
        canonical = canonicalize_url(candidate.url)
        normalized_title = normalize_title(candidate.title)
        published_bucket = published_date_bucket(candidate.published_at)
        dedupe_key = compute_dedupe_key(normalized_title, canonical, published_bucket)

        existing_by_url = self.db.find_item_by_canonical_url(canonical)
        if existing_by_url:
            self.db.record_duplicate(
                source_id=source.id,
                reason="canonical_url",
                duplicate_url=candidate.url,
                duplicate_title=candidate.title,
                duplicate_external_id=candidate.external_id,
                primary_item_id=int(existing_by_url["id"]),
            )
            return "duplicate"

        existing_by_title = self.db.find_title_duplicate(source.id, normalized_title, published_bucket)
        if existing_by_title:
            self.db.record_duplicate(
                source_id=source.id,
                reason="normalized_title_bucket",
                duplicate_url=candidate.url,
                duplicate_title=candidate.title,
                duplicate_external_id=candidate.external_id,
                primary_item_id=int(existing_by_title["id"]),
            )
            return "duplicate"

        published_iso = self._resolve_published_iso(candidate)
        if self._is_candidate_too_old(source, published_iso):
            logger.info(
                "candidate_skipped_max_age source=%s title=%s published_at=%s",
                source.id,
                candidate.title,
                published_iso,
            )
            return "ignored"
        discovered_iso = utc_now_iso()

        excerpt = (candidate.excerpt or "").strip() or None
        body_text = candidate.body_text
        if not body_text and self._should_fetch_article_body(source, candidate):
            body_text = self.fetcher.fetch_article_body(source, candidate.url)
            if body_text and self._should_discard_body_text(candidate.title, excerpt, body_text):
                logger.info(
                    "article_body_discarded source=%s url=%s reason=title_mismatch",
                    source.id,
                    candidate.url,
                )
                body_text = None

        lang = detect_language(excerpt or body_text or candidate.title, hint=candidate.lang_hint or source.language_hint)

        excerpt_en = None
        translation_provider = None
        if excerpt and lang and lang not in {"en", "unknown"}:
            excerpt_en, translation_provider = self.translator.translate(excerpt, source_lang=lang)

        ranking = self.ranker.rank_item(candidate.title, excerpt_en or excerpt)

        payload = {
            "source_id": source.id,
            "external_id": candidate.external_id,
            "canonical_url": canonical,
            "original_url": candidate.url,
            "title": candidate.title.strip(),
            "normalized_title": normalized_title,
            "published_at": published_iso,
            "published_date_bucket": published_bucket,
            "discovered_at": discovered_iso,
            "reviewed_at": None,
            "lang": lang,
            "excerpt": excerpt,
            "excerpt_en": excerpt_en,
            "body_text": body_text,
            "dedupe_key": dedupe_key,
            "status": "new",
            "translation_provider": translation_provider,
            "llm_rank": ranking.rank,
            "llm_rank_reason": ranking.reason,
            "assist_summary": None,
            "assist_angle": None,
            "page_summary_en": None,
            "is_primary": 1,
            "primary_item_id": None,
            "created_at": discovered_iso,
            "updated_at": discovered_iso,
        }

        try:
            self.db.insert_item(payload)
            return "new"
        except IntegrityError:
            # Handles late race with unique(canonical_url) or external_id.
            existing = self.db.find_item_by_canonical_url(canonical)
            self.db.record_duplicate(
                source_id=source.id,
                reason="integrity_conflict",
                duplicate_url=candidate.url,
                duplicate_title=candidate.title,
                duplicate_external_id=candidate.external_id,
                primary_item_id=int(existing["id"]) if existing else None,
            )
            return "duplicate"

    @staticmethod
    def _should_fetch_article_body(source: SourceConfig, candidate: CandidateItem) -> bool:
        raw = source.metadata.get("fetch_article_body")
        if isinstance(raw, bool):
            enabled = raw
        if isinstance(raw, str):
            lowered = raw.strip().lower()
            if lowered in _TRUE_VALUES:
                enabled = True
            elif lowered in _FALSE_VALUES:
                enabled = False
            else:
                enabled = True
        elif not isinstance(raw, bool):
            enabled = True

        if not enabled:
            return False

        max_age_raw = source.metadata.get("fetch_article_body_max_age_days")
        max_age_days = IngestionService._parse_non_negative_int(max_age_raw)
        if max_age_days is None:
            return True

        published_dt = parse_datetime(candidate.published_at)
        if not published_dt:
            # When recency gating is enabled, skip undated/invalidly dated items.
            return False

        age = datetime.now(timezone.utc) - published_dt
        if age.total_seconds() < 0:
            return True
        return age <= timedelta(days=max_age_days)

    @staticmethod
    def _parse_non_negative_int(value: object) -> int | None:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, int):
            return value if value >= 0 else None
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                return None
            try:
                parsed = int(cleaned)
            except ValueError:
                return None
            return parsed if parsed >= 0 else None
        return None

    @staticmethod
    def _title_keywords(title: str | None) -> list[str]:
        if not title:
            return []
        keywords: list[str] = []
        for token in re.findall(r"[a-z0-9]{4,}", title.lower()):
            if token in _TITLE_STOPWORDS:
                continue
            if token in keywords:
                continue
            keywords.append(token)
        return keywords

    @classmethod
    def _title_overlap_count(cls, title: str | None, text: str | None) -> int:
        if not title or not text:
            return 0
        keywords = cls._title_keywords(title)
        if not keywords:
            return 0
        lowered = text.lower()
        return sum(1 for keyword in keywords if keyword in lowered)

    @classmethod
    def _should_discard_body_text(cls, title: str, excerpt: str | None, body_text: str) -> bool:
        keywords = cls._title_keywords(title)
        if len(keywords) < 3:
            return False

        body_overlap = cls._title_overlap_count(title, body_text)
        if body_overlap > 0:
            return False

        excerpt_overlap = cls._title_overlap_count(title, excerpt)
        return excerpt_overlap > 0

    @staticmethod
    def _parse_bool(value: object, default: bool = False) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in _TRUE_VALUES:
                return True
            if lowered in _FALSE_VALUES:
                return False
        return default

    def _resolve_published_iso(self, candidate: CandidateItem) -> str | None:
        published_iso = self._to_iso(candidate.published_at)
        if published_iso:
            return published_iso
        inferred = infer_datetime_from_texts(
            candidate.published_at,
            candidate.url,
            candidate.title,
            candidate.excerpt,
            allow_year_only=False,
        )
        if not inferred:
            return None
        return inferred.astimezone(timezone.utc).isoformat()

    def _is_candidate_too_old(self, source: SourceConfig, published_iso: str | None) -> bool:
        max_age_days = self._parse_non_negative_int(source.metadata.get("max_item_age_days"))
        if max_age_days is None:
            return False

        if not published_iso:
            return self._parse_bool(source.metadata.get("drop_undated_when_max_age"), default=False)

        published_dt = parse_datetime(published_iso)
        if not published_dt:
            return self._parse_bool(source.metadata.get("drop_undated_when_max_age"), default=False)

        age = datetime.now(timezone.utc) - published_dt
        if age.total_seconds() < 0:
            return False
        return age > timedelta(days=max_age_days)

    @staticmethod
    def _to_iso(value: str | None) -> str | None:
        if not value:
            return None
        dt = parse_datetime(value)
        if not dt:
            return None
        return dt.astimezone(timezone.utc).isoformat()
