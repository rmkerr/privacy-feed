from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    case,
    create_engine,
    delete,
    desc,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .models import (
    ItemPriority,
    ItemStatus,
    RunStatus,
    SourceConfig,
    SourceHealth,
    SourceIssueSeverity,
    SourceIssueState,
)
from .normalize import infer_datetime_from_texts, parse_datetime


class Base(DeclarativeBase):
    pass


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    source_type: Mapped[str] = mapped_column(String, nullable=False)
    cadence: Mapped[str] = mapped_column(String, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    urls_json: Mapped[str] = mapped_column(Text, nullable=False)
    parser: Mapped[str | None] = mapped_column(String)
    language_hint: Mapped[str | None] = mapped_column(String)
    respect_robots: Mapped[bool | None] = mapped_column(Boolean)
    metadata_json: Mapped[str | None] = mapped_column(Text)
    health: Mapped[str] = mapped_column(String, nullable=False, default=SourceHealth.HEALTHY.value)
    last_success_at: Mapped[str | None] = mapped_column(String)
    last_failure_at: Mapped[str | None] = mapped_column(String)
    last_error: Mapped[str | None] = mapped_column(Text)
    block_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[str] = mapped_column(String, nullable=False)
    finished_at: Mapped[str | None] = mapped_column(String)
    trigger: Mapped[str] = mapped_column(String, nullable=False)
    source_id: Mapped[str | None] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, nullable=False)
    items_new: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_duplicate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary: Mapped[str | None] = mapped_column(Text)


class Item(Base):
    __tablename__ = "items"
    __table_args__ = (
        UniqueConstraint("source_id", "external_id", name="uq_items_source_external"),
        UniqueConstraint("canonical_url", name="uq_items_canonical_url"),
        Index("idx_items_status_discovered", "status", "discovered_at"),
        Index("idx_items_published_at", "published_at"),
        Index("idx_items_dedupe_key", "dedupe_key"),
        Index("idx_items_priority_status", "priority", "status"),
        Index("idx_items_normalized_bucket_source", "source_id", "normalized_title", "published_date_bucket"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False)
    original_url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_title: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[str | None] = mapped_column(String)
    published_date_bucket: Mapped[str | None] = mapped_column(String)
    discovered_at: Mapped[str] = mapped_column(String, nullable=False)
    reviewed_at: Mapped[str | None] = mapped_column(String)
    lang: Mapped[str | None] = mapped_column(String)
    excerpt: Mapped[str | None] = mapped_column(Text)
    excerpt_en: Mapped[str | None] = mapped_column(Text)
    body_text: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default=ItemStatus.NEW.value)
    priority: Mapped[str | None] = mapped_column(String)
    translation_provider: Mapped[str | None] = mapped_column(String)
    llm_rank: Mapped[float | None] = mapped_column(Float)
    llm_rank_reason: Mapped[str | None] = mapped_column(Text)
    assist_summary: Mapped[str | None] = mapped_column(Text)
    assist_angle: Mapped[str | None] = mapped_column(Text)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    primary_item_id: Mapped[int | None] = mapped_column(ForeignKey("items.id"))
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class ItemDuplicate(Base):
    __tablename__ = "item_duplicates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    primary_item_id: Mapped[int | None] = mapped_column(ForeignKey("items.id"))
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    duplicate_url: Mapped[str | None] = mapped_column(Text)
    duplicate_title: Mapped[str | None] = mapped_column(Text)
    duplicate_external_id: Mapped[str | None] = mapped_column(String)
    detected_at: Mapped[str] = mapped_column(String, nullable=False)


class ItemNote(Base):
    __tablename__ = "item_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class ItemTag(Base):
    __tablename__ = "item_tags"

    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), primary_key=True)
    tag: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class ItemThemeTag(Base):
    __tablename__ = "item_theme_tags"

    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), primary_key=True)
    tag: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class SourceEvent(Base):
    __tablename__ = "source_events"
    __table_args__ = (Index("idx_source_events_source_created", "source_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"))
    event_type: Mapped[str] = mapped_column(String, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class SourceIssue(Base):
    __tablename__ = "source_issues"
    __table_args__ = (
        Index("idx_source_issues_source_state", "source_id", "state"),
        Index("idx_source_issues_updated", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"))
    issue_type: Mapped[str] = mapped_column(String, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, default=SourceIssueState.OPEN.value)
    severity: Mapped[str] = mapped_column(String, nullable=False, default=SourceIssueSeverity.MEDIUM.value)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[str] = mapped_column(String, nullable=False)
    last_seen_at: Mapped[str] = mapped_column(String, nullable=False)
    snoozed_until: Mapped[str | None] = mapped_column(String)
    resolved_at: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class SourceIssueNote(Base):
    __tablename__ = "source_issue_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("source_issues.id"), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class TranslationCache(Base):
    __tablename__ = "translation_cache"

    text_hash: Mapped[str] = mapped_column(String, primary_key=True)
    source_lang: Mapped[str | None] = mapped_column(String)
    translated_text: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


PRIORITY_ORDER = {
    ItemPriority.P0.value: 0,
    ItemPriority.P1.value: 1,
    ItemPriority.P2.value: 2,
    ItemPriority.P3.value: 3,
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _model_to_dict(model: Any) -> dict[str, Any]:
    return {column.name: getattr(model, column.name) for column in model.__table__.columns}


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            f"sqlite:///{self.path}",
            connect_args={"check_same_thread": False},
            future=True,
        )
        self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False, future=True)

    def close(self) -> None:
        self.engine.dispose()

    @contextmanager
    def session(self):
        session: Session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def init_db(self) -> None:
        Base.metadata.create_all(self.engine)
        self.migrate_schema_and_data()

    def migrate_schema_and_data(self) -> None:
        with self.session() as session:
            self._add_column_if_missing(session, "items", "reviewed_at", "TEXT")
            self._add_column_if_missing(session, "items", "priority", "TEXT")
            self._add_column_if_missing(session, "items", "assist_summary", "TEXT")
            self._add_column_if_missing(session, "items", "assist_angle", "TEXT")

            session.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_items_priority_status ON items(priority, status)"
                )
            )

            self._backfill_item_workflow(session)
            self._backfill_opc_canada_published_at(session)
            self._hide_stale_opc_canada_items(session, max_age_days=30)

    def _column_names(self, session: Session, table_name: str) -> set[str]:
        rows = session.execute(text(f"PRAGMA table_info({table_name})")).mappings().all()
        return {str(row["name"]) for row in rows}

    def _add_column_if_missing(self, session: Session, table_name: str, column_name: str, column_sql_type: str) -> None:
        columns = self._column_names(session, table_name)
        if column_name in columns:
            return
        session.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_sql_type}"))

    def _backfill_item_workflow(self, session: Session) -> None:
        status_map = {
            "saved": ItemStatus.TRIAGED.value,
            "in_review": ItemStatus.SHORTLISTED.value,
        }
        for old_status, new_status in status_map.items():
            session.execute(
                text("UPDATE items SET status = :new_status WHERE status = :old_status"),
                {"new_status": new_status, "old_status": old_status},
            )

        backfill_priorities = {
            ItemStatus.TRIAGED.value: ItemPriority.P2.value,
            ItemStatus.SHORTLISTED.value: ItemPriority.P1.value,
            ItemStatus.STORY_IDEA.value: ItemPriority.P1.value,
            ItemStatus.PUBLISHED.value: ItemPriority.P0.value,
            ItemStatus.HIDDEN.value: ItemPriority.P3.value,
            ItemStatus.ARCHIVED.value: ItemPriority.P3.value,
        }
        for status_value, priority_value in backfill_priorities.items():
            session.execute(
                text(
                    "UPDATE items "
                    "SET priority = :priority "
                    "WHERE status = :status AND (priority IS NULL OR priority = '')"
                ),
                {"priority": priority_value, "status": status_value},
            )

        session.execute(
            text(
                "UPDATE items "
                "SET reviewed_at = discovered_at "
                "WHERE status != :new_status AND reviewed_at IS NULL"
            ),
            {"new_status": ItemStatus.NEW.value},
        )

    def _backfill_opc_canada_published_at(self, session: Session) -> None:
        rows = session.execute(
            select(Item).where(
                Item.source_id == "opc_canada",
                or_(Item.published_at.is_(None), Item.published_at == ""),
            )
        ).scalars().all()
        now_iso = utc_now_iso()
        for item in rows:
            inferred_dt = infer_datetime_from_texts(
                item.published_at,
                item.canonical_url,
                item.original_url,
                item.title,
                item.excerpt,
            )
            if not inferred_dt:
                continue
            item.published_at = inferred_dt.astimezone(timezone.utc).isoformat()
            item.published_date_bucket = inferred_dt.date().isoformat()
            item.updated_at = now_iso

    def _hide_stale_opc_canada_items(self, session: Session, max_age_days: int) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
        rows = session.execute(
            select(Item).where(
                Item.source_id == "opc_canada",
                Item.status == ItemStatus.NEW.value,
            )
        ).scalars().all()

        now_iso = utc_now_iso()

        def _hide(item: Item) -> None:
            item.status = ItemStatus.HIDDEN.value
            item.priority = item.priority or ItemPriority.P3.value
            item.reviewed_at = item.reviewed_at or now_iso
            item.updated_at = now_iso

        for item in rows:
            published_dt = parse_datetime(item.published_at)
            if not published_dt:
                published_dt = infer_datetime_from_texts(
                    item.published_at,
                    item.canonical_url,
                    item.original_url,
                    item.title,
                    item.excerpt,
                )
                if published_dt:
                    item.published_at = published_dt.astimezone(timezone.utc).isoformat()
                    item.published_date_bucket = published_dt.date().isoformat()
            if not published_dt:
                _hide(item)
                continue
            if published_dt < cutoff:
                _hide(item)

    def upsert_sources(self, source_configs: Iterable[SourceConfig]) -> None:
        timestamp = utc_now_iso()
        with self.session() as session:
            for source in source_configs:
                existing = session.get(Source, source.id)
                if existing:
                    existing.name = source.name
                    existing.source_type = source.source_type.value
                    existing.cadence = source.cadence
                    existing.enabled = bool(source.enabled)
                    existing.urls_json = json.dumps(source.urls)
                    existing.parser = source.parser
                    existing.language_hint = source.language_hint
                    existing.respect_robots = source.respect_robots
                    existing.metadata_json = json.dumps(source.metadata)
                    existing.updated_at = timestamp
                else:
                    session.add(
                        Source(
                            id=source.id,
                            name=source.name,
                            source_type=source.source_type.value,
                            cadence=source.cadence,
                            enabled=bool(source.enabled),
                            urls_json=json.dumps(source.urls),
                            parser=source.parser,
                            language_hint=source.language_hint,
                            respect_robots=source.respect_robots,
                            metadata_json=json.dumps(source.metadata),
                            health=SourceHealth.HEALTHY.value,
                            created_at=timestamp,
                            updated_at=timestamp,
                            block_count=0,
                        )
                    )

    def begin_run(self, trigger: str, source_id: str | None = None) -> int:
        with self.session() as session:
            run = Run(started_at=utc_now_iso(), trigger=trigger, source_id=source_id, status=RunStatus.STARTED.value)
            session.add(run)
            session.flush()
            return int(run.id)

    def finish_run(
        self,
        run_id: int,
        status: RunStatus,
        items_new: int,
        items_duplicate: int,
        errors_count: int,
        summary: str,
    ) -> None:
        with self.session() as session:
            run = session.get(Run, run_id)
            if not run:
                return
            run.finished_at = utc_now_iso()
            run.status = status.value
            run.items_new = items_new
            run.items_duplicate = items_duplicate
            run.errors_count = errors_count
            run.summary = summary

    def record_source_event(
        self,
        source_id: str,
        run_id: int | None,
        event_type: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.session() as session:
            session.add(
                SourceEvent(
                    source_id=source_id,
                    run_id=run_id,
                    event_type=event_type,
                    message=message,
                    details=json.dumps(details or {}),
                    created_at=utc_now_iso(),
                )
            )

    def mark_source_success(self, source_id: str) -> None:
        now = utc_now_iso()
        with self.session() as session:
            source = session.get(Source, source_id)
            if not source:
                return
            source.health = SourceHealth.HEALTHY.value
            source.last_success_at = now
            source.last_error = None
            source.updated_at = now
            source.block_count = 0
            self._resolve_open_issues(session, source_id)

    def mark_source_failure(self, source_id: str, error_message: str, manual_review_required: bool = False, run_id: int | None = None) -> None:
        now = utc_now_iso()
        issue_type = "blocked" if manual_review_required else "degraded"
        severity = SourceIssueSeverity.CRITICAL.value if manual_review_required else SourceIssueSeverity.HIGH.value

        with self.session() as session:
            source = session.get(Source, source_id)
            if not source:
                return
            if manual_review_required:
                source.block_count = (source.block_count or 0) + 1
            source.health = (
                SourceHealth.MANUAL_REVIEW_REQUIRED.value
                if manual_review_required
                else SourceHealth.DEGRADED.value
            )
            source.last_failure_at = now
            source.last_error = error_message[:600]
            source.updated_at = now

            self._upsert_source_issue(
                session=session,
                source_id=source_id,
                run_id=run_id,
                issue_type=issue_type,
                severity=severity,
                message=error_message,
                details={"manual_review_required": manual_review_required},
            )

    def _upsert_source_issue(
        self,
        session: Session,
        source_id: str,
        run_id: int | None,
        issue_type: str,
        severity: str,
        message: str,
        details: dict[str, Any] | None,
    ) -> None:
        now = utc_now_iso()
        issue = session.execute(
            select(SourceIssue)
            .where(
                SourceIssue.source_id == source_id,
                SourceIssue.issue_type == issue_type,
                SourceIssue.state.in_([SourceIssueState.OPEN.value, SourceIssueState.SNOOZED.value]),
            )
            .order_by(desc(SourceIssue.id))
            .limit(1)
        ).scalar_one_or_none()

        if issue:
            issue.run_id = run_id
            issue.state = SourceIssueState.OPEN.value
            issue.severity = severity
            issue.message = message[:2000]
            issue.details = json.dumps(details or {})
            issue.last_seen_at = now
            issue.snoozed_until = None
            issue.resolved_at = None
            issue.updated_at = now
            return

        session.add(
            SourceIssue(
                source_id=source_id,
                run_id=run_id,
                issue_type=issue_type,
                state=SourceIssueState.OPEN.value,
                severity=severity,
                message=message[:2000],
                details=json.dumps(details or {}),
                first_seen_at=now,
                last_seen_at=now,
                snoozed_until=None,
                resolved_at=None,
                created_at=now,
                updated_at=now,
            )
        )

    def _resolve_open_issues(self, session: Session, source_id: str) -> None:
        now = utc_now_iso()
        rows = session.execute(
            select(SourceIssue).where(
                SourceIssue.source_id == source_id,
                SourceIssue.state.in_([SourceIssueState.OPEN.value, SourceIssueState.SNOOZED.value]),
            )
        ).scalars().all()
        for issue in rows:
            issue.state = SourceIssueState.RESOLVED.value
            issue.resolved_at = now
            issue.updated_at = now

    def find_item_by_canonical_url(self, canonical_url: str) -> dict[str, Any] | None:
        with self.session() as session:
            item = session.execute(select(Item).where(Item.canonical_url == canonical_url)).scalar_one_or_none()
            return _model_to_dict(item) if item else None

    def find_title_duplicate(self, source_id: str, normalized_title: str, published_date_bucket: str | None) -> dict[str, Any] | None:
        with self.session() as session:
            query = select(Item).where(
                Item.source_id == source_id,
                Item.normalized_title == normalized_title,
            )
            if published_date_bucket is None:
                query = query.where(Item.published_date_bucket.is_(None))
            else:
                query = query.where(Item.published_date_bucket == published_date_bucket)
            item = session.execute(query.order_by(Item.id.asc()).limit(1)).scalar_one_or_none()
            return _model_to_dict(item) if item else None

    def insert_item(self, payload: dict[str, Any]) -> int:
        with self.session() as session:
            item = Item(**payload)
            session.add(item)
            try:
                session.flush()
            except IntegrityError:
                raise
            return int(item.id)

    def record_duplicate(
        self,
        source_id: str,
        reason: str,
        duplicate_url: str,
        duplicate_title: str,
        duplicate_external_id: str | None,
        primary_item_id: int | None,
    ) -> None:
        with self.session() as session:
            session.add(
                ItemDuplicate(
                    primary_item_id=primary_item_id,
                    source_id=source_id,
                    reason=reason,
                    duplicate_url=duplicate_url,
                    duplicate_title=duplicate_title,
                    duplicate_external_id=duplicate_external_id,
                    detected_at=utc_now_iso(),
                )
            )

    def query_items(
        self,
        status: str | None = None,
        source: str | None = None,
        tag: str | None = None,
        theme_tag: str | None = None,
        priority: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        q: str | None = None,
        sort_by: str = "published_at",
        date_field: str = "discovered_at",
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        allowed_sort = {"discovered_at", "published_at", "priority"}
        if sort_by not in allowed_sort:
            sort_by = "published_at"
        allowed_date_fields = {"discovered_at", "published_at"}
        if date_field not in allowed_date_fields:
            date_field = "discovered_at"

        with self.session() as session:
            query = select(Item)
            if date_field == "published_at":
                date_expr = func.coalesce(Item.published_at, Item.discovered_at)
            else:
                date_expr = Item.discovered_at

            if tag:
                query = query.join(ItemTag, ItemTag.item_id == Item.id)
                query = query.where(ItemTag.tag == tag)

            if theme_tag:
                query = query.join(ItemThemeTag, ItemThemeTag.item_id == Item.id)
                query = query.where(ItemThemeTag.tag == theme_tag)

            if status:
                query = query.where(Item.status == status)
            if source:
                query = query.where(Item.source_id == source)
            if priority:
                query = query.where(Item.priority == priority)
            if from_date:
                query = query.where(date_expr >= from_date)
            if to_date:
                query = query.where(date_expr <= to_date)
            if q:
                term = f"%{q}%"
                query = query.where(
                    or_(
                        Item.title.like(term),
                        func.coalesce(Item.excerpt, "").like(term),
                        func.coalesce(Item.body_text, "").like(term),
                        func.coalesce(Item.assist_summary, "").like(term),
                    )
                )

            if sort_by == "published_at":
                published_sort = func.coalesce(Item.published_at, Item.discovered_at)
                query = query.order_by(desc(published_sort), desc(Item.id))
            elif sort_by == "priority":
                priority_rank = case(
                    (Item.priority == ItemPriority.P0.value, PRIORITY_ORDER[ItemPriority.P0.value]),
                    (Item.priority == ItemPriority.P1.value, PRIORITY_ORDER[ItemPriority.P1.value]),
                    (Item.priority == ItemPriority.P2.value, PRIORITY_ORDER[ItemPriority.P2.value]),
                    (Item.priority == ItemPriority.P3.value, PRIORITY_ORDER[ItemPriority.P3.value]),
                    else_=99,
                )
                priority_tiebreaker = func.coalesce(Item.published_at, Item.discovered_at)
                query = query.order_by(priority_rank.asc(), desc(priority_tiebreaker), desc(Item.id))
            else:
                query = query.order_by(desc(Item.discovered_at), desc(Item.id))

            query = query.limit(limit)
            if tag or theme_tag:
                query = query.distinct()

            items = session.execute(query).scalars().all()
            return [_model_to_dict(item) for item in items]

    def get_item(self, item_id: int) -> dict[str, Any] | None:
        with self.session() as session:
            item = session.get(Item, item_id)
            return _model_to_dict(item) if item else None

    def get_item_notes(self, item_id: int) -> list[dict[str, Any]]:
        with self.session() as session:
            notes = session.execute(
                select(ItemNote)
                .where(ItemNote.item_id == item_id)
                .order_by(desc(ItemNote.created_at), desc(ItemNote.id))
            ).scalars().all()
            return [_model_to_dict(note) for note in notes]

    def get_item_tags(self, item_id: int) -> list[str]:
        with self.session() as session:
            tags = session.execute(
                select(ItemTag.tag).where(ItemTag.item_id == item_id).order_by(ItemTag.tag.asc())
            ).scalars().all()
            return list(tags)

    def get_item_theme_tags(self, item_id: int) -> list[str]:
        with self.session() as session:
            tags = session.execute(
                select(ItemThemeTag.tag).where(ItemThemeTag.item_id == item_id).order_by(ItemThemeTag.tag.asc())
            ).scalars().all()
            return list(tags)

    def set_item_status_and_tags(self, item_id: int, status: str | None, tags: list[str] | None) -> None:
        with self.session() as session:
            item = session.get(Item, item_id)
            if not item:
                return
            now = utc_now_iso()
            if status:
                item.status = status
                item.updated_at = now
                if status != ItemStatus.NEW.value and item.reviewed_at is None:
                    item.reviewed_at = now

            if tags is not None:
                session.execute(delete(ItemTag).where(ItemTag.item_id == item_id))
                for tag in sorted({t.strip() for t in tags if t.strip()}):
                    session.add(ItemTag(item_id=item_id, tag=tag, created_at=now))

    def set_item_review(
        self,
        item_id: int,
        status: str | None,
        priority: str | None,
        tags: list[str] | None,
        theme_tags: list[str] | None,
        note_append: str | None,
    ) -> dict[str, Any] | None:
        with self.session() as session:
            item = session.get(Item, item_id)
            if not item:
                return None

            now = utc_now_iso()
            if status is not None:
                item.status = status
            if priority is not None:
                item.priority = priority

            if item.status == ItemStatus.NEW.value:
                if status == ItemStatus.NEW.value and priority is None:
                    item.priority = None
                item.reviewed_at = None
            elif not item.priority:
                raise ValueError("priority is required when leaving new")
            else:
                item.reviewed_at = now

            if tags is not None:
                session.execute(delete(ItemTag).where(ItemTag.item_id == item_id))
                for tag in sorted({t.strip() for t in tags if t.strip()}):
                    session.add(ItemTag(item_id=item_id, tag=tag, created_at=now))

            if theme_tags is not None:
                session.execute(delete(ItemThemeTag).where(ItemThemeTag.item_id == item_id))
                for tag in sorted({t.strip() for t in theme_tags if t.strip()}):
                    session.add(ItemThemeTag(item_id=item_id, tag=tag, created_at=now))

            if note_append and note_append.strip():
                session.add(ItemNote(item_id=item_id, note=note_append.strip(), created_at=now))

            item.updated_at = now
            session.flush()
            return _model_to_dict(item)

    def set_item_assist(self, item_id: int, summary: str | None, angle: str | None) -> dict[str, Any] | None:
        with self.session() as session:
            item = session.get(Item, item_id)
            if not item:
                return None
            item.assist_summary = summary
            item.assist_angle = angle
            item.updated_at = utc_now_iso()
            session.flush()
            return _model_to_dict(item)

    def add_item_note(self, item_id: int, note: str) -> None:
        with self.session() as session:
            session.add(ItemNote(item_id=item_id, note=note, created_at=utc_now_iso()))

    def list_sources(self) -> list[dict[str, Any]]:
        with self.session() as session:
            rows = session.execute(select(Source).order_by(Source.name.asc())).scalars().all()
            return [_model_to_dict(row) for row in rows]

    def list_sources_health(self) -> list[dict[str, Any]]:
        with self.session() as session:
            rows = session.execute(select(Source).order_by(desc(Source.health), Source.name.asc())).scalars().all()
            result = []
            for row in rows:
                data = _model_to_dict(row)
                result.append(
                    {
                        "id": data["id"],
                        "name": data["name"],
                        "health": data["health"],
                        "last_success_at": data["last_success_at"],
                        "last_failure_at": data["last_failure_at"],
                        "last_error": data["last_error"],
                        "block_count": data["block_count"],
                    }
                )
            return result

    def list_source_issues(self, state: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self.session() as session:
            query = (
                select(SourceIssue, Source.name, func.count(SourceIssueNote.id))
                .join(Source, Source.id == SourceIssue.source_id)
                .outerjoin(SourceIssueNote, SourceIssueNote.issue_id == SourceIssue.id)
                .group_by(SourceIssue.id, Source.name)
            )
            if state:
                query = query.where(SourceIssue.state == state)
            query = query.order_by(desc(SourceIssue.updated_at), desc(SourceIssue.id)).limit(limit)

            rows = session.execute(query).all()
            result: list[dict[str, Any]] = []
            for issue, source_name, note_count in rows:
                payload = _model_to_dict(issue)
                payload["source_name"] = source_name
                payload["note_count"] = int(note_count or 0)
                result.append(payload)
            return result

    def get_source_issue_notes(self, issue_id: int) -> list[dict[str, Any]]:
        with self.session() as session:
            rows = session.execute(
                select(SourceIssueNote)
                .where(SourceIssueNote.issue_id == issue_id)
                .order_by(desc(SourceIssueNote.created_at), desc(SourceIssueNote.id))
            ).scalars().all()
            return [_model_to_dict(row) for row in rows]

    def update_source_issue(
        self,
        issue_id: int,
        state: str | None,
        severity: str | None,
        snoozed_until: str | None,
        note: str | None,
    ) -> dict[str, Any] | None:
        with self.session() as session:
            issue = session.get(SourceIssue, issue_id)
            if not issue:
                return None

            now = utc_now_iso()
            if state is not None:
                issue.state = state
                if state == SourceIssueState.RESOLVED.value:
                    issue.resolved_at = now
                    issue.snoozed_until = None
                elif state == SourceIssueState.OPEN.value:
                    issue.resolved_at = None
                    issue.snoozed_until = None
                elif state == SourceIssueState.SNOOZED.value:
                    issue.resolved_at = None

            if severity is not None:
                issue.severity = severity
            if snoozed_until is not None:
                issue.snoozed_until = snoozed_until
            if note and note.strip():
                session.add(SourceIssueNote(issue_id=issue_id, note=note.strip(), created_at=now))

            issue.updated_at = now
            issue.last_seen_at = now
            session.flush()
            return _model_to_dict(issue)

    def get_source_ids_requiring_review(self) -> list[str]:
        with self.session() as session:
            rows = session.execute(
                select(Source.id).where(
                    Source.health == SourceHealth.MANUAL_REVIEW_REQUIRED.value,
                    Source.enabled.is_(True),
                )
            ).scalars().all()
            return list(rows)

    def get_cache_translation(self, text_hash: str) -> dict[str, Any] | None:
        with self.session() as session:
            row = session.get(TranslationCache, text_hash)
            return _model_to_dict(row) if row else None

    def put_cache_translation(self, text_hash: str, source_lang: str | None, translated_text: str, provider: str) -> None:
        with self.session() as session:
            row = session.get(TranslationCache, text_hash)
            if row:
                row.translated_text = translated_text
                row.provider = provider
            else:
                session.add(
                    TranslationCache(
                        text_hash=text_hash,
                        source_lang=source_lang,
                        translated_text=translated_text,
                        provider=provider,
                        created_at=utc_now_iso(),
                    )
                )

    def list_items_for_brief(self, start_iso: str, end_iso: str) -> list[dict[str, Any]]:
        with self.session() as session:
            priority_rank = case(
                (Item.priority == ItemPriority.P0.value, PRIORITY_ORDER[ItemPriority.P0.value]),
                (Item.priority == ItemPriority.P1.value, PRIORITY_ORDER[ItemPriority.P1.value]),
                (Item.priority == ItemPriority.P2.value, PRIORITY_ORDER[ItemPriority.P2.value]),
                (Item.priority == ItemPriority.P3.value, PRIORITY_ORDER[ItemPriority.P3.value]),
                else_=99,
            )
            rows = session.execute(
                select(Item, Source.name)
                .join(Source, Source.id == Item.source_id)
                .where(
                    Item.discovered_at >= start_iso,
                    Item.discovered_at <= end_iso,
                    Item.status.notin_([ItemStatus.ARCHIVED.value, ItemStatus.HIDDEN.value]),
                    or_(
                        Item.status == ItemStatus.STORY_IDEA.value,
                        Item.priority.in_([ItemPriority.P0.value, ItemPriority.P1.value, ItemPriority.P2.value]),
                    ),
                )
                .order_by(priority_rank.asc(), desc(Item.discovered_at), desc(Item.id))
            ).all()

            result: list[dict[str, Any]] = []
            for item, source_name in rows:
                payload = _model_to_dict(item)
                payload["source_name"] = source_name
                result.append(payload)
            return result

    def list_items_for_digest(self, start_iso: str, end_iso: str) -> list[dict[str, Any]]:
        with self.session() as session:
            rows = session.execute(
                select(Item, Source.name)
                .join(Source, Source.id == Item.source_id)
                .where(
                    Item.discovered_at >= start_iso,
                    Item.discovered_at <= end_iso,
                    Item.status.notin_([ItemStatus.ARCHIVED.value, ItemStatus.HIDDEN.value]),
                )
                .order_by(desc(Item.discovered_at), desc(Item.id))
            ).all()

            result: list[dict[str, Any]] = []
            for item, source_name in rows:
                payload = _model_to_dict(item)
                payload["source_name"] = source_name
                result.append(payload)
            return result

    def count_items(self, status: str | None = None) -> int:
        with self.session() as session:
            query = select(func.count(Item.id))
            if status:
                query = query.where(Item.status == status)
            value = session.execute(query).scalar_one()
            return int(value or 0)

    def count_items_reviewed_on(self, iso_date: str) -> int:
        with self.session() as session:
            value = session.execute(
                select(func.count(Item.id)).where(
                    Item.reviewed_at.is_not(None),
                    Item.reviewed_at.like(f"{iso_date}%"),
                )
            ).scalar_one()
            return int(value or 0)

    def latest_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.session() as session:
            rows = session.execute(select(Run).order_by(desc(Run.id)).limit(limit)).scalars().all()
            return [_model_to_dict(row) for row in rows]
